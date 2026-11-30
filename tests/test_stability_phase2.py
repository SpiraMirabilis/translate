"""Regression tests for Phase 2 backend concurrency, DB and admin stability fixes."""
import pytest

from web.services.job_manager import JobHub, JobRegistry, JobCapacityError


class TestJobManagerFixes:
    def test_max_concurrent_enforced_for_previously_run_book(self):
        hub = JobHub()
        reg = JobRegistry(hub, max_concurrent=1)

        reg.begin(1)
        reg.end(1)  # Book 1 stays in reg._jobs with is_running=False

        reg.begin(2)  # Takes the only slot
        with pytest.raises(JobCapacityError):
            reg.begin(1)  # Previously bypassed capacity check!

    def test_prompt_answer_before_wait_does_not_deadlock(self):
        hub = JobHub()
        reg = JobRegistry(hub, max_concurrent=2)
        job = reg.begin(1)

        # Worker publishes prompt via await_prompt, user answers BEFORE worker calls wait_for_*
        job.await_prompt("review", {"entities": {}})
        job.submit_review({"approved": True})
        assert job.wait_for_review() == {"approved": True}

        job.await_prompt("json_fix", {"raw": "bad"})
        job.submit_json_fix({"action": "retry"})
        assert job.wait_for_json_fix(timeout=1.0) == {"action": "retry"}

        job.await_prompt("chapter_conflict", {"chapter": 5})
        job.submit_chapter_conflict("proceed")
        assert job.wait_for_chapter_conflict() == {"decision": "proceed", "new_chapter_number": None}


class TestDatabaseAndMigrationFixes:
    def test_migration5_uses_varchar_default_on_mysql(self):
        import inspect
        from db import migrations
        src = inspect.getsource(migrations._m005_books_columns)
        assert "VARCHAR(32) DEFAULT 'ongoing'" in src

    def test_sqlite_enables_foreign_keys_on_every_connection(self, db):
        with db._conn() as conn:
            val = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert val == 1

    def test_create_book_collision_returns_409_on_api(self, admin_client):
        r1 = admin_client.post("/api/books", json={"title": "Unique Novel"})
        assert r1.status_code == 200
        r2 = admin_client.post("/api/books", json={"title": "Unique Novel"})
        assert r2.status_code == 409

    def test_entities_inside_text_includes_gender(self, db):
        bid = db.create_book("GenderBook")
        db.add_entity("characters", "林风", "Lin Feng", book_id=bid, gender="male", note="Hero")
        snap = db.get_entities_snapshot(bid)
        matched = db.entities_inside_text(["林风走进大殿。"], snap["characters"], 1, do_count=False)
        assert matched["exact"]["林风"]["gender"] == "male"
        assert matched["exact"]["林风"]["note"] == "Hero"

    def test_invalid_entity_gender_returns_400(self, admin_client, db):
        bid = db.create_book("GBook2")
        db.add_entity("characters", "张三", "Zhang San", book_id=bid)
        eid = db.get_entity_id(bid, "张三", "characters")
        resp = admin_client.put(f"/api/entities/{eid}", json={"gender": "not-a-gender"})
        assert resp.status_code == 400

    def test_claim_error_report_autofix_is_atomic(self, db):
        bid = db.create_book("RBook")
        rid = db.create_error_report({
            "book_id": bid, "chapter_number": 1, "report_type": "typo", "problem": "oops"
        })
        assert db.claim_error_report_autofix(rid) is True
        assert db.claim_error_report_autofix(rid) is False
