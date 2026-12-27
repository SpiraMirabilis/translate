"""HTTP-level tests for the public-only app (web/public_app.py surface).

The point of the split process is that admin routes DO NOT EXIST here —
these tests lock that in, along with the public gate middleware and the
auth-status stub.
"""
import os

import pytest


@pytest.fixture(autouse=True)
def reset_public_limiter():
    from web.api import public as public_api

    public_api._public_limiter.reset()
    public_api._trending_memo.update(at=0.0, views=None)
    yield
    public_api._public_limiter.reset()
    public_api._trending_memo.update(at=0.0, views=None)


@pytest.fixture
def pub_client(public_web_app):
    from tests.api_client import SyncASGIClient

    return SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})


@pytest.fixture
def public_book(db):
    book_id = db.create_book("Split Proc Book", author="Author")
    db.save_chapter(
        book_id=book_id,
        chapter_number=1,
        untranslated_content=["第1章", "原文"],
        translated_content=["Chapter 1", "A public line."],
        title="Title 1",
    )
    return book_id


def test_public_books_served(pub_client, public_book):
    resp = pub_client.get("/api/public/books")
    assert resp.status_code == 200, resp.text
    assert any(b["id"] == public_book for b in resp.json()["books"])


def test_completed_book_shows_ongoing_while_chapters_are_queued(pub_client, db, public_book):
    def shown():
        listed = {b["id"]: b for b in pub_client.get("/api/public/books").json()["books"]}
        detail = pub_client.get(f"/api/public/books/{public_book}").json()
        assert listed[public_book]["status"] == detail["status"]
        return detail["status"]

    db.update_book(public_book, status="completed")
    assert shown() == "completed"
    # Redoing a chapter readers already have doesn't reopen the book.
    db.add_to_queue(book_id=public_book, content=["原文"], title="第1章", chapter_number=1,
                    retranslation_reason="redo")
    assert shown() == "completed"
    db.add_to_queue(book_id=public_book, content=["正文"], title="第2章", chapter_number=2)
    assert shown() == "ongoing"
    assert db.get_book(book_id=public_book)["status"] == "completed"
    # Still ongoing while the last chapter is being translated.
    db.clear_queue(public_book)
    assert shown() == "completed"
    db.add_to_queue(book_id=public_book, content=["正文"], title="第2章", chapter_number=2)
    assert db.claim_next_queue_item(book_id=public_book, worker_id="w")
    assert db.get_queued_book_ids() == []
    assert shown() == "ongoing"
    # Other statuses are shown as they are.
    db.update_book(public_book, status="hiatus")
    assert shown() == "hiatus"


@pytest.mark.parametrize("have,toc,expected", [
    (100, 400, "ongoing"),     # source runs far past us, nothing queued
    (687, 732, "completed"),   # 45 notices, under 10%
    (100, 120, "completed"),   # under 25 entries
    (400, 400, "completed"),
])
def test_completed_book_shows_ongoing_when_far_short_of_the_source(pub_client, db, have, toc, expected):
    book_id = db.create_book("Short Book", author="A")
    db.save_chapter(book_id=book_id, chapter_number=have, untranslated_content=["x"],
                    translated_content=["Chapter", "y"], title="T")
    db.update_book(book_id, status="completed")
    db.update_book_scrape(book_id, toc_count=toc)
    listed = {b["id"]: b for b in pub_client.get("/api/public/books").json()["books"]}
    assert listed[book_id]["status"] == expected
    assert pub_client.get(f"/api/public/books/{book_id}").json()["status"] == expected


def test_public_books_carry_source_language(pub_client, db):
    book_id = db.create_book("Korean Book", author="A", source_language="ko")
    db.save_chapter(book_id=book_id, chapter_number=1,
                    untranslated_content=["x"], translated_content=["Chapter 1", "y"], title="T")
    books = {b["id"]: b for b in pub_client.get("/api/public/books").json()["books"]}
    assert books[book_id]["source_language"] == "ko"


def _two_books(db):
    older = db.create_book("Older Book", author="A")
    newer = db.create_book("Newer Book", author="A")
    for bid in (older, newer):
        db.save_chapter(book_id=bid, chapter_number=1,
                        untranslated_content=["x"], translated_content=["Chapter 1", "y"], title="T")
    return older, newer


def test_trending_sort_follows_recent_views(pub_client, db):
    older, newer = _two_books(db)
    for _ in range(3):
        db.log_reader_view(older, 1, "10.0.0.1")
    db.log_reader_view(newer, 1, "10.0.0.2")
    books = pub_client.get("/api/public/books?sort=trending").json()["books"]
    ids = [b["id"] for b in books]
    assert ids.index(older) < ids.index(newer)
    by_id = {b["id"]: b for b in books}
    assert by_id[older]["recent_views"] == 3
    assert by_id[newer]["recent_views"] == 1


def test_updated_sort_uses_published_chapter_not_modified_date(pub_client, db):
    older, newer = _two_books(db)
    # A new chapter on `older` makes it the most recently updated book...
    db.save_chapter(book_id=older, chapter_number=2,
                    untranslated_content=["x"], translated_content=["Chapter 2", "z"], title="T2")
    # ...while an edit that bumps only modified_date must not promote `newer`.
    with db._conn() as conn:
        conn.cursor().execute("UPDATE books SET modified_date = '2999-01-01T00:00:00' WHERE id = ?", (newer,))
    ids = [b["id"] for b in pub_client.get("/api/public/books?sort=updated").json()["books"]]
    assert ids.index(older) < ids.index(newer)


def test_health_open(pub_client):
    resp = pub_client.get("/api/health")
    assert resp.status_code == 200
    assert "checks" in resp.json()


def test_admin_routes_do_not_exist(public_web_app):
    paths = {getattr(r, "path", "") for r in public_web_app.routes}
    for admin_path in ("/api/books", "/api/queue", "/api/entities",
                       "/api/settings", "/ws", "/api/auth/login", "/docs"):
        assert not any(p == admin_path or p.startswith(admin_path + "/")
                       for p in paths), f"{admin_path} leaked into public app"


def test_admin_api_requests_rejected(pub_client):
    # Routes are absent, so these fall through to the SPA catch-all (GET)
    # or method matching — never an authenticated handler.
    assert pub_client.get("/api/books").status_code == 404
    assert pub_client.get("/api/queue").status_code == 404
    assert pub_client.post("/api/auth/login",
                           json={"password": "x"}).status_code in (404, 405)


def test_auth_status_stub(pub_client):
    resp = pub_client.get("/api/auth/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["authenticated"] is False
    assert body["auth_required"] is True
    assert body["public_library"] is True


def test_public_gate_closes_everything(pub_client, public_book):
    import settings_store

    settings_store.update({"public_library": False})
    try:
        assert pub_client.get("/api/public/books").status_code == 404
        assert pub_client.get("/simple").status_code == 404
        # Health stays open for the watchdog.
        assert pub_client.get("/api/health").status_code == 200
    finally:
        settings_store.update({"public_library": True})
    assert pub_client.get("/api/public/books").status_code == 200


def test_simple_page_served(pub_client, public_book):
    resp = pub_client.get("/simple")
    assert resp.status_code == 200
    assert "Split Proc Book" in resp.text


_dist = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "web", "frontend", "dist")


@pytest.mark.skipif(not os.path.isdir(_dist), reason="frontend dist not built")
class TestSpaCatchAll:
    def test_library_serves_spa(self, pub_client):
        resp = pub_client.get("/")
        assert resp.status_code == 200
        assert "<html" in resp.text.lower()

    def test_library_path_is_retired(self, pub_client):
        # "/" is the Library's one URL on the public host. /library 301'd
        # there until the move to www.boonnovels.org (2026-12-06); now it is a
        # 404, and the old host's Apache vhost carries legacy /library links.
        for src in ("/library", "/library/", "/library?tag=xianxia&q=sword",
                    "/library?post_type=fcn_chapter&orderby=date"):
            resp = pub_client.get(src, follow_redirects=False)
            assert resp.status_code == 404, src
            assert resp.headers.get("cache-control") == "no-store", src
        # Book, chapter and about pages stay under /library/.
        for path in ("/library/about", "/library/book/1"):
            assert pub_client.get(path, follow_redirects=False).status_code != 301, path

    def test_reader_route_redirects_to_canonical_and_serves_spa(self, pub_client, public_book):
        redir = pub_client.get(f"/read/{public_book}/1", follow_redirects=False)
        assert redir.status_code == 301
        assert redir.headers["location"] == f"/library/read/{public_book}/1"
        resp = pub_client.get(f"/read/{public_book}/1", follow_redirects=True)
        assert resp.status_code == 200
        assert "<html" in resp.text.lower()

    def test_head_on_pages_matches_get(self, pub_client, public_book):
        for path in ("/", "/library", f"/library/read/{public_book}/1", "/queue"):
            got = pub_client.get(path)
            head = pub_client.request("HEAD", path)
            assert head.status_code == got.status_code, path
            assert head.content == b"", path
            for h in ("content-type", "location"):
                assert head.headers.get(h) == got.headers.get(h), (path, h)

    def test_admin_spa_routes_404(self, pub_client):
        for path in ("/queue", "/books", "/entities", "/settings"):
            assert pub_client.get(path).status_code == 404, path

    def test_root_serves_the_library_without_redirecting(self, pub_client):
        # "/" must answer with the page itself: it is the Library's canonical
        # URL, and a redirecting root is the weaker signal for crawlers.
        resp = pub_client.get("/", follow_redirects=False)
        assert resp.status_code == 200
        assert "<html" in resp.text.lower()

    @staticmethod
    def _inline_library_data(html):
        import json
        import re
        m = re.search(r'<script type="application/json" id="library-data">(.*?)</script>',
                      html, re.S)
        return json.loads(m.group(1)) if m else None

    def test_library_shell_inlines_the_api_payload(self, pub_client, public_book):
        # The SPA seeds its book query from this, so it must be exactly the
        # API's payload for the default sort — no second request on first paint.
        data = self._inline_library_data(pub_client.get("/").text)
        assert data is not None
        assert data["sort"] == "trending"
        api = pub_client.get("/api/public/books?sort=trending").json()
        assert data["books"] == api["books"]
        assert any(b["title"] == "Split Proc Book" for b in data["books"])

    def test_inline_payload_cannot_close_its_script(self, pub_client, db):
        db.create_book("Evil </script><script>alert(1)</script> & <!-- Book", author="A")
        html = pub_client.get("/").text
        assert "</script><script>alert(1)" not in html
        data = self._inline_library_data(html)
        assert any(b["title"].startswith("Evil </script>") for b in data["books"])

    def test_library_shell_carries_no_catalog_when_gated(self, pub_client, public_book):
        import settings_store

        settings_store.update({"public_library": False})
        try:
            resp = pub_client.get("/")
            about = pub_client.get("/library/about")
        finally:
            settings_store.update({"public_library": True})
        assert resp.status_code == 404
        assert about.status_code == 404
        assert self._inline_library_data(resp.text) is None
        assert "Split Proc Book" not in resp.text


def test_trending_memo_refreshes_in_the_background(monkeypatch):
    """An expired memo is served stale and refreshed off-request."""
    import threading
    from web.api import public as public_api

    release = threading.Event()
    calls = []

    class SlowDb:
        def recent_book_views(self, days):
            calls.append(days)
            release.wait(5)
            return {1: 99}

    monkeypatch.setattr(public_api, "_db", SlowDb())
    public_api._trending_memo.update(at=0.0, views={1: 5})
    try:
        assert public_api._recent_views() == {1: 5}   # stale, not blocked
        assert public_api._recent_views() == {1: 5}   # no second refresh
        release.set()
        for _ in range(100):
            if public_api._trending_memo["views"] == {1: 99}:
                break
            threading.Event().wait(0.02)
        assert public_api._trending_memo["views"] == {1: 99}
        assert len(calls) == 1
    finally:
        release.set()
        public_api._trending_memo.update(at=0.0, views=None)


TEST_GTM_ID = "GTM-TEST123"


@pytest.fixture
def gtm_id(monkeypatch):
    # The container ID lives in .env (GTM_ID); tests pin their own.
    monkeypatch.setenv("GTM_ID", TEST_GTM_ID)
    return TEST_GTM_ID


def test_simple_page_carries_gtm(pub_client, public_book, gtm_id):
    html = pub_client.get("/simple").text
    head, body = html.split("<body>", 1)
    assert f"gtm.js?id='+i+dl" in head and gtm_id in head
    assert f"ns.html?id={gtm_id}" in body


def test_admin_pages_carry_no_gtm(web_app, public_book, gtm_id):
    # The admin host serves the same pages; its traffic stays out of analytics.
    from tests.api_client import SyncASGIClient

    client = SyncASGIClient(web_app)
    resp = client.get("/simple")
    if resp.status_code == 200:
        assert gtm_id not in resp.text


def test_with_gtm_placement_and_idempotence(gtm_id):
    from web.analytics import with_gtm

    html = with_gtm('<html><head lang="x"><title>t</title></head><body class="c"><p>x</p></body></html>')
    assert html.index("<head") < html.index("googletagmanager.com/gtm.js") < html.index("<title>")
    assert html.index("<body") < html.index("ns.html") < html.index("<p>x</p>")
    assert with_gtm(html) == html
    assert html.count(gtm_id) == 2


@pytest.mark.parametrize("value", [None, "", "UA-12345-1", "GTM-ABC');alert(1);//"])
def test_with_gtm_needs_a_valid_configured_id(monkeypatch, value):
    # Unset (a fresh clone) or not a GTM container ID → no snippet at all;
    # the value goes into a <script>, so a malformed one is never spliced.
    from web.analytics import with_gtm

    if value is None:
        monkeypatch.delenv("GTM_ID", raising=False)
    else:
        monkeypatch.setenv("GTM_ID", value)
    page = "<html><head></head><body></body></html>"
    assert with_gtm(page) == page


@pytest.mark.skipif(not os.path.isdir(_dist), reason="frontend dist not built")
def test_spa_routes_and_404_carry_gtm(pub_client, public_book, gtm_id):
    for path in ("/", "/library/about", f"/library/book/{public_book}",
                 f"/library/read/{public_book}/1", "/library/whatever", "/queue"):
        assert pub_client.get(path).text.count(gtm_id) == 2, path


def test_site_info_carries_nu_forum_username(pub_client):
    import settings_store

    # Set both ways explicitly: a fresh tmp settings.json seeds from os.environ,
    # which earlier imports may have filled from the real settings.json.
    settings_store.update({"nu_forum_username": ""})
    assert pub_client.get("/api/public/site_info").json()["nu_forum_username"] == ""
    settings_store.update({"nu_forum_username": "SomeTranslator"})
    assert pub_client.get("/api/public/site_info").json()["nu_forum_username"] == "SomeTranslator"


def test_about_contact_addresses_are_settings(pub_client, monkeypatch):
    import settings_store
    monkeypatch.setenv("CONTACT_EMAIL", "")
    monkeypatch.setenv("ABUSE_EMAIL", "")
    info = pub_client.get("/api/public/site_info").json()
    assert info["contact_email"] == "" and info["abuse_email"] == ""
    assert "mailto:" not in pub_client.get("/library/about").text
    settings_store.update({"contact_email": "editor@example.org", "abuse_email": "abuse@example.org"})
    info = pub_client.get("/api/public/site_info").json()
    assert info["contact_email"] == "editor@example.org" and info["abuse_email"] == "abuse@example.org"
    html = pub_client.get("/library/about").text
    assert 'href="mailto:editor@example.org"' in html and 'href="mailto:abuse@example.org"' in html


def test_library_title_is_a_setting(pub_client, monkeypatch):
    import settings_store
    monkeypatch.setenv("LIBRARY_TITLE", "")
    site = settings_store.get("public_site_name", "Boonnovels") or "Boonnovels"
    default = f"{site} — Translated Web Novels, Free to Read Online"
    assert pub_client.get("/api/public/site_info").json()["library_title"] == default
    assert f"<title>{default}</title>" in pub_client.get("/").text
    settings_store.update({"library_title": "Read Web Novels in English"})
    assert pub_client.get("/api/public/site_info").json()["library_title"] == "Read Web Novels in English"
    assert "<title>Read Web Novels in English</title>" in pub_client.get("/").text


def test_nu_tags_json(pub_client, tmp_path, monkeypatch):
    import json
    import nu_sync
    monkeypatch.setattr(nu_sync, "VOCAB_FILE", str(tmp_path / "nu_vocabulary.json"))
    assert pub_client.get("/api/public/nu-tags.json").status_code == 404

    nu_sync.save_vocab({"fetchedAt": "2026-10-29T05:10:37.950Z",
                        "genres": [{"id": "13", "name": "Adventure"}, {"id": "8", "name": "Action"}],
                        "tags": [{"id": "4859", "name": "ability Steal"},
                                 {"id": "16185", "name": "Abandoned Children"}],
                        "types": [{"id": "2444", "name": "Web Novel"}]})
    resp = pub_client.get("/api/public/nu-tags.json")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert 'filename="nu_tags.json"' in resp.headers["content-disposition"]
    assert json.loads(resp.text) == {
        "source": nu_sync.PUBLIC_VOCAB_SOURCE,
        "fetched_at": "2026-10-29T05:10:37.950Z",
        "genres": [{"id": 8, "name": "Action"}, {"id": 13, "name": "Adventure"}],
        "tags": [{"id": 16185, "name": "Abandoned Children"},
                 {"id": 4859, "name": "ability Steal"}],
    }
    assert '\n    {"id": 8, "name": "Action"},\n' in resp.text
    again = pub_client.get("/api/public/nu-tags.json",
                           headers={"If-None-Match": resp.headers["etag"]})
    assert again.status_code == 304


def test_geoblock_blocks_listed_countries(pub_client, public_book):
    import settings_store

    settings_store.update({"geoblock_countries": "CN,RU", "geoblock_message": "Not here."})
    try:
        cn = {"CF-IPCountry": "cn"}
        api = pub_client.get("/api/public/books", headers=cn)
        assert api.status_code == 403
        assert api.json() == {"detail": "Not here.", "geoblocked": True}
        assert api.headers["cache-control"] == "no-store"
        page = pub_client.get("/library", headers=cn)
        assert page.status_code == 403 and "Not here." in page.text
        assert pub_client.get("/simple", headers={"CF-IPCountry": "RU"}).status_code == 403
        # Health stays open for the watchdog; unsubscribe must always work.
        assert pub_client.get("/api/health", headers=cn).status_code == 200
        assert pub_client.get("/api/public/comments/unsubscribe", headers=cn).status_code != 403
        # Other countries, and requests with no country header, pass — and the
        # cacheable API varies on the country so Apache's cache can't leak.
        ok = pub_client.get("/api/public/books", headers={"CF-IPCountry": "US"})
        assert ok.status_code == 200
        assert "CF-IPCountry" in ok.headers["vary"]
        assert pub_client.get("/api/public/books").status_code == 200
    finally:
        settings_store.update({"geoblock_countries": "", "geoblock_message": ""})
    off = pub_client.get("/api/public/books", headers={"CF-IPCountry": "CN"})
    assert off.status_code == 200
    assert "CF-IPCountry" not in off.headers.get("vary", "")


def test_geoblock_default_message_and_escaping(pub_client):
    import settings_store
    from web.services import geoblock

    settings_store.update({"geoblock_countries": "KP"})
    try:
        body = pub_client.get("/library", headers={"CF-IPCountry": "KP"}).text
        assert "<p>This site isn't available in your region.</p>" in body
        settings_store.update({"geoblock_message": "<b>no</b>"})
        body = pub_client.get("/library", headers={"CF-IPCountry": "KP"}).text
        assert "<b>no</b>" not in body and "&lt;b&gt;no&lt;/b&gt;" in body
        # Inline Markdown and bare addresses link; unsafe schemes lose the href;
        # headings render (and replace the site-name one); lists flatten.
        settings_store.update({"geoblock_message":
                               "Write to editor@example.com.\n"
                               "[Abuse](mailto:abuse@example.com) — **sorry**\n"
                               "[x](javascript:alert(1))\n# Heading\n- item"})
        body = pub_client.get("/library", headers={"CF-IPCountry": "KP"}).text
        assert ('<p>Write to <a href="mailto:editor@example.com">'
                'editor@example.com</a>.</p>') in body
        assert ('<p><a href="mailto:abuse@example.com">Abuse</a> — '
                '<strong>sorry</strong></p>') in body
        assert "javascript:" not in body and "<p><a>x</a></p>" in body
        assert body.count("<h1>") == 1 and "<h1>Heading</h1>" in body
        assert "<li>" not in body and "<p>item</p>" in body
        # The JSON keeps the text as typed.
        api = pub_client.get("/api/public/books", headers={"CF-IPCountry": "KP"})
        assert api.json()["detail"].startswith("Write to editor@example.com.")
        # An image renders, and its path (only that one, only an image path)
        # gets past the block so the visitor can load it.
        settings_store.update({"geoblock_message":
                               "![Closed](https://example.com/401.png)\n"
                               "![page](/library) ![bad](javascript:x.png)"})
        body = pub_client.get("/library", headers={"CF-IPCountry": "KP"}).text
        assert '<img alt="Closed" src="https://example.com/401.png">' in body
        assert "javascript:" not in body
        assert geoblock.is_exempt("/401.png")
        assert not geoblock.is_exempt("/library") and not geoblock.is_exempt("/404.png")
        img = pub_client.get("/401.png", headers={"CF-IPCountry": "KP"})
        assert "geoblocked" not in img.text[:200] and img.status_code != 403
    finally:
        settings_store.update({"geoblock_countries": "", "geoblock_message": ""})
    assert geoblock.parse_countries(" ru,cn;  kp ru") == ["CN", "KP", "RU"]
    with pytest.raises(ValueError):
        geoblock.parse_countries("CN, China")


def test_geoblock_settings_round_trip_and_admin_is_never_blocked(
        admin_client, tmp_path, monkeypatch):
    import settings_store
    # web_app doesn't redirect the store; never write the real settings.json.
    monkeypatch.setattr(settings_store, "_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_store, "_data", None)
    monkeypatch.setattr(settings_store, "_mtime_ns", None)
    monkeypatch.setenv("GEOBLOCK_COUNTRIES", "")  # restored after update() syncs env
    monkeypatch.setenv("GEOBLOCK_MESSAGE", "")

    resp = admin_client.put("/api/settings", json={"geoblock_countries": "ru, cn",
                                                   "geoblock_message": "  Sorry.  "})
    assert resp.status_code == 200, resp.text
    got = admin_client.get("/api/settings", headers={"CF-IPCountry": "CN"})
    assert got.status_code == 200
    assert got.json()["geoblock_countries"] == "CN,RU"
    assert got.json()["geoblock_message"] == "Sorry."
    assert admin_client.get("/api/public/books",
                            headers={"CF-IPCountry": "CN"}).status_code == 200
    bad = admin_client.put("/api/settings", json={"geoblock_countries": "China"})
    assert bad.status_code == 400
    assert settings_store.get("geoblock_countries") == "CN,RU"


def test_wordpress_feed_paths_redirect_to_the_feed(pub_client):
    for path in ("/feed", "/feed/", "/feed/rss-chapters"):
        resp = pub_client.get(path, follow_redirects=False)
        assert resp.status_code == 301 and resp.headers["location"] == "/api/public/feed.rss", path
    assert pub_client.get("/feedback", follow_redirects=False).status_code != 301


def test_fictioneer_listing_urls_redirect_to_the_clean_library(pub_client):
    # Google still recrawls ?post_type=fcn_story&orderby=…&ago=… listing URLs
    # from the WordPress era; each must 301 to the Library ("/"), keeping our
    # own params. (/library carries them too, but is a 404 on the public host.)
    cases = {
        "/?post_type=fcn_chapter&order=desc&orderby=date&ago=1%20week%20ago": "/",
        "/?post_type=fcn_story&order=asc&orderby=title": "/",
        "/?orderby=date&tag=xianxia&q=sword": "/?tag=xianxia&q=sword",
    }
    for src, dest in cases.items():
        resp = pub_client.get(src, follow_redirects=False)
        assert resp.status_code == 301, src
        assert resp.headers["location"] == dest, src
    for clean in ("/?tag=xianxia", "/library/read/1/1?order=asc"):
        assert pub_client.get(clean, follow_redirects=False).status_code != 301, clean


def test_feed_items_carry_the_nu_title_as_a_category(pub_client, public_book, db):
    xml = pub_client.get("/api/public/feed.rss").text
    assert xml.count("<category>") == 1                      # our title only
    assert f"/library/read/{public_book}/1<" in xml
    db.set_book_nu_title(public_book, "Split Process Book (NU)")
    xml = pub_client.get(f"/api/public/books/{public_book}/feed.rss").text
    assert "<category>Split Proc Book</category>" in xml
    assert "<category>Split Process Book (NU)</category>" in xml
    assert f"/library/book/{public_book}<" in xml
    db.set_book_nu_title(public_book, "split proc book")      # same name: no duplicate
    assert pub_client.get(f"/api/public/books/{public_book}/feed.rss").text.count("<category>") == 1


@pytest.mark.skipif(not os.path.isdir(_dist), reason="frontend dist not built")
def test_public_pages_stamp_data_reader_host_on_html_tag(pub_client, public_book):
    # index.html mentions "data-reader-host" in its inline JS/comments, so a
    # naive whole-document substring check silently fails to stamp <html>.
    import re
    for path in ("/", "/library/about", f"/library/book/{public_book}",
                 f"/library/read/{public_book}/1"):
        resp = pub_client.get(path)
        assert resp.status_code == 200, path
        m = re.search(r"<html\b[^>]*>", resp.text, re.IGNORECASE)
        assert m and "data-reader-host" in m.group(0), (path, m.group(0) if m else None)


@pytest.mark.skipif(not os.path.isdir(_dist), reason="frontend dist not built")
def test_public_html_cache_headers_respect_content_cache_toggle(pub_client, public_book):
    import settings_store
    settings_store.update({"disable_content_cache": False})
    try:
        resp = pub_client.get(f"/library/read/{public_book}/1")
        assert resp.status_code == 200
        assert "max-age=60" in resp.headers.get("cache-control", "")
        settings_store.update({"disable_content_cache": True})
        resp2 = pub_client.get(f"/library/read/{public_book}/1")
        assert "no-store" in resp2.headers.get("cache-control", "")
    finally:
        settings_store.update({"disable_content_cache": False})



def test_book_and_chapter_pages_carry_alternate_names(pub_client, public_book, db):
    import json, re
    def ld(html):
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        return json.loads(m.group(1)) if m else None
    # same name as ours: no "also known as", no alternateName
    db.set_book_nu_title(public_book, "split proc book")
    page = pub_client.get(f"/library/book/{public_book}").text
    assert "Also known as" not in page and "alternateName" not in page
    assert pub_client.get(f"/api/public/books/{public_book}").json()["nu_title"] == "split proc book"

    db.set_book_nu_title(public_book, "The NU Name")
    db.set_book_source_title(public_book, "原名")
    page = pub_client.get(f"/library/book/{public_book}").text
    assert "Also known as: The NU Name · 原名" in page
    assert ld(page)["alternateName"] == ["The NU Name", "原名"]
    chapter = pub_client.get(f"/library/read/{public_book}/1").text
    data = ld(chapter)
    assert data["@type"] == "Chapter" and data["isPartOf"]["alternateName"] == ["The NU Name", "原名"]
    assert "Also known as" not in chapter                  # hidden on chapter pages


def test_head_is_not_run_on_the_api(pub_client, public_book, monkeypatch):
    # An ebook download logs a view and may build the file; a HEAD probe
    # must do neither, so /api/ keeps FastAPI's own 405.
    from web.api import public as public_api

    logged = []
    monkeypatch.setattr(public_api, "_log_view", lambda *a: logged.append(a))
    assert pub_client.request("HEAD", f"/api/public/books/{public_book}/epub").status_code == 405
    assert pub_client.request("HEAD", "/api/public/books").status_code == 405
    assert logged == []


def test_feeds_and_media_allow_external_referer(pub_client, public_book):
    ext = {"Referer": "https://www.novelupdates.com/series/split-proc/", "Origin": ""}
    assert pub_client.get("/api/public/feed.rss", headers=ext).status_code == 200
    assert pub_client.get(f"/api/public/books/{public_book}/feed.rss", headers=ext).status_code == 200
    # Book has no cover image, so 404 proves origin_check did not reject with 403.
    assert pub_client.get(f"/api/public/books/{public_book}/cover", headers=ext).status_code == 404
    assert pub_client.get(f"/api/public/books/{public_book}/cover/medium", headers=ext).status_code == 404


def test_crawler_user_agents_do_not_increment_reader_views(pub_client, public_book, monkeypatch):
    from web.api import public as public_api

    logged = []
    bumped = []
    monkeypatch.setattr(public_api, "_log_view", lambda *a: logged.append(a))
    monkeypatch.setattr(public_api, "_bump_book_view", lambda bid: bumped.append(bid))

    # Book views are a POST beacon (the book GET is edge-cached), like chapter views.
    bot_headers = {"User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"}
    assert pub_client.post(f"/api/public/books/{public_book}/view", headers=bot_headers).status_code == 204
    assert pub_client.post(f"/api/public/books/{public_book}/chapters/1/view", headers=bot_headers).status_code == 204
    assert logged == [] and bumped == []

    human_headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0"}
    assert pub_client.get(f"/api/public/books/{public_book}", headers=human_headers).status_code == 200
    assert bumped == []     # a fetch is not a visit
    assert pub_client.post(f"/api/public/books/{public_book}/view", headers=human_headers).status_code == 204
    assert pub_client.post(f"/api/public/books/{public_book}/chapters/1/view", headers=human_headers).status_code == 204
    assert bumped == [public_book] and len(logged) == 1


def test_pages_revalidate_with_etag(pub_client, public_book):
    if not os.path.isdir(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "web", "frontend", "dist")):
        pytest.skip("frontend dist not built")
    path = f"/library/read/{public_book}/1"
    first = pub_client.get(path)
    etag = first.headers["etag"]
    assert first.status_code == 200 and etag.startswith('W/"')
    again = pub_client.get(path, headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == etag
    # A 304 refreshes the stored response's headers: it must not say no-store.
    assert again.headers["cache-control"] == first.headers["cache-control"]
    assert pub_client.get(path, headers={"If-None-Match": '"other"'}).status_code == 200
    # Errors and redirects carry no validator.
    assert "etag" not in pub_client.get("/library/nope").headers


def test_api_json_is_noindex_but_feeds_and_pages_are_not(pub_client, public_book):
    assert pub_client.get(f"/api/public/books/{public_book}").headers["x-robots-tag"] == "noindex"
    assert "x-robots-tag" not in pub_client.get("/api/public/feed.rss").headers
    assert "x-robots-tag" not in pub_client.get("/").headers


def test_etag_survives_apache_gzip_suffix_and_view_counts(pub_client, public_book, db):
    if not os.path.isdir(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      "web", "frontend", "dist")):
        pytest.skip("frontend dist not built")
    path = f"/library/read/{public_book}/1"
    etag = pub_client.get(path).headers["etag"]
    # mod_deflate hands clients "…-gzip"; they echo it back as sent.
    suffixed = etag[:-1] + '-gzip"'
    assert pub_client.get(path, headers={"If-None-Match": suffixed}).status_code == 304
    # A reader view bumps the book's counter, which the page inlines.
    db.increment_book_view_count(public_book)
    assert pub_client.get(path).headers["etag"] == etag

    api = f"/api/public/books/{public_book}/chapters/1"
    tag = pub_client.get(api).headers["etag"]
    assert pub_client.get(api, headers={"If-None-Match": tag[:-1] + '-gzip"'}).status_code == 304
    assert pub_client.get(api, headers={"If-None-Match": '"nope-gzip"'}).status_code == 200


def test_geoblock_message_placeholders(pub_client, monkeypatch):
    import settings_store
    from web.services import geoblock

    for env in ("CONTACT_EMAIL", "ABUSE_EMAIL", "SITE_BASE_URL"):
        monkeypatch.setenv(env, "")
    settings_store.update({"geoblock_countries": "KP", "contact_email": "editor@example.org",
                           "abuse_email": "abuse@example.org",
                           "site_base_url": "https://www.example.org/",
                           "geoblock_message": "![Closed](%site_url%/401.png)\n"
                                               "Write to %contact_email% or %abuse_email%; 100% of %nope%."})
    try:
        body = pub_client.get("/", headers={"CF-IPCountry": "KP"}).text
        assert '<img alt="Closed" src="https://www.example.org/401.png">' in body
        assert 'href="mailto:editor@example.org"' in body and 'href="mailto:abuse@example.org"' in body
        assert "100% of %nope%." in body
        api = pub_client.get("/api/public/books", headers={"CF-IPCountry": "KP"}).json()
        assert api["detail"].startswith("![Closed](https://www.example.org/401.png)")
        assert geoblock.is_exempt("/401.png")
        # Placeholders that resolve to nothing fall back to the default text.
        settings_store.update({"geoblock_message": "%abuse_email%", "abuse_email": ""})
        assert geoblock.message() == geoblock.DEFAULT_MESSAGE
    finally:
        settings_store.update({"geoblock_countries": "", "geoblock_message": ""})


def test_book_payload_lists_the_original_and_confirmed_sources(pub_client, public_book, db, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "setting", lambda k: {"scrape_enabled": False}.get(k))
    url = f"/api/public/books/{public_book}"
    body = pub_client.get(url).json()
    assert body["original_url"] is None and body["sources"] == []

    db.update_book(public_book, source_urls=["https://twkan.com/book/1.html", "www.69shuba.com/book/2/"],
                   original_url="www.qidian.com/book/123/")
    cand = db.add_book_source(public_book, "https://candidate.example/book/9")   # never public
    assert cand
    body = pub_client.get(url).json()
    assert body["original_url"] == "https://www.qidian.com/book/123/"
    assert body["original_site"] == "qidian.com"
    assert body["sources"] == [{"url": "https://twkan.com/book/1.html", "site": "twkan.com"},
                               {"url": "https://www.69shuba.com/book/2/", "site": "69shuba.com"}]

    db.update_book(public_book, is_original=True)
    body = pub_client.get(url).json()
    assert body["original_url"] is None and body["sources"] == []


def test_source_changes_purge_the_book_page(db, monkeypatch):
    import scrape_sync
    monkeypatch.setattr(scrape_sync, "setting", lambda k: {"scrape_enabled": False}.get(k))
    book_id = db.create_book("Purge Book")
    purged = []
    monkeypatch.setattr(db, "enqueue_book_purge", lambda b: purged.append(b))
    db.update_book(book_id, original_url="https://www.qidian.com/book/1/")
    db.update_book(book_id, source_urls=["https://twkan.com/book/1.html"])
    assert purged == [book_id, book_id]
