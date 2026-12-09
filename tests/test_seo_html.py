"""The reader routes carry their content in the served HTML (web/seo_html.py).

Google's first-pass indexer reads the raw HTML. Before this, every one of the
~45k reader URLs served the same empty shell titled "Translator", and Search
Console filed 38k of them under "Discovered - currently not indexed". These
tests lock in: real <title> + description + prose on chapter pages, chapter
links on book pages, book links on the library, and real 404s for a private
book / unpublished chapter instead of a 200 shell (a soft 404).
"""
import os

import pytest

from web import seo_html

_dist = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "web", "frontend", "dist")
needs_dist = pytest.mark.skipif(not os.path.isdir(_dist), reason="frontend dist not built")


# ---------------------------------------------------------------- pure functions

BOOK = {"id": 7, "title": "Mirror & Sword", "author": "Zhang <San>",
        "description": "A long tale.\n\nSecond paragraph."}
CHAPTERS = [{"chapter": 1, "title": "Start"}, {"chapter": 2, "title": None}, {"chapter": 3, "title": "End"}]


def test_chapter_page_has_title_description_prose_and_nav():
    ch = {"chapter": 2, "title": None,
          "content": ["Chapter 2", "", "He walked *quickly* into the hall.", "", "Then he stopped."]}
    page = seo_html.chapter_page(BOOK, ch, CHAPTERS, "Boonnovels")
    assert page["title"] == "Chapter 2 — Mirror & Sword — Boonnovels"
    assert page["description"].startswith("He walked quickly into the hall.")
    html = page["html"]
    assert '<div id="ssr">' in html
    assert "<h1>Chapter 2</h1>" in html
    assert "<em>quickly</em>" in html
    assert 'rel="prev" href="/library/read/7/1"' in html
    assert 'rel="next" href="/library/read/7/3"' in html
    assert 'href="/library/book/7"' in html
    assert 'href="/"' in html
    assert "Mirror &amp; Sword" in html and "Zhang &lt;San&gt;" in html


def test_chapter_and_book_json_ld_use_absolute_urls_and_breadcrumbs():
    import json, re
    ch = {"chapter": 2, "title": "Middle", "content": ["Some text."]}
    page = seo_html.chapter_page(
        BOOK, ch, None, "Boonnovels", prev_n=1, next_n=3,
        base_url="https://reader.boondollars.com",
    )
    blocks = [json.loads(m) for m in re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', page["head"], re.S)]
    assert len(blocks) == 2
    assert blocks[0]["@type"] == "Chapter"
    assert blocks[0]["url"] == "https://reader.boondollars.com/library/read/7/2"
    assert blocks[0]["isPartOf"]["url"] == "https://reader.boondollars.com/library/book/7"
    assert blocks[1]["@type"] == "BreadcrumbList"
    assert [e["item"] for e in blocks[1]["itemListElement"]] == [
        "https://reader.boondollars.com/",
        "https://reader.boondollars.com/library/book/7",
        "https://reader.boondollars.com/library/read/7/2",
    ]


def test_about_page_links_back_to_root():
    page = seo_html.about_page("Boonnovels", "SomeUser", base_url="https://reader.boondollars.com")
    assert page["title"] == "About Us — Boonnovels"
    assert 'href="/"' in page["html"]
    assert "SomeUser" in page["html"]
    # No contact settings → no contact line (nothing hard-coded).
    assert "mailto:" not in page["html"]


def test_about_page_contact_addresses_come_from_settings():
    page = seo_html.about_page("Boonnovels", "", contact_email="editor@example.org",
                               abuse_email="abuse@example.org")
    assert '<a href="mailto:editor@example.org">editor@example.org</a>' in page["html"]
    assert '<a href="mailto:abuse@example.org">abuse@example.org</a>' in page["html"]
    only_abuse = seo_html.about_page("Boonnovels", abuse_email='x"<y@example.org')
    assert "mailto:editor" not in only_abuse["html"] and '"<y' not in only_abuse["html"]


def test_chapter_page_edges_have_no_dangling_nav_links():
    first = seo_html.chapter_page(BOOK, {"chapter": 1, "title": "Start", "content": ["x"]}, CHAPTERS, "S")
    assert 'rel="prev"' not in first["html"] and 'rel="next" href="/library/read/7/2"' in first["html"]
    last = seo_html.chapter_page(BOOK, {"chapter": 3, "title": "End", "content": ["x"]}, CHAPTERS, "S")
    assert 'rel="next"' not in last["html"] and 'rel="prev" href="/library/read/7/2"' in last["html"]
    assert last["title"].startswith("Chapter 3: End — ")


def test_description_truncates_on_a_word_boundary():
    words = " ".join(["word"] * 100)
    page = seo_html.chapter_page(BOOK, {"chapter": 1, "content": [words]}, CHAPTERS, "S")
    assert len(page["description"]) <= seo_html.DESCRIPTION_MAX
    assert page["description"].endswith("word…")


def test_chapter_description_unescapes_html_entities_once_and_has_empty_fallback():
    ch = {"chapter": 1, "title": "Opening",
          "content": ['"Hello," said Zhang & Li\'s <System>.']}
    page = seo_html.chapter_page(BOOK, ch, CHAPTERS, "Boonnovels")
    assert page["description"] == '"Hello," said Zhang & Li\'s <System>.'
    shell = '<html><head><title>T</title></head><body><div id="root"></div></body></html>'
    spliced = seo_html.splice(shell, page)
    assert "&amp;amp;" not in spliced and "&amp;lt;" not in spliced
    assert 'content="&quot;Hello,&quot; said Zhang &amp; Li&#x27;s &lt;System&gt;."' in spliced

    # Image-only chapter on a book without a synopsis still gets a fallback description
    bare_book = {"id": 9, "title": "Silent Scroll", "author": "Anon", "description": ""}
    img_only = {"chapter": 4, "title": "Plate", "content": ["⟦IMG:abcd1234⟧"]}
    fallback_page = seo_html.chapter_page(bare_book, img_only, None, "Boonnovels")
    assert "Chapter 4: Plate" in fallback_page["description"]


def test_book_and_chapter_pages_include_cover_image_metadata():
    import json, re
    book_with_cover = BOOK | {"cover_image": "covers/7.jpg"}
    bpage = seo_html.book_page(
        book_with_cover, CHAPTERS, "Boonnovels",
        base_url="https://reader.boondollars.com",
    )
    expected_cover = "https://reader.boondollars.com/api/public/books/7/cover/medium"
    assert f'property="og:image" content="{expected_cover}"' in bpage["head"]
    assert f'<img src="{expected_cover}"' in bpage["html"]
    bld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', bpage["head"], re.S).group(1))
    assert bld["image"] == expected_cover

    cpage = seo_html.chapter_page(
        book_with_cover, {"chapter": 1, "title": "Start", "content": ["x"]}, None,
        "Boonnovels", base_url="https://reader.boondollars.com",
        cover_url="https://cdn.example.com/covers/7_medium.webp",
    )
    assert 'property="og:image" content="https://cdn.example.com/covers/7_medium.webp"' in cpage["head"]
    cld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', cpage["head"], re.S).group(1))
    assert cld["isPartOf"]["image"] == "https://cdn.example.com/covers/7_medium.webp"


def test_illustration_markers_resolve_or_vanish():
    ch = {"chapter": 1, "content": ["⟦IMG:abcd1234⟧", "⟦IMG:ffff0000⟧", "Text."]}
    page = seo_html.chapter_page(BOOK, ch, CHAPTERS, "S", {"abcd1234": "https://cdn/x.jpg"})
    assert '<img src="https://cdn/x.jpg"' in page["html"]
    assert "⟦IMG" not in page["html"]


def test_book_page_lists_every_chapter():
    page = seo_html.book_page(BOOK, CHAPTERS, "Boonnovels")
    assert page["title"] == "Mirror & Sword — Boonnovels"
    assert page["description"] == "A long tale. Second paragraph."
    html = page["html"]
    assert "<p>A long tale.</p><p>Second paragraph.</p>" in html
    for n in (1, 2, 3):
        assert f'href="/library/read/7/{n}"' in html
    assert "Chapter 1: Start" in html and "<li><a href=\"/library/read/7/2\">Chapter 2</a></li>" in html


def test_library_page_links_books():
    page = seo_html.library_page([BOOK | {"published_chapter_count": 3}], "Boonnovels")
    assert page["title"] == "Boonnovels — Translated Web Novels, Free to Read Online"
    assert 'href="/library/book/7"' in page["html"] and "3 chapters" in page["html"]
    # The h1 and the WebSite JSON-LD keep the bare name.
    assert "<h1>Boonnovels</h1>" in page["html"] and '"name": "Boonnovels"' in page["head"]


def test_library_title_setting_overrides_the_default():
    assert seo_html.library_title("Site", "  Custom Title  ") == "Custom Title"
    assert seo_html.library_title("Site", "") == "Site — Translated Web Novels, Free to Read Online"
    page = seo_html.library_page([], "Site", title="Custom Title")
    assert page["title"] == "Custom Title"


def test_splice_replaces_title_and_adds_block_after_root():
    shell = '<html><head><title>Translator</title></head><body><div id="root"></div><script></script></body></html>'
    out = seo_html.splice(shell, {"title": "A <b>", "description": 'say "hi"', "html": '<div id="ssr">X</div>'})
    assert "<title>A &lt;b&gt;</title>" in out and "Translator" not in out
    assert '<meta name="description" content="say &quot;hi&quot;" />' in out
    assert '<div id="root"></div><div id="ssr">X</div>' in out


# ---------------------------------------------------------------- HTTP, public app

@pytest.fixture
def pub_client(public_web_app):
    from tests.api_client import SyncASGIClient
    return SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})


@pytest.fixture
def seo_book(db):
    book_id = db.create_book("Seo Book", author="Author", description="About the book.")
    for n in (1, 2):
        db.save_chapter(book_id=book_id, chapter_number=n,
                        untranslated_content=["第1章", "原文"],
                        translated_content=[f"Chapter {n}", f"Line of chapter {n}."],
                        title=f"Title {n}")
    db.save_chapter(book_id=book_id, chapter_number=3,
                    untranslated_content=["第3章", "原文"],
                    translated_content=["Chapter 3", "Draft line."], title="Draft",
                    publish=False)
    return book_id


@needs_dist
class TestServedHtml:
    @staticmethod
    def _inline_json(html, element_id):
        import json, re
        m = re.search(
            rf'<script type="application/json" id="{re.escape(element_id)}">(.*?)</script>',
            html, re.S,
        )
        return json.loads(m.group(1)) if m else None

    def test_chapter_route_carries_prose_root_link_and_inline_data(self, pub_client, seo_book):
        resp = pub_client.get(f"/library/read/{seo_book}/2")
        assert resp.status_code == 200
        assert "<title>Chapter 2: Title 2 — Seo Book — " in resp.text
        assert "Line of chapter 2." in resp.text
        assert 'href="/"' in resp.text
        assert f'rel="prev" href="/library/read/{seo_book}/1"' in resp.text
        assert 'rel="next"' not in resp.text  # ch3 is a draft
        assert '<meta name="description"' in resp.text
        inlined = self._inline_json(resp.text, "chapter-data")
        assert inlined is not None
        assert inlined["bookId"] == seo_book
        assert inlined["book"]["title"] == "Seo Book"
        assert inlined["chapter"]["chapter"] == 2
        assert inlined["chapter"]["content"] == ["Line of chapter 2."]
        assert inlined["chapter"]["has_source"] is True
        assert "untranslated" not in inlined["chapter"]
        assert "原文" not in resp.text
        assert inlined["prev"] == {"chapter": 1, "title": "Title 1"}
        assert inlined["next"] is None  # ch3 is a draft
        assert self._inline_json(resp.text, "site-data") is not None

        # Legacy /read/{id}/{n} and leading-zero IDs 301 permanently to canonical
        for non_canon in (f"/read/{seo_book}/2", f"/library/read/{seo_book}/02",
                          f"/library/read/0{seo_book}/2"):
            legacy = pub_client.get(non_canon, follow_redirects=False)
            assert legacy.status_code == 301, non_canon
            assert legacy.headers["location"] == f"/library/read/{seo_book}/2"

    def test_book_route_lists_published_chapters_and_inlines_data(self, pub_client, seo_book):
        resp = pub_client.get(f"/library/book/{seo_book}")
        assert resp.status_code == 200
        assert "<title>Seo Book — " in resp.text
        assert 'href="/"' in resp.text
        assert f'href="/library/read/{seo_book}/2"' in resp.text
        assert f'href="/library/read/{seo_book}/3"' not in resp.text
        assert "Draft line." not in resp.text
        inlined = self._inline_json(resp.text, "book-data")
        assert inlined is not None
        assert inlined["bookId"] == seo_book
        assert [c[0] if isinstance(c, list) else c["chapter"] for c in inlined["chapters"]] == [1, 2]

    def test_library_route_links_the_book(self, pub_client, seo_book):
        resp = pub_client.get("/")
        assert resp.status_code == 200
        assert f'href="/library/book/{seo_book}"' in resp.text

    def test_missing_book_chapter_and_unknown_library_paths_are_real_404s(self, pub_client, seo_book):
        assert pub_client.get("/library/book/999999").status_code == 404
        assert pub_client.get("/library/read/999999/1").status_code == 404
        assert pub_client.get(f"/library/read/{seo_book}/999").status_code == 404
        # an unpublished chapter is not acknowledged either (on either path shape)
        assert pub_client.get(f"/library/read/{seo_book}/3").status_code == 404
        assert pub_client.get(f"/read/{seo_book}/3").status_code == 404
        # unknown paths under /library/ or /read/ must 404 instead of serving a 200 shell
        for bogus in ("/library/whatever", "/library/book/notanumber", "/read/bogus",
                      "/404.html", "/503.html", "/502.html"):
            assert pub_client.get(bogus).status_code == 404, bogus
        idx = pub_client.get("/index.html", follow_redirects=False)
        assert idx.status_code == 301 and idx.headers["location"] == "/"
        fav = pub_client.get("/favicon.ico", follow_redirects=False)
        assert fav.status_code == 301 and fav.headers["location"] == "/favicon.png"

    def test_private_book_is_404(self, pub_client, db, seo_book):
        db.update_book(seo_book, is_public=False)
        assert pub_client.get(f"/library/book/{seo_book}").status_code == 404
        assert pub_client.get(f"/library/read/{seo_book}/1").status_code == 404
        assert pub_client.get(f"/read/{seo_book}/1").status_code == 404


def test_get_adjacent_chapters_respects_published_only(db, seo_book):
    assert db.get_adjacent_chapters(seo_book, 1, published_only=True) == (
        None, {"chapter": 2, "title": "Title 2"}
    )
    assert db.get_adjacent_chapters(seo_book, 2, published_only=True) == (
        {"chapter": 1, "title": "Title 1"}, None
    )
    assert db.get_adjacent_chapters(seo_book, 2, published_only=False) == (
        {"chapter": 1, "title": "Title 1"}, {"chapter": 3, "title": "Draft"}
    )


def test_pages_carry_social_tags_and_chapter_dates():
    ch = {"chapter": 1, "title": "Start", "content": ["He said \"hi\" & left."],
          "translation_date": "2026-05-02T10:00:00", "published_at": "2026-05-01T08:00:00"}
    page = seo_html.chapter_page(BOOK, ch, CHAPTERS, "Boonnovels",
                                 base_url="https://reader.example.com")
    html = seo_html.splice("<html><head><title>x</title></head><body></body></html>", page)
    assert '<meta property="og:type" content="article" />' in html
    assert '<meta property="og:title" content="Chapter 1: Start — Mirror &amp; Sword" />' in html
    assert '<meta property="og:url" content="https://reader.example.com/library/read/7/1" />' in html
    assert '<meta property="og:site_name" content="Boonnovels" />' in html
    assert '<meta property="og:description" content="He said &quot;hi&quot; &amp; left." />' in html
    assert '<meta name="twitter:card" content="summary" />' in html  # BOOK has no cover
    assert '"datePublished": "2026-05-01T08:00:00+' in html
    assert '"dateModified": "2026-05-02T10:00:00+' in html

    # No base URL configured: no relative og:url, and no dates invented.
    bare = seo_html.splice("<html><head><title>x</title></head><body></body></html>",
                           seo_html.chapter_page(BOOK, {"chapter": 1, "content": ["x"]},
                                                 CHAPTERS, "Boonnovels"))
    assert "og:url" not in bare and "datePublished" not in bare

    book = seo_html.book_page(dict(BOOK, cover_image="c.png"), CHAPTERS, "Boonnovels",
                              base_url="https://reader.example.com")
    html = seo_html.splice("<html><head><title>x</title></head><body></body></html>", book)
    assert '<meta property="og:type" content="book" />' in html
    assert '<meta name="twitter:card" content="summary_large_image" />' in html


def test_ssr_block_hides_while_the_spa_boots_and_reveals_if_it_never_mounts():
    """Module-capable browsers mark <html data-ssr-hide> (the bundle is about
    to replace the block, so don't flash it); the mark is lifted if #ssr is
    still there after SSR_REVEAL_MS. Without JS nothing is hidden."""
    body = seo_html.about_page("Boonnovels", "")["html"]
    assert body.startswith('<div id="ssr"><script>')          # runs before any content
    assert "html[data-ssr-hide] #ssr{display:none}" in body
    assert "'noModule' in document.createElement('script')" in body
    assert f"removeAttribute('data-ssr-hide')}},{seo_html.SSR_REVEAL_MS})" in body
