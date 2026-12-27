"""HTTP-level tests for the admin books API (web/api/books.py routes).

Exercises the real FastAPI app (create_app with injected fake config/logger
on a tmp SQLite DB) through httpx.ASGITransport — see tests/api_client.py.
Admin routes authenticate via the real /api/auth/login flow (session cookie).
"""
import pytest


def _create_book(admin_client, title="HTTP Test Book", **extra):
    resp = admin_client.post("/api/books", json={"title": title, "author": "Author A", **extra})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["title"] == title
    return body["id"]


class TestAuth:
    def test_admin_routes_require_session(self, api_client):
        resp = api_client.get("/api/books")
        assert resp.status_code == 401

    def test_wrong_password_rejected(self, api_client):
        resp = api_client.post("/api/auth/login", json={"password": "nope"})
        assert resp.status_code == 403


class TestBooksCrud:
    def test_create_update_list(self, admin_client):
        book_id = _create_book(admin_client)

        # Update
        resp = admin_client.put(
            f"/api/books/{book_id}",
            json={"author": "Author B", "status": "completed"})
        assert resp.status_code == 200, resp.text
        # module_task is the background backfill spawned when the update
        # changes the enabled-module set — null for a plain metadata update.
        assert resp.json() == {"status": "ok", "module_task": None}

        # Detail reflects the update
        resp = admin_client.get(f"/api/books/{book_id}")
        assert resp.status_code == 200
        book = resp.json()
        assert book["author"] == "Author B"
        assert book["status"] == "completed"

        # List includes it
        resp = admin_client.get("/api/books")
        assert resp.status_code == 200
        books = resp.json()["books"]
        assert any(b["id"] == book_id and b["title"] == "HTTP Test Book"
                   for b in books)

    def test_source_title_round_trip(self, admin_client):
        book_id = _create_book(admin_client, title="Mirror Book", source_title="神帝之镜")
        assert admin_client.get(f"/api/books/{book_id}").json()["source_title"] == "神帝之镜"

        resp = admin_client.put(f"/api/books/{book_id}", json={"source_title": "  镜中神帝 "})
        assert resp.status_code == 200, resp.text
        assert admin_client.get(f"/api/books/{book_id}").json()["source_title"] == "镜中神帝"
        books = admin_client.get("/api/books").json()["books"]
        assert next(b for b in books if b["id"] == book_id)["source_title"] == "镜中神帝"

        # Public detail + Library payload carry it too
        assert admin_client.get(f"/api/public/books/{book_id}").json()["source_title"] == "镜中神帝"
        pub = admin_client.get("/api/public/books").json()["books"]
        assert next(b for b in pub if b["id"] == book_id)["source_title"] == "镜中神帝"

        # An empty string clears it (stored as NULL); omitting it leaves it alone
        admin_client.put(f"/api/books/{book_id}", json={"source_title": ""})
        assert admin_client.get(f"/api/books/{book_id}").json()["source_title"] is None

    def test_source_urls_round_trip(self, admin_client):
        book_id = _create_book(admin_client, source_urls=["uukanshu.cc/book/23222/",
                                                          "https://twkan.com/book/9486.html"])
        book = admin_client.get(f"/api/books/{book_id}").json()
        assert book["source_url"] == "https://uukanshu.cc/book/23222/"
        assert book["source_urls"] == ["https://uukanshu.cc/book/23222/", "https://twkan.com/book/9486.html"]
        # Reorder: the list wins over a stale single field sent alongside it.
        resp = admin_client.put(f"/api/books/{book_id}", json={
            "source_url": "https://uukanshu.cc/book/23222/",
            "source_urls": ["https://twkan.com/book/9486.html", "http://www.uukanshu.cc/book/23222",
                            "https://uukanshu.cc/book/23222/"]})
        assert resp.status_code == 200, resp.text
        book = admin_client.get(f"/api/books/{book_id}").json()
        assert book["source_url"] == "https://twkan.com/book/9486.html"
        assert book["source_urls"] == ["https://twkan.com/book/9486.html", "http://www.uukanshu.cc/book/23222"]
        # The old single field still replaces the primary.
        admin_client.put(f"/api/books/{book_id}", json={"source_url": "https://ixdzs.tw/read/1/"})
        assert admin_client.get(f"/api/books/{book_id}").json()["source_urls"] == [
            "https://ixdzs.tw/read/1/", "http://www.uukanshu.cc/book/23222"]
        admin_client.put(f"/api/books/{book_id}", json={"source_urls": []})
        book = admin_client.get(f"/api/books/{book_id}").json()
        assert book["source_url"] is None and book["source_urls"] == []

    def test_source_urls_rejects_non_urls(self, admin_client):
        book_id = _create_book(admin_client)
        resp = admin_client.put(f"/api/books/{book_id}", json={"source_urls": ["not a url"]})
        assert resp.status_code == 400

    def test_original_url_round_trip(self, admin_client):
        book_id = _create_book(admin_client, title="Orig Book", original_url="book.qidian.com/info/1/")
        assert admin_client.get(f"/api/books/{book_id}").json()["original_url"] == "https://book.qidian.com/info/1/"
        assert admin_client.put(f"/api/books/{book_id}", json={"original_url": "not a url"}).status_code == 400
        admin_client.put(f"/api/books/{book_id}", json={"original_url": ""})
        assert admin_client.get(f"/api/books/{book_id}").json()["original_url"] is None

    def test_original_url_cannot_also_be_a_source(self, admin_client):
        resp = admin_client.post("/api/books", json={
            "title": "Overlap", "source_urls": ["https://twkan.com/book/1.html"],
            "original_url": "twkan.com/book/1.html"})
        assert resp.status_code == 400
        assert not any(b["title"] == "Overlap" for b in admin_client.get("/api/books").json()["books"])

        book_id = _create_book(admin_client, title="Overlap 2", original_url="https://www.qidian.com/book/1/")
        resp = admin_client.put(f"/api/books/{book_id}", json={"source_urls": ["qidian.com/book/1/"]})
        assert resp.status_code == 400 and "original publication" in resp.json()["detail"]

    def test_nu_title_round_trip(self, admin_client):
        book_id = _create_book(admin_client, title="NU Book", nu_title="Mirror of the Emperor God")
        assert admin_client.get(f"/api/books/{book_id}").json()["nu_title"] == "Mirror of the Emperor God"

        admin_client.put(f"/api/books/{book_id}", json={"nu_title": " Divine Emperor's Mirror "})
        assert admin_client.get(f"/api/books/{book_id}").json()["nu_title"] == "Divine Emperor's Mirror"
        books = admin_client.get("/api/books").json()["books"]
        assert next(b for b in books if b["id"] == book_id)["nu_title"] == "Divine Emperor's Mirror"

        # The public book page shows it ("also known as"); the Library list carries
        # it for search, but only where it differs from our own title
        assert admin_client.get(f"/api/public/books/{book_id}").json()["nu_title"] == "Divine Emperor's Mirror"
        pub = admin_client.get("/api/public/books").json()["books"]
        assert next(b for b in pub if b["id"] == book_id)["nu_title"] == "Divine Emperor's Mirror"
        admin_client.put(f"/api/books/{book_id}", json={"nu_title": "nu book"})
        pub = admin_client.get("/api/public/books").json()["books"]
        assert next(b for b in pub if b["id"] == book_id)["nu_title"] is None

        admin_client.put(f"/api/books/{book_id}", json={"nu_title": ""})
        assert admin_client.get(f"/api/books/{book_id}").json()["nu_title"] is None

    def test_omitted_trad_to_simp_is_kept(self, admin_client):
        # The edit form doesn't send trad_to_simp; a save must not clear it.
        book_id = _create_book(admin_client, title="Trad Book")
        admin_client.put(f"/api/books/{book_id}", json={"trad_to_simp": 1})
        admin_client.put(f"/api/books/{book_id}", json={"status": "hiatus"})
        assert admin_client.get(f"/api/books/{book_id}").json()["trad_to_simp"] == 1

        admin_client.put(f"/api/books/{book_id}", json={"trad_to_simp": None})
        assert admin_client.get(f"/api/books/{book_id}").json()["trad_to_simp"] is None

    def test_update_invalid_status_rejected(self, admin_client):
        book_id = _create_book(admin_client, title="Status Book")
        resp = admin_client.put(f"/api/books/{book_id}", json={"status": "bogus"})
        assert resp.status_code == 400

    def test_missing_book_chapters_404(self, admin_client):
        resp = admin_client.get("/api/books/999999/chapters")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Book not found."


class TestExport:
    @pytest.fixture
    def book_with_chapter(self, admin_client, db):
        """Book created over HTTP; chapter saved through the db fixture
        (same tmp SQLite file as the app's DatabaseManager)."""
        book_id = _create_book(admin_client, title="Export Book")
        db.save_chapter(
            book_id=book_id,
            chapter_number=1,
            untranslated_content=["原文第一行"],
            translated_content=["Chapter 1", "The first exported line.",
                                "The second exported line."],
            title="The Beginning",
        )
        return book_id

    def test_export_text_returns_content(self, admin_client, book_with_chapter):
        resp = admin_client.get(f"/api/books/{book_with_chapter}/export",
                                params={"format": "text"})
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/plain")
        assert "attachment" in resp.headers["content-disposition"]
        assert "The first exported line." in resp.text
        assert "The second exported line." in resp.text

    def test_export_html_has_toc_anchor(self, admin_client, book_with_chapter):
        resp = admin_client.get(f"/api/books/{book_with_chapter}/export",
                                params={"format": "html"})
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"].startswith("text/html")
        html = resp.text
        # TOC link and matching chapter anchor
        assert '<a href="#chapter-1">' in html
        assert '<h2 id="chapter-1">' in html
        assert "The first exported line." in html

    def test_export_no_chapters_404(self, admin_client):
        book_id = _create_book(admin_client, title="Empty Export Book")
        resp = admin_client.get(f"/api/books/{book_id}/export",
                                params={"format": "text"})
        assert resp.status_code == 404


class TestWriteEditor:
    """Original-works flow: empty-chapter creation, optimistic lock,
    revision snapshots, restore."""

    @pytest.fixture
    def original_book(self, admin_client):
        return _create_book(admin_client, title="Original Work",
                            is_original=True, genre="chinese_xianxia")

    def test_create_book_original_flag(self, admin_client, original_book):
        book = admin_client.get(f"/api/books/{original_book}").json()
        assert book["is_original"] is True
        # Genre presets don't apply to original works
        assert book["source_language"] == "en"

    def test_create_empty_chapter_defaults_number(self, admin_client, original_book):
        resp = admin_client.post(f"/api/books/{original_book}/chapters", json={})
        assert resp.status_code == 200, resp.text
        assert resp.json()["chapter_number"] == 1

        resp = admin_client.post(f"/api/books/{original_book}/chapters",
                                 json={"title": "The Long Road"})
        assert resp.json()["chapter_number"] == 2

        ch = admin_client.get(f"/api/books/{original_book}/chapters/2").json()
        assert ch["title"] == "The Long Road"
        assert ch["content"] == []
        assert ch["untranslated"] == []

    def test_create_duplicate_chapter_409(self, admin_client, original_book):
        admin_client.post(f"/api/books/{original_book}/chapters",
                          json={"chapter_number": 5})
        resp = admin_client.post(f"/api/books/{original_book}/chapters",
                                 json={"chapter_number": 5})
        assert resp.status_code == 409

    def test_save_snapshot_and_autosave_coalescing(self, admin_client, original_book):
        admin_client.post(f"/api/books/{original_book}/chapters", json={})
        url = f"/api/books/{original_book}/chapters/1"

        # Plain save (ChapterEditor path): no revision recorded
        resp = admin_client.put(url, json={"content": ["Plain save."]})
        assert resp.status_code == 200, resp.text
        assert resp.json()["translation_date"]
        revs = admin_client.get(f"{url}/revisions").json()["revisions"]
        assert revs == []

        # Explicit save: manual revision
        admin_client.put(url, json={"content": ["Draft one."], "snapshot": True})
        # Autosave right after: coalesced away (a revision exists within 10 min)
        admin_client.put(url, json={"content": ["Draft two."], "autosave": True})
        revs = admin_client.get(f"{url}/revisions").json()["revisions"]
        assert [r["kind"] for r in revs] == ["manual"]

        # Another explicit save: always records
        admin_client.put(url, json={"content": ["Draft three."], "snapshot": True})
        revs = admin_client.get(f"{url}/revisions").json()["revisions"]
        assert [r["kind"] for r in revs] == ["manual", "manual"]

    def test_optimistic_lock_409(self, admin_client, original_book):
        admin_client.post(f"/api/books/{original_book}/chapters", json={})
        url = f"/api/books/{original_book}/chapters/1"
        loaded = admin_client.get(url).json()["translation_date"]

        # In-date save succeeds and returns the new date
        resp = admin_client.put(url, json={
            "content": ["Edit A."], "expected_translation_date": loaded})
        assert resp.status_code == 200, resp.text
        new_date = resp.json()["translation_date"]
        assert new_date != loaded

        # Stale save is rejected with the server's current date
        resp = admin_client.put(url, json={
            "content": ["Edit B."], "expected_translation_date": loaded})
        assert resp.status_code == 409
        assert resp.json()["detail"]["translation_date"] == new_date

    def test_revision_get_and_restore(self, admin_client, original_book):
        admin_client.post(f"/api/books/{original_book}/chapters", json={})
        url = f"/api/books/{original_book}/chapters/1"
        admin_client.put(url, json={"content": ["Version one."], "snapshot": True,
                                    "title": "V1"})
        admin_client.put(url, json={"content": ["Version two."], "snapshot": True,
                                    "title": "V2"})

        revs = admin_client.get(f"{url}/revisions").json()["revisions"]
        v1 = next(r for r in revs if r["title"] == "V1")

        full = admin_client.get(f"{url}/revisions/{v1['id']}").json()
        assert full["content"] == ["Version one."]

        resp = admin_client.post(f"{url}/revisions/{v1['id']}/restore")
        assert resp.status_code == 200, resp.text

        ch = admin_client.get(url).json()
        assert ch["content"] == ["Version one."]
        assert ch["title"] == "V1"
        # Restore snapshotted the pre-restore content as an auto revision
        revs = admin_client.get(f"{url}/revisions").json()["revisions"]
        auto = [r for r in revs if r["kind"] == "auto"]
        assert len(auto) == 1
        pre = admin_client.get(f"{url}/revisions/{auto[0]['id']}").json()
        assert pre["content"] == ["Version two."]

    def test_revision_wrong_chapter_404(self, admin_client, original_book):
        admin_client.post(f"/api/books/{original_book}/chapters", json={})
        url = f"/api/books/{original_book}/chapters/1"
        admin_client.put(url, json={"content": ["x"], "snapshot": True})
        rev_id = admin_client.get(f"{url}/revisions").json()["revisions"][0]["id"]
        resp = admin_client.get(
            f"/api/books/{original_book}/chapters/99/revisions/{rev_id}")
        assert resp.status_code == 404


class TestBookCatalog:
    def test_paging_projection_and_search(self, admin_client, db):
        url = "/api/books/catalog"
        original = _create_book(admin_client, "Apple", is_original=True)
        book = _create_book(admin_client, "Zebra", source_language="ko", source_title="별",
                            nu_title="Winter", source_url="https://example.org/1",
                            notes="private note", description="Long description")
        resp = admin_client.put(f"/api/books/{book}", json={
            "is_public": False, "tags": ["Straße", "100%"], "status": "hiatus",
            "comments_enabled": False, "total_source_chapters": 10,
        })
        assert resp.is_success
        db.save_chapter(book_id=book, chapter_number=1, untranslated_content=["원문"],
                        translated_content=["Hello"], title="One")

        def catalog(**params):
            response = admin_client.get(url, params=params)
            assert response.status_code == 200, response.text
            return response.json()

        first = catalog(limit=1)
        assert first["total"] == 2
        assert [b["id"] for b in first["books"]] == [original]
        assert first["counts"]["originals"] == 1
        assert first["languages"] == ["en", "ko"]
        last = catalog(limit=1, page=99)
        assert last["page"] == 2
        row, = last["books"]
        assert row["id"] == book and row["chapter_count"] == 1
        assert row["total_source_chapters"] == 10
        assert row["has_source"] and not row["is_public"] and not row["comments_enabled"]
        assert not {"notes", "description", "tags", "modules", "categories", "source_url",
                    "cover_image", "cover_url", "source_title", "nu_title"}.intersection(row)
        assert catalog(sort="chapters", limit=1)["books"] == [row]
        assert catalog(scope="private", status="hiatus", language="ko")["books"] == [row]
        assert catalog(scope="originals", language="ko")["total"] == 0
        for term in ("별", "winter", "STRASSE", "%", f"#{book}", str(book)):
            assert catalog(search=term)["books"] == [row]
        assert catalog(search="private note")["books"] == []
        assert admin_client.get(f"/api/books/{book}").json()["notes"] == "private note"

    def test_boundaries(self, api_client, admin_client):
        assert api_client.get("/api/books/catalog").status_code == 401
        for param in ("limit=101", "page=0", "sort=unknown", "scope=unknown"):
            assert admin_client.get("/api/books/catalog?" + param).status_code == 422
