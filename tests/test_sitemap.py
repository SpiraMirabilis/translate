"""Sitemap generation, publication, and reader canonical tags.

Covers sitemap.py (URL collection, splitting, atomic publication), the
admin-only API (web/api/sitemap.py) and the two things the public process
does with the result: serve /sitemap.xml off disk and advertise it in
robots.txt. The canonical-tag tests belong here too — the tags exist to
agree with the URLs the sitemap lists.
"""
import os

import pytest

import sitemap as sm

BASE = "https://reader.example.com"


def _locs(xml_bytes):
    from xml.etree import ElementTree as ET
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring(xml_bytes)
    return [e.text for e in root.findall(".//s:loc", ns)]


@pytest.fixture
def sitemap_dir(tmp_path, monkeypatch):
    """Where the app under test serves generated files from.

    create_app resolves the directory once, at startup, from
    config.script_dir — the same tmp_path the db/app fixtures share. The
    env override is cleared so a real SITEMAP_DIR in the developer's shell
    can't redirect a test at a live directory.
    """
    monkeypatch.delenv("SITEMAP_DIR", raising=False)
    return os.path.join(str(tmp_path) + "/", "sitemaps")


@pytest.fixture
def seeded_book(db):
    """One public book: chapters 1-3 published, chapter 4 a draft."""
    book_id = db.create_book("Sitemap Book", author="A")
    for n in (1, 2, 3):
        db.save_chapter(book_id=book_id, chapter_number=n,
                        untranslated_content=[f"原文 {n}"],
                        translated_content=[f"Chapter {n}", f"Line {n}"],
                        title=f"Title {n}")
    db.save_chapter(book_id=book_id, chapter_number=4,
                    untranslated_content=["原文 4"],
                    translated_content=["Chapter 4", "Line 4"],
                    title="Draft", publish=False)
    return book_id


class TestCollectUrls:
    def test_library_book_and_published_chapters(self, db, seeded_book):
        locs = [e["loc"] for e in sm.collect_urls(db, BASE)]
        assert locs[0] == f"{BASE}/"          # the Library is the root
        assert f"{BASE}/library/about" in locs
        assert f"{BASE}/library" not in locs   # ...and /library 301s there
        assert f"{BASE}/library/book/{seeded_book}" in locs
        for n in (1, 2, 3):
            assert f"{BASE}/library/read/{seeded_book}/{n}" in locs

    def test_draft_chapter_excluded(self, db, seeded_book):
        locs = [e["loc"] for e in sm.collect_urls(db, BASE)]
        assert f"{BASE}/library/read/{seeded_book}/4" not in locs

    def test_private_book_excluded(self, db, seeded_book):
        db.update_book(seeded_book, is_public=False)
        locs = [e["loc"] for e in sm.collect_urls(db, BASE)]
        assert all(f"/book/{seeded_book}" not in loc for loc in locs)
        assert all(f"/read/{seeded_book}/" not in loc for loc in locs)

    def test_empty_draft_only_book_excluded(self, db, seeded_book):
        empty_book = db.create_book("Empty Stub Book", author="B")
        db.save_chapter(book_id=empty_book, chapter_number=1,
                        untranslated_content=["原文"],
                        translated_content=["Chapter 1", "Draft only."],
                        title="Draft", publish=False)
        locs = [e["loc"] for e in sm.collect_urls(db, BASE)]
        assert f"{BASE}/library/book/{empty_book}" not in locs
        locs_no_ch = [e["loc"] for e in sm.collect_urls(db, BASE, include_chapters=False)]
        assert f"{BASE}/library/book/{empty_book}" not in locs_no_ch

    def test_trailing_slash_on_base_is_normalised(self, db, seeded_book):
        locs = [e["loc"] for e in sm.collect_urls(db, BASE + "/")]
        assert f"{BASE}/" in locs and f"{BASE}//" not in locs

    def test_no_duplicate_locs(self, db, seeded_book):
        locs = [e["loc"] for e in sm.collect_urls(db, BASE)]
        assert len(locs) == len(set(locs))

    def test_include_chapters_false(self, db, seeded_book):
        locs = [e["loc"] for e in sm.collect_urls(db, BASE, include_chapters=False)]
        assert f"{BASE}/library/book/{seeded_book}" in locs
        assert all("/library/read/" not in loc for loc in locs)


class TestBuild:
    def test_always_builds_permanent_index_with_core_and_chapters(self, db, seeded_book):
        result = sm.build(db, BASE)
        assert result["index"] is True
        names = [n for n, _ in result["files"]]
        assert names == ["sitemap.xml", "sitemap-core.xml", "sitemap-chapters-1.xml"]
        index_locs = _locs(result["files"][0][1])
        assert index_locs == [f"{BASE}/sitemap-core.xml", f"{BASE}/sitemap-chapters-1.xml"]
        core_locs = _locs(result["files"][1][1])
        assert core_locs[0] == f"{BASE}/"
        assert f"{BASE}/library/about" in core_locs
        assert f"{BASE}/library/book/{seeded_book}" in core_locs
        assert all("/library/read/" not in loc for loc in core_locs)
        chap_locs = _locs(result["files"][2][1])
        assert chap_locs == [f"{BASE}/library/read/{seeded_book}/{n}" for n in (1, 2, 3)]
        assert result["url_count"] == len(core_locs) + len(chap_locs)

    def test_splits_chapter_parts_over_limit_and_keeps_books_in_id_order(
            self, db, seeded_book, monkeypatch):
        second = db.create_book("AAA Alphabetically Earlier Book", author="B")
        for n in (1, 2):
            db.save_chapter(book_id=second, chapter_number=n,
                            untranslated_content=[f"原文 {n}"],
                            translated_content=[f"Chapter {n}", f"Line {n}"],
                            title=f"Title {n}")
        # Core has 4 URLs (/, /library/about, 2 books); chapters have 3 + 2 = 5.
        # At limit=4, core stays in sitemap-core.xml while chapters split cleanly
        # on book boundaries ordered by book_id ASC (seeded_book before second,
        # despite second sorting earlier alphabetically).
        monkeypatch.setattr(sm, "MAX_URLS_PER_FILE", 4)
        result = sm.build(db, BASE)
        assert result["index"] is True
        names = [n for n, _ in result["files"]]
        assert names == ["sitemap.xml", "sitemap-core.xml",
                         "sitemap-chapters-1.xml", "sitemap-chapters-2.xml"]
        part1 = _locs(result["files"][2][1])
        part2 = _locs(result["files"][3][1])
        assert part1 == [f"{BASE}/library/read/{seeded_book}/{n}" for n in (1, 2, 3)]
        assert part2 == [f"{BASE}/library/read/{second}/{n}" for n in (1, 2)]
        part_locs = [loc for _, data in result["files"][1:] for loc in _locs(data)]
        assert len(part_locs) == result["url_count"] == len(set(part_locs))

    def test_index_lastmod_uses_real_child_lastmod_not_build_clock(self, db, seeded_book):
        # Set a historical timestamp on the book's chapters and verify the index
        # carries that real timestamp rather than datetime.now().
        old_ts = "2024-01-15T10:20:30"
        with db._conn() as conn:
            conn.cursor().execute(
                "UPDATE chapters SET translation_date = ?, published_at = ? WHERE book_id = ?",
                (old_ts, old_ts, seeded_book),
            )
            conn.cursor().execute(
                "UPDATE books SET created_date = ? WHERE id = ?",
                (old_ts, seeded_book),
            )
        index_xml = sm.build(db, BASE)["files"][0][1].decode()
        assert "2024-01-15T10:20:30" in index_xml

    def test_scheduled_chapter_published_at_updates_core_and_book_lastmod(self, db, seeded_book):
        # Chapter translated in Jan, released via schedule in June: core sitemap,
        # root "/", and book entry must all carry the June release timestamp.
        with db._conn() as conn:
            conn.cursor().execute(
                "UPDATE chapters SET translation_date = ?, published_at = ? WHERE book_id = ?",
                ("2026-01-01T10:00:00", "2026-06-01T10:00:00", seeded_book),
            )
            conn.cursor().execute(
                "UPDATE books SET created_date = ? WHERE id = ?",
                ("2026-01-01T00:00:00", seeded_book),
            )
        result = sm.build(db, BASE)
        index_xml = result["files"][0][1].decode()
        core_xml = result["files"][1][1].decode()
        assert index_xml.count("2026-06-01T10:00:00") == 2
        assert core_xml.count("2026-06-01T10:00:00") == 2  # "/" and "/library/book/{id}"

    def test_lastmod_is_w3c_and_present(self, db, seeded_book):
        from datetime import datetime
        files = sm.build(db, BASE)["files"]
        for name, data in files:
            xml = data.decode()
            assert "<lastmod>" in xml, name
            for line in xml.splitlines():
                if "<lastmod>" in line:
                    value = line.strip()[len("<lastmod>"):-len("</lastmod>")]
                    dt = datetime.fromisoformat(value)   # raises if malformed
                    assert dt.tzinfo is not None, "lastmod must carry an offset"


class TestW3CDatetime:
    def test_naive_gets_local_offset(self):
        out = sm.w3c_datetime("2026-04-21T15:25:23.605674")
        assert out.startswith("2026-04-21T15:25:23")
        assert out[19] in "+-"          # offset appended, seconds precision

    def test_aware_preserved(self):
        assert sm.w3c_datetime("2026-04-21T15:25:23+02:00") == "2026-04-21T15:25:23+02:00"

    def test_newest_compares_mixed_offsets_by_utc_instant(self):
        # 12:00-05:00 is 17:00Z, which is later than 15:00+00:00 despite sorting earlier lexicographically.
        assert sm._newest("2026-06-01T12:00:00-05:00", "2026-06-01T15:00:00+00:00") == "2026-06-01T12:00:00-05:00"

    def test_unparseable_is_none(self):
        assert sm.w3c_datetime("not a date") is None
        assert sm.w3c_datetime(None) is None
        assert sm.w3c_datetime("") is None


class TestSitemapApi:
    def test_requires_session(self, api_client):
        assert api_client.get("/api/sitemap.xml").status_code == 401
        assert api_client.get("/api/sitemap/status").status_code == 401
        assert api_client.get("/api/sitemap.zip").status_code == 401

    def test_absent_from_public_process(self, public_web_app):
        from tests.api_client import SyncASGIClient
        client = SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})
        # The public process 404s it — the router is never registered there.
        assert client.get("/api/sitemap.xml").status_code == 404

    def test_status_and_download(self, admin_client, seeded_book, monkeypatch):
        monkeypatch.setenv("SITE_BASE_URL", BASE)
        resp = admin_client.get("/api/sitemap/status?refresh=true")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["base_url"] == BASE
        assert body["index"] is True
        assert body["url_count"] >= 6     # library + about + book + 3 chapters
        assert [f["name"] for f in body["files"]] == [
            "sitemap.xml", "sitemap-core.xml", "sitemap-chapters-1.xml"
        ]

        resp = admin_client.get("/api/sitemap.xml")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/xml")
        assert "sitemap.xml" in resp.headers["content-disposition"]
        assert f"{BASE}/sitemap-core.xml" in _locs(resp.content)
        assert f"{BASE}/sitemap-chapters-1.xml" in _locs(resp.content)

    def test_base_query_override(self, admin_client, seeded_book):
        resp = admin_client.get("/api/sitemap.xml?base=https://other.example.com")
        assert resp.status_code == 200
        assert all(loc.startswith("https://other.example.com/") for loc in _locs(resp.content))

    def test_missing_base_url_is_400(self, admin_client, monkeypatch):
        monkeypatch.delenv("SITE_BASE_URL", raising=False)
        monkeypatch.delenv("READER_BASE_URL", raising=False)
        from web.api import sitemap as api_sitemap
        monkeypatch.setattr(api_sitemap, "_config", None)
        assert admin_client.get("/api/sitemap.xml").status_code == 400

    def test_scheme_required(self, admin_client):
        resp = admin_client.get("/api/sitemap.xml?base=reader.example.com")
        assert resp.status_code == 400

    def test_zip_contains_every_file(self, admin_client, seeded_book, monkeypatch):
        monkeypatch.setattr(sm, "MAX_URLS_PER_FILE", 2)
        resp = admin_client.get(f"/api/sitemap.zip?base={BASE}&refresh=true")
        assert resp.status_code == 200
        import io, zipfile
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            names = zf.namelist()
            assert names[0] == "sitemap.xml"
            assert len(names) > 1
            assert all(zf.read(n).startswith(b"<?xml") for n in names)


class TestWriteFiles:
    def test_writes_and_prunes_stale_parts(self, tmp_path):
        out = str(tmp_path / "sitemaps")
        sm.write_files([("sitemap.xml", b"<a/>"), ("sitemap-1.xml", b"<b/>"),
                        ("sitemap-2.xml", b"<c/>")], out)
        assert sorted(os.listdir(out)) == ["sitemap-1.xml", "sitemap-2.xml", "sitemap.xml"]

        # A catalog that shrinks back to one file must not leave the old
        # parts being served (and crawled) forever.
        sm.write_files([("sitemap.xml", b"<z/>")], out)
        assert os.listdir(out) == ["sitemap.xml"]
        assert (tmp_path / "sitemaps" / "sitemap.xml").read_bytes() == b"<z/>"

    def test_leaves_no_partial_files(self, tmp_path):
        out = str(tmp_path / "sitemaps")
        sm.write_files([("sitemap.xml", b"<a/>")], out)
        assert not [n for n in os.listdir(out) if n.endswith(".partial")]
        # Generated files are world-readable (0644), not mkstemp's 0600.
        mode = os.stat(os.path.join(out, "sitemap.xml")).st_mode & 0o777
        assert mode == 0o644

    def test_unrelated_files_untouched(self, tmp_path):
        out = tmp_path / "sitemaps"
        out.mkdir()
        (out / "notes.txt").write_text("keep me")
        sm.write_files([("sitemap.xml", b"<a/>")], str(out))
        assert (out / "notes.txt").read_text() == "keep me"


class TestOutputDir:
    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("SITEMAP_DIR", "/var/www/maps/")
        assert sm.resolve_output_dir() == "/var/www/maps"

    def test_defaults_under_script_dir(self, monkeypatch, tmp_path):
        monkeypatch.delenv("SITEMAP_DIR", raising=False)

        class Cfg:
            script_dir = str(tmp_path) + "/"
        assert sm.resolve_output_dir(Cfg()) == os.path.join(str(tmp_path) + "/", "sitemaps")


class TestPublishApi:
    def test_publish_writes_files_and_reports_them(self, admin_client, seeded_book,
                                                   monkeypatch, tmp_path):
        out = str(tmp_path / "published")
        monkeypatch.setenv("SITEMAP_DIR", out)
        monkeypatch.setenv("SITE_BASE_URL", BASE)

        resp = admin_client.post("/api/sitemap/publish")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "ok"
        assert body["published"]["exists"] is True
        assert body["published"]["url"] == f"{BASE}/sitemap.xml"
        assert os.path.isfile(os.path.join(out, "sitemap.xml"))
        assert os.path.isfile(os.path.join(out, "sitemap-core.xml"))
        assert os.path.isfile(os.path.join(out, "sitemap-chapters-1.xml"))
        assert f"{BASE}/sitemap-chapters-1.xml" in _locs(
            open(os.path.join(out, "sitemap.xml"), "rb").read())
        assert f"{BASE}/library/read/{seeded_book}/1" in _locs(
            open(os.path.join(out, "sitemap-chapters-1.xml"), "rb").read())

    def test_status_reports_missing_publication(self, admin_client, seeded_book,
                                                monkeypatch, tmp_path):
        monkeypatch.setenv("SITEMAP_DIR", str(tmp_path / "empty"))
        monkeypatch.setenv("SITE_BASE_URL", BASE)
        body = admin_client.get("/api/sitemap/status?refresh=true").json()
        assert body["published"]["exists"] is False
        assert body["published"]["files"] == []


class TestPublicSitemapFile:
    """The public process serves the generated file and nothing else."""

    @pytest.fixture
    def public_client(self, public_web_app):
        from tests.api_client import SyncASGIClient
        return SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})

    def test_404_before_anything_is_published(self, sitemap_dir, public_client):
        assert public_client.get("/sitemap.xml").status_code == 404

    def test_serves_published_file(self, sitemap_dir, public_client):
        sm.write_files([("sitemap.xml", b"<urlset/>")], sitemap_dir)
        resp = public_client.get("/sitemap.xml")
        assert resp.status_code == 200
        assert resp.content == b"<urlset/>"
        assert resp.headers["content-type"].startswith("application/xml")

    def test_serves_index_parts(self, sitemap_dir, public_client):
        sm.write_files([("sitemap.xml", b"<sitemapindex/>"),
                        ("sitemap-core.xml", b"<urlset/>"),
                        ("sitemap-chapters-1.xml", b"<urlset/>"),
                        ("sitemap-1.xml", b"<urlset/>")],
                       sitemap_dir)
        assert public_client.get("/sitemap-core.xml").content == b"<urlset/>"
        assert public_client.get("/sitemap-chapters-1.xml").content == b"<urlset/>"
        assert public_client.get("/sitemap-1.xml").content == b"<urlset/>"
        assert public_client.get("/sitemap-chapters-9.xml").status_code == 404
        assert public_client.get("/sitemap-9.xml").status_code == 404

    def test_head_answers_like_get_without_a_body(self, sitemap_dir, public_client):
        # Sitemap validators and uptime monitors probe with HEAD; a 405 reads
        # to them as a broken sitemap.
        sm.write_files([("sitemap.xml", b"<sitemapindex/>"),
                        ("sitemap-core.xml", b"<urlset/>"),
                        ("sitemap-chapters-1.xml", b"<urlset/>")],
                       sitemap_dir)
        for path in ("/sitemap.xml", "/sitemap-core.xml", "/sitemap-chapters-1.xml"):
            resp = public_client.request("HEAD", path)
            assert resp.status_code == 200, path
            assert resp.content == b""
            assert resp.headers["content-type"].startswith("application/xml")
            assert int(resp.headers["content-length"]) > 0
        assert public_client.request("HEAD", "/sitemap-9.xml").status_code == 404

    def test_no_path_traversal(self, sitemap_dir, public_client):
        resp = public_client.get("/sitemap-..%2F..%2Fetc%2Fpasswd.xml")
        assert resp.status_code == 404

    def test_robots_advertises_only_a_published_sitemap(self, sitemap_dir, public_client,
                                                        monkeypatch):
        monkeypatch.setenv("SITE_BASE_URL", BASE)
        assert "Sitemap:" not in public_client.get("/robots.txt").text
        sm.write_files([("sitemap.xml", b"<urlset/>")], sitemap_dir)
        assert f"Sitemap: {BASE}/sitemap.xml" in public_client.get("/robots.txt").text


class TestCanonicalTags:
    """Reader pages name one canonical URL — the /library form the sitemap
    lists — so /read/{id}/{n} and /library/read/{id}/{n} don't compete."""

    @pytest.fixture
    def public_client(self, public_web_app, monkeypatch):
        from tests.api_client import SyncASGIClient
        return SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})

    @pytest.fixture(autouse=True)
    def base_url(self, monkeypatch):
        monkeypatch.setenv("SITE_BASE_URL", BASE)

    def _canonical(self, html):
        import re
        m = re.search(r'<link rel="canonical" href="([^"]+)"', html)
        return m.group(1) if m else None

    def test_chapter_route(self, public_client, seeded_book):
        html = public_client.get(f"/library/read/{seeded_book}/2").text
        assert self._canonical(html) == f"{BASE}/library/read/{seeded_book}/2"

    def test_legacy_read_route_redirects_permanently_to_library_form(self, public_client, seeded_book):
        resp = public_client.get(f"/read/{seeded_book}/2", follow_redirects=False)
        assert resp.status_code == 301
        assert resp.headers["location"] == f"/library/read/{seeded_book}/2"
        # Query string survives the redirect
        qs = public_client.get(f"/read/{seeded_book}/2?modal=comments", follow_redirects=False)
        assert qs.status_code == 301
        assert qs.headers["location"] == f"/library/read/{seeded_book}/2?modal=comments"
        html = public_client.get(f"/read/{seeded_book}/2", follow_redirects=True).text
        assert self._canonical(html) == f"{BASE}/library/read/{seeded_book}/2"

    def test_book_route(self, public_client, seeded_book):
        html = public_client.get(f"/library/book/{seeded_book}").text
        assert self._canonical(html) == f"{BASE}/library/book/{seeded_book}"
        # Trailing slash 301s to the clean canonical path
        ts = public_client.get(f"/library/book/{seeded_book}/", follow_redirects=False)
        assert ts.status_code == 301 and ts.headers["location"] == f"/library/book/{seeded_book}"

    def test_chapterless_reader_redirects_to_the_book(self, public_client, seeded_book):
        for path in (f"/read/{seeded_book}", f"/library/read/{seeded_book}"):
            resp = public_client.get(path, follow_redirects=False)
            assert resp.status_code == 301, path
            assert resp.headers["location"] == f"/library/book/{seeded_book}", path

    def test_about_route_has_canonical_and_ssr(self, public_client):
        resp = public_client.get("/library/about")
        assert resp.status_code == 200
        assert self._canonical(resp.text) == f"{BASE}/library/about"
        assert '<a href="/">' in resp.text
        assert "<title>About Us — " in resp.text

    def test_library_route_redirects_to_the_root(self, public_client):
        resp = public_client.get("/library", follow_redirects=False)
        assert resp.status_code == 301 and resp.headers["location"] == "/"

    def test_root_is_the_library_canonical(self, public_client):
        # The root IS the Library: it names itself, and /library 301s here,
        # so the two never compete as two URLs for one page.
        assert self._canonical(public_client.get("/").text) == f"{BASE}/"

    def test_rss_autodiscovery_still_spliced(self, public_client, seeded_book):
        html = public_client.get(f"/library/read/{seeded_book}/2").text
        assert f'href="/api/public/books/{seeded_book}/feed.rss"' in html
        assert "around=" not in html

    def test_no_base_url_no_tag(self, public_client, seeded_book, monkeypatch):
        monkeypatch.delenv("SITE_BASE_URL", raising=False)
        monkeypatch.delenv("READER_BASE_URL", raising=False)
        html = public_client.get(f"/library/read/{seeded_book}/2").text
        assert self._canonical(html) is None
