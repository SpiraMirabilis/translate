"""Regression tests for Phase 1 security and public-web isolation fixes."""
import os
import uuid as uuid_mod
from types import SimpleNamespace

import pytest

from web import seo_html
from web.services import ip as ip_service
from web.services import media_urls


class TestSpaPathTraversal:
    def test_public_spa_blocks_absolute_and_dotdot_reads(self, public_web_app):
        from tests.api_client import SyncASGIClient

        client = SyncASGIClient(public_web_app)
        for path in (
            "//etc/passwd",
            "/../.env",
            "/../../.env",
            "/../../../etc/passwd",
            "/api/health/../../../../etc/passwd",
        ):
            resp = client.get(path)
            assert resp.status_code == 404, f"{path} returned {resp.status_code}"
            assert "root:" not in resp.text

    def test_admin_spa_blocks_absolute_and_dotdot_reads(self, api_client):
        for path in ("//etc/passwd", "/../../CLAUDE.md", "/../../../etc/passwd"):
            resp = api_client.get(path)
            # Admin catch-all falls back to index.html or 404, never leaks the target file.
            assert "root:" not in resp.text
            assert "Project Overview" not in resp.text


class TestPublicLibraryGate:
    def test_ssr_book_and_chapter_404_when_public_library_off(self, public_web_app, db, tmp_path):
        import settings_store
        from tests.api_client import SyncASGIClient

        bid = db.create_book("Gated Novel", author="Author")
        db.save_chapter(book_id=bid, chapter_number=1,
                        untranslated_content=["第1章"],
                        translated_content=["Chapter 1", "Secret SSR prose."],
                        title="One")

        settings_store.update({"public_library": False})
        client = SyncASGIClient(public_web_app)
        for path in (f"/library/book/{bid}", f"/library/read/{bid}/1", f"/read/{bid}/1"):
            resp = client.get(path)
            assert resp.status_code == 404, path
            assert "Secret SSR prose." not in resp.text
            assert resp.headers.get("cache-control") == "no-store"


class TestSeoHtmlSecurity:
    def test_json_ld_escapes_script_and_comment_openers(self):
        book = {"id": 1, "title": "A <!-- <script>alert(1)</script> & B"}
        page = seo_html.book_page(book, [], "Site")
        assert "<!--" not in page["head"]
        assert "<script>alert" not in page["head"]
        assert "\\u003c" in page["head"] and "\\u003e" in page["head"] and "\\u0026" in page["head"]

    def test_splice_handles_backslashes_in_title(self):
        shell = "<html><head><title>Old</title></head><body><div id=\"root\"></div></body></html>"
        out = seo_html.splice(shell, {
            "title": r"Path \z \1 \u1234",
            "description": "desc",
            "html": '<div id="ssr">ok</div>',
        })
        assert r"<title>Path \z \1 \u1234</title>" in out


class TestClientIpResolution:
    def _req(self, peer, headers):
        return SimpleNamespace(
            client=SimpleNamespace(host=peer),
            headers={k.lower(): v for k, v in headers.items()},
        )

    def test_ignores_cf_connecting_ip_by_default(self, monkeypatch):
        monkeypatch.delenv("TRUST_CF_HEADERS", raising=False)
        req = self._req("127.0.0.1", {
            "cf-connecting-ip": "9.9.9.9",
            "x-forwarded-for": "1.1.1.1, 2.2.2.2",
        })
        # Rightmost non-trusted IP in XFF wins; forged CF header and leftmost XFF ignored.
        assert ip_service.client_ip(req) == "2.2.2.2"

    def test_honours_cf_connecting_ip_when_opted_in(self, monkeypatch):
        monkeypatch.setenv("TRUST_CF_HEADERS", "1")
        req = self._req("127.0.0.1", {
            "cf-connecting-ip": "9.9.9.9",
            "x-forwarded-for": "2.2.2.2",
        })
        assert ip_service.client_ip(req) == "9.9.9.9"


class TestMediaContainment:
    def test_safe_media_path_blocks_project_root_files(self, tmp_path):
        from fastapi import HTTPException

        (tmp_path / ".env").write_text("SECRET=1")
        (tmp_path / "covers").mkdir()
        (tmp_path / "covers" / "1.jpg").write_bytes(b"jpg")

        assert media_urls.safe_media_path(str(tmp_path), "covers/1.jpg").endswith("covers/1.jpg")
        with pytest.raises(HTTPException) as exc:
            media_urls.safe_media_path(str(tmp_path), ".env")
        assert exc.value.status_code == 404


class TestPublicCommentsAndEndpointsHardening:
    def test_negative_chapter_comments_rejected(self, public_web_app, db):
        from tests.api_client import SyncASGIClient

        bid = db.create_book("CBook")
        client = SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})
        r = client.get(f"/api/public/comments/chapter/{bid}/-5")
        assert r.status_code == 200
        assert r.json()["enabled"] is False

    def test_banned_user_edit_cannot_re_escalate_trust(self, public_web_app, db):
        from tests.api_client import SyncASGIClient

        bid = db.create_book("BanBook")
        db.save_chapter(book_id=bid, chapter_number=1,
                        untranslated_content=["第1章"], translated_content=["Ch1"],
                        title="One")
        u = str(uuid_mod.uuid4())
        cid = db.create_comment({
            "book_id": bid, "chapter_number": 1, "commenter_uuid": u,
            "display_name": "Reader", "email": "r@example.com",
            "body": "hello", "ip": "1.2.3.4",
        })
        db.update_comment(cid, status="approved")
        assert db.is_commenter_trusted(u) is True

        db.add_ban("uuid", u, reason="spam")
        assert db.is_commenter_trusted(u) is False

        client = SyncASGIClient(public_web_app, headers={
            "Origin": "http://testserver",
            "X-Commenter-UUID": u,
        })
        resp = client.put(f"/api/public/comments/{cid}", json={"body": "edited"})
        assert resp.status_code == 200
        assert db.get_comment(cid)["status"] == "blocked"
        assert db.is_commenter_trusted(u) is False

    def test_view_beacon_rejects_nonpositive_and_missing_chapters(self, public_web_app, db):
        from tests.api_client import SyncASGIClient

        bid = db.create_book("VBook")
        db.save_chapter(book_id=bid, chapter_number=1,
                        untranslated_content=["第1章"], translated_content=["Ch1"],
                        title="One")
        client = SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})
        assert client.post(f"/api/public/books/{bid}/chapters/0/view").status_code == 400
        assert client.post(f"/api/public/books/{bid}/chapters/-1/view").status_code == 400
        assert client.post(f"/api/public/books/{bid}/chapters/999/view").status_code == 404
        assert client.post(f"/api/public/books/{bid}/chapters/1/view").status_code == 204

    def test_unpublished_illustration_is_404(self, public_web_app, db, tmp_path):
        from tests.api_client import SyncASGIClient

        bid = db.create_book("IBook")
        ch_id = db.save_chapter(book_id=bid, chapter_number=1,
                                untranslated_content=["第1章", "⟦IMG:a1b2c3⟧"],
                                translated_content=["Ch1", "⟦IMG:a1b2c3⟧"],
                                title="Draft",
                                publish=False)
        ill_dir = tmp_path / "illustrations" / str(bid)
        ill_dir.mkdir(parents=True, exist_ok=True)
        (ill_dir / "a1b2c3.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        db.add_illustration(bid, "a1b2c3", f"illustrations/{bid}/a1b2c3.png", chapter_id=ch_id)

        client = SyncASGIClient(public_web_app, headers={"Origin": "http://testserver"})
        assert client.get(f"/api/public/books/{bid}/illustration/a1b2c3").status_code == 404

    def test_mail_ingest_non_ascii_token_returns_401_not_500(self, monkeypatch):
        from fastapi import HTTPException
        from web.api import mail_ingest

        monkeypatch.setenv("MAIL_INGEST_TOKEN", "secret-token")
        req = SimpleNamespace(headers={"X-Ingest-Token": "caf\xe9"})
        with pytest.raises(HTTPException) as exc:
            mail_ingest._check_token(req)
        assert exc.value.status_code == 401
