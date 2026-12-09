"""Cloudflare edge caching: the policy headers (web/cdn_cache.py), the purge
queue and its hooks (db/cdn_repo.py), the sender (web/services/cdn_purge.py)
and the zone rules (cf_rules.py). No live Cloudflare call is ever made."""
import datetime

import pytest

from web import cdn_cache


_ENV = ("CDN_EDGE_CACHE", "CDN_EDGE_CEILING_SECONDS", "DISABLE_CONTENT_CACHE",
        "GEOBLOCK_COUNTRIES", "GEOBLOCK_MESSAGE")


@pytest.fixture(autouse=True)
def restore_mirrored_env(monkeypatch):
    """settings_store.update mirrors values into os.environ, and a later
    tmp settings.json is seeded from it — undo that after each test."""
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def tmp_settings(tmp_path, monkeypatch):
    import settings_store
    monkeypatch.setattr(settings_store, "_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(settings_store, "_data", None)
    monkeypatch.setattr(settings_store, "_mtime_ns", None)
    return settings_store


@pytest.fixture(autouse=True)
def reset_public_limiter():
    from web.api import public as public_api
    public_api._public_limiter.reset()
    public_api._trending_memo.update(at=0.0, views=None)
    yield
    public_api._public_limiter.reset()


@pytest.fixture
def pub_client(public_web_app):
    from tests.api_client import SyncASGIClient
    return SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})


@pytest.fixture
def edge_on():
    import settings_store
    settings_store.update({"cdn_edge_cache": True})
    yield settings_store
    settings_store.update({"cdn_edge_cache": False, "disable_content_cache": False})


def _book(db, chapters=(1,)):
    book_id = db.create_book("Edge Book", author="A")
    for n in chapters:
        db.save_chapter(book_id=book_id, chapter_number=n,
                        untranslated_content=[f"第{n}章", "原文"],
                        translated_content=[f"Chapter {n}", f"Line {n}."], title=f"T{n}")
    return book_id


def _age_chapter(db, book_id, n, days):
    stamp = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat()
    with db._conn() as conn:
        conn.cursor().execute(
            "UPDATE chapters SET translation_date = ?, published_at = ? "
            "WHERE book_id = ? AND chapter_number = ?", (stamp, stamp, book_id, n))


def _queued(db):
    return [t for _, t in db.pending_cdn_purges()]


# ---------------------------------------------------------------- policy

def test_ladder_and_ceiling(tmp_settings):
    assert cdn_cache.ttl_for_age(0) == 120
    assert cdn_cache.ttl_for_age(3599) == 120
    assert cdn_cache.ttl_for_age(3600) == 900
    assert cdn_cache.ttl_for_age(86400) == 7200
    assert cdn_cache.ttl_for_age(7 * 86400) == 86400      # default ceiling
    assert cdn_cache.ttl_for_age(None) == 900
    tmp_settings.update({"cdn_edge_ceiling_seconds": 3600})
    assert cdn_cache.ttl_for_age(30 * 86400) == 3600
    assert cdn_cache.ttl_for_age(86400) == 3600           # capped below its step
    tmp_settings.update({"cdn_edge_ceiling_seconds": 5})
    assert cdn_cache.ceiling() == 60                      # floor


def test_content_age_and_latest():
    now = datetime.datetime(2026, 12, 9, 12, 0, 0)
    old = "2026-11-01T12:00:00"
    assert cdn_cache.content_age(old, "2026-12-09T11:00:00", now=now) == 3600
    assert cdn_cache.content_age(None, "", "garbage") is None
    assert cdn_cache.content_age("2026-12-10T00:00:00", now=now) == 0   # future → new
    assert cdn_cache.content_age("2026-12-09T11:00:00Z", now=now) is not None
    assert cdn_cache.chapter_ttl(old, old, latest=True) == 120


def test_edge_headers_switches(tmp_settings):
    assert cdn_cache.edge_headers(600, ["a"]) == {cdn_cache.HEADER: "no-store"}
    tmp_settings.update({"cdn_edge_cache": True})
    h = cdn_cache.edge_headers(600, ["a", "b", "a"])
    assert h[cdn_cache.HEADER].startswith("max-age=600, stale-while-revalidate=")
    assert "must-revalidate" not in h[cdn_cache.HEADER] and "s-maxage" not in h[cdn_cache.HEADER]
    assert h["Cache-Tag"] == "a,b"
    tmp_settings.update({"disable_content_cache": True})
    assert cdn_cache.edge_headers(600, ["a"]) == {cdn_cache.HEADER: "no-store"}


def test_default_no_store_only_on_eligible_paths():
    h = {}
    cdn_cache.default_no_store("/api/public/comments/chapter/1/1", h)
    assert h == {cdn_cache.HEADER: "no-store"}
    h = {"cloudflare-cdn-cache-control": "max-age=5"}
    cdn_cache.default_no_store("/api/public/books", h)
    assert h == {"cloudflare-cdn-cache-control": "max-age=5"}
    for path in ("/favicon.png", "/assets/x.js", "/robots.txt", "/api/health"):
        h = {}
        cdn_cache.default_no_store(path, h)
        assert h == {}, path


# ---------------------------------------------------------------- HTTP

def test_edge_off_marks_everything_no_store(pub_client, db):
    book_id = _book(db)
    r = pub_client.get(f"/api/public/books/{book_id}/chapters/1")
    assert r.status_code == 200
    assert r.headers["cloudflare-cdn-cache-control"] == "no-store"
    assert "must-revalidate" in r.headers["cache-control"]
    page = pub_client.get(f"/library/read/{book_id}/1")
    assert page.headers["cloudflare-cdn-cache-control"] == "no-store"


def test_chapter_json_edge_headers(pub_client, db, edge_on):
    book_id = _book(db, chapters=(1, 2))
    _age_chapter(db, book_id, 1, days=30)
    old = pub_client.get(f"/api/public/books/{book_id}/chapters/1")
    assert old.headers["cloudflare-cdn-cache-control"].startswith("max-age=86400,")
    assert old.headers["cache-tag"] == f"b{book_id},b{book_id}-c1"
    assert "must-revalidate" not in old.headers["cache-control"]
    new = pub_client.get(f"/api/public/books/{book_id}/chapters/2")
    assert new.headers["cloudflare-cdn-cache-control"].startswith("max-age=120,")
    # A revalidation 304 carries the same edge policy, or the edge would drop it.
    again = pub_client.get(f"/api/public/books/{book_id}/chapters/1",
                           headers={"If-None-Match": old.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cloudflare-cdn-cache-control"] == old.headers["cloudflare-cdn-cache-control"]
    assert again.headers["cache-tag"] == old.headers["cache-tag"]


def test_uncacheable_responses_stay_out_of_the_edge(pub_client, db, edge_on):
    book_id = _book(db, chapters=(1, 2))
    batch = pub_client.get(f"/api/public/books/{book_id}/chapters/batch?nums=1,2")
    assert batch.headers["cloudflare-cdn-cache-control"] == "no-store"
    missing = pub_client.get(f"/api/public/books/{book_id}/chapters/99")
    assert missing.status_code == 404
    assert missing.headers["cloudflare-cdn-cache-control"] == "no-store"
    comments = pub_client.get(f"/api/public/comments/chapter/{book_id}/1")
    assert comments.headers["cloudflare-cdn-cache-control"] == "no-store"


def test_lists_feeds_and_terms(pub_client, db, edge_on):
    book_id = _book(db)
    lib = pub_client.get("/api/public/books")
    assert lib.headers["cloudflare-cdn-cache-control"].startswith(f"max-age={cdn_cache.LIBRARY_TTL},")
    assert lib.headers["cache-tag"] == "lib"
    detail = pub_client.get(f"/api/public/books/{book_id}")
    assert detail.headers["cache-tag"] == f"b{book_id},b{book_id}-meta"
    chapters = pub_client.get(f"/api/public/books/{book_id}/chapters")
    assert chapters.headers["cache-tag"] == f"b{book_id},b{book_id}-meta"
    terms = pub_client.get(f"/api/public/books/{book_id}/chapters/1/terms")
    assert terms.headers["cloudflare-cdn-cache-control"].startswith(f"max-age={cdn_cache.TERMS_MAX_TTL},")
    feed = pub_client.get(f"/api/public/books/{book_id}/feed.rss")
    assert feed.headers["cache-tag"] == f"b{book_id},b{book_id}-meta"
    site_feed = pub_client.get("/api/public/feed.rss")
    assert site_feed.headers["cache-tag"] == "lib"


def test_feed_body_is_stable(pub_client, db):
    _book(db)
    a = pub_client.get("/api/public/feed.rss").text
    b = pub_client.get("/api/public/feed.rss").text
    assert a == b


def test_html_pages(pub_client, db, edge_on):
    book_id = _book(db, chapters=(1, 2))
    _age_chapter(db, book_id, 1, days=30)
    _age_chapter(db, book_id, 2, days=30)
    first = pub_client.get(f"/library/read/{book_id}/1")
    assert first.headers["cloudflare-cdn-cache-control"].startswith("max-age=86400,")
    assert first.headers["cache-tag"] == f"html,b{book_id},b{book_id}-c1"
    # The newest chapter is "new" whatever its age: it gains a next link.
    last = pub_client.get(f"/library/read/{book_id}/2")
    assert last.headers["cloudflare-cdn-cache-control"].startswith("max-age=120,")
    again = pub_client.get(f"/library/read/{book_id}/1",
                           headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-tag"] == first.headers["cache-tag"]
    book_page = pub_client.get(f"/library/book/{book_id}")
    assert book_page.headers["cache-tag"] == f"html,b{book_id},b{book_id}-meta"
    home = pub_client.get("/")
    assert home.headers["cache-tag"] == "html,lib"
    # A canonicalising redirect is never edge-stored.
    redirect = pub_client.get(f"/read/{book_id}/1", follow_redirects=False)
    assert redirect.status_code == 301


def test_book_view_moved_to_beacon(pub_client, db):
    from web.api import public as public_api
    book_id = _book(db)
    bumps = []
    orig = public_api._bump_book_view
    public_api._bump_book_view = lambda b: bumps.append(b)
    try:
        assert pub_client.get(f"/api/public/books/{book_id}").status_code == 200
        assert bumps == []
        assert pub_client.post(f"/api/public/books/{book_id}/view").status_code == 204
        assert bumps == [book_id]
        bot = pub_client.post(f"/api/public/books/{book_id}/view",
                              headers={"User-Agent": "Googlebot/2.1"})
        assert bot.status_code == 204 and bumps == [book_id]
    finally:
        public_api._bump_book_view = orig


def test_blocked_page(pub_client):
    import settings_store
    settings_store.update({"geoblock_message": "Not available here."})
    try:
        r = pub_client.get("/blocked")
        assert r.status_code == 403 and "Not available here." in r.text
        assert r.headers["cache-control"] == "no-store"
        # A blocked country is redirected here by Cloudflare; the middleware
        # must not get in the way of rendering it.
        settings_store.update({"geoblock_countries": "CN"})
        r = pub_client.get("/blocked", headers={"CF-IPCountry": "CN"})
        assert r.status_code == 403 and "Not available here." in r.text
    finally:
        settings_store.update({"geoblock_countries": "", "geoblock_message": ""})


# ---------------------------------------------------------------- hooks

def test_save_chapter_purges_narrowly(db):
    book_id = _book(db)
    assert set(_queued(db)) == {f"b{book_id}-c1", f"b{book_id}-meta"}
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    db.save_chapter(book_id=book_id, chapter_number=2, untranslated_content=["x"],
                    translated_content=["Chapter 2", "y"], title="T2")
    assert set(_queued(db)) == {f"b{book_id}-c2", f"b{book_id}-c1", f"b{book_id}-meta"}


def test_book_level_changes_purge_the_book(db):
    book_id = _book(db)
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    db.invalidate_epub_cache(book_id)            # replace-all, substitutions, modules …
    assert set(_queued(db)) == {f"b{book_id}", "lib"}
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    db.update_book(book_id, is_public=False)
    assert set(_queued(db)) == {f"b{book_id}", "lib"}
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    db.update_book(book_id, title="Renamed")
    assert set(_queued(db)) == {f"b{book_id}", "lib"}
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    db.set_chapter_published(book_id, 1, None)   # withdrawn: neighbours' links move
    assert f"b{book_id}" in _queued(db)


def test_clear_keeps_rows_queued_after_the_request(db):
    db.enqueue_cdn_purge(["a", "b"])
    rows = db.pending_cdn_purges()
    max_id = max(i for i, _ in rows)
    db.enqueue_cdn_purge(["a"])                  # arrives while the request is out
    db.clear_cdn_purges(["a", "b"], max_id)
    assert _queued(db) == ["a"]


# ---------------------------------------------------------------- sender

class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_drainer_batches_and_clears(db, monkeypatch):
    from web.services import cdn_purge
    monkeypatch.setenv("CF_API_EMAIL", "e")
    monkeypatch.setenv("CF_API_KEY", "k")
    monkeypatch.setenv("CF_ZONE_ID", "z")
    db.enqueue_cdn_purge([f"t{i}" for i in range(150)] + ["t0", "t1"])
    sent = []
    purger = cdn_purge.CdnPurger(db, sender=lambda body, creds: (sent.append(body) or (True, 200, "")),
                                 clock=_Clock())
    assert purger.drain_once() == 100
    assert len(sent[0]["tags"]) == 100 and len(set(sent[0]["tags"])) == 100
    assert purger.drain_once() == 50
    assert purger.drain_once() == 0 and _queued(db) == []


def test_drainer_backs_off_on_failure(db, monkeypatch):
    from web.services import cdn_purge
    monkeypatch.setenv("CF_API_EMAIL", "e")
    monkeypatch.setenv("CF_API_KEY", "k")
    monkeypatch.setenv("CF_ZONE_ID", "z")
    db.enqueue_cdn_purge(["x"])
    clock = _Clock()
    calls = []
    purger = cdn_purge.CdnPurger(db, sender=lambda b, c: (calls.append(b) or (False, 429, "rate")),
                                 clock=clock, backoff=60)
    assert purger.drain_once() == 0
    assert purger.drain_once() == 0 and len(calls) == 1     # held
    assert _queued(db) == ["x"]                              # kept for the retry
    clock.t += 61
    purger.drain_once()
    assert len(calls) == 2


def test_drainer_without_credentials_discards(db, monkeypatch):
    from web.services import cdn_purge
    for name in ("CF_API_EMAIL", "CF_API_KEY", "CF_ZONE_ID", "R2_ZONE_ID"):
        monkeypatch.delenv(name, raising=False)
    db.enqueue_cdn_purge(["x"])
    purger = cdn_purge.CdnPurger(db, sender=lambda b, c: pytest.fail("sent without creds"),
                                 clock=_Clock())
    purger.drain_once()
    assert _queued(db) == []


def test_scheduled_publish_is_noticed(db):
    from web.services import cdn_purge
    book_id = _book(db)
    db.clear_cdn_purges(_queued(db), 10 ** 9)
    purger = cdn_purge.CdnPurger(db, clock=_Clock())
    soon = (datetime.datetime.now() - datetime.timedelta(seconds=5)).isoformat()
    with db._conn() as conn:   # a scheduled chapter whose time just passed
        conn.cursor().execute(
            "UPDATE chapters SET published_at = ? WHERE book_id = ? AND chapter_number = 1",
            (soon, book_id))
    assert purger.scan_published() == 1
    assert f"b{book_id}-c1" in _queued(db)
    assert purger.scan_published() == 0          # not again within the poll interval


# ---------------------------------------------------------------- zone rules

def test_geoblock_rule():
    import cf_rules
    assert cf_rules.geoblock_rule("www.example.org", []) is None
    rule = cf_rules.geoblock_rule("www.example.org", ["kr", "CN"])
    assert 'ip.src.country in {"CN" "KR"}' in rule["expression"]
    assert '"/api/health*"' in rule["expression"] and '"/blocked"' in rule["expression"]
    assert rule["action_parameters"]["from_value"]["target_url"]["value"] == \
        "https://www.example.org/blocked"


def test_merged_rules_keeps_other_rules():
    import cf_rules
    assets = {"id": "a1", "ref": "assets", "expression": "x", "action": "set_cache_settings",
              "action_parameters": {"cache": True}, "version": "3", "last_updated": "t"}
    wanted = cf_rules.cache_rule("www.example.org")
    rules, changed = cf_rules.merged_rules({"rules": [assets]}, cf_rules.CACHE_REF, wanted)
    assert changed and [r.get("ref") for r in rules] == ["assets", cf_rules.CACHE_REF]
    assert "version" not in rules[0]
    current = {"rules": [assets, {**wanted, "id": "r9", "version": "1"}]}
    rules, changed = cf_rules.merged_rules(current, cf_rules.CACHE_REF, wanted)
    assert not changed
    edited = {**wanted, "expression": "(true)"}
    rules, changed = cf_rules.merged_rules(current, cf_rules.CACHE_REF, edited)
    assert changed and rules[1]["id"] == "r9" and rules[1]["expression"] == "(true)"
    rules, changed = cf_rules.merged_rules(current, cf_rules.CACHE_REF, None)
    assert changed and [r.get("ref") for r in rules] == ["assets"]
