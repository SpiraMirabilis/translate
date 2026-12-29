"""Cross-workflow regressions with disposable databases and recorded model output."""

import os
import subprocess
import sys

import pytest

from db import continuity, editorial, recovery, releases
from database import DatabaseManager
from tests.conftest import FakeConfig, FakeLogger


def test_restore_500_after_restart_preserves_later_edit(db, tmp_path):
    book = db.create_book("Chronicle")
    with db._conn() as conn:
        conn.executemany(
            """INSERT INTO chapters(book_id,chapter_number,title,translated_content,
            untranslated_content,translation_date) VALUES (?,?,'Old','["Old"]','["原"]','yesterday')""",
            [(book, n) for n in range(1, 501)],
        )
    plan = db.replace_in_chapters(book, "Old", "New", preview=True, max_samples=2)
    assert len(plan["chapters"]) == 500
    assert plan["chapters"][0]["title_change"] == ["Old", "New"]
    token = db.replace_in_chapters(book, "Old", "New", plan_id=plan["plan_id"])["operation_id"]
    db.save_chapter(book, 3, "New", ["原"], ["Edited today"])
    new = DatabaseManager(FakeConfig(tmp_path), FakeLogger())
    assert editorial.history(new, book)[1]["chapters"] == 500
    assert len(editorial.restore(new, book, token)["changes"]) == 499
    result = editorial.restore(new, book, token, apply=True)
    assert [c["chapter"] for c in result["conflicts"]] == [3]
    assert new.get_chapter(book_id=book, chapter_number=3)["content"] == ["Edited today"]
    assert new.get_chapter(book_id=book, chapter_number=500)["title"] == "Old"
    assert not editorial.restore(new, book, token)["changes"]


def test_alias_old_chapter_and_historic_notes(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    b = db.create_book("Aliases")
    db.save_chapter(b, 1, "First", ["小王"], ["Prince"])
    db.add_entity(
        "characters", "王子", "Prince", book_id=b, origin_chapter=1, note="Heir", note_chapter=1
    )
    eid = db.get_entity_id(b, "王子", "characters")
    db.set_entity_note(eid, "Later secret", author="model", chapter_number=5)
    token = editorial.history(db, b)[0]["token"]
    body = dict(source="王子", translation="Prince", alias="小王", entity_id=eid)
    base = f"/api/studio/{b}"
    assert admin_client.post(base + "/impact", json=body).status_code == 200
    assert admin_client.post(base + "/aliases/add", json=body).json()["indexed"] == 1
    assert db.get_chapter_terms(b, 1)[0]["note"] == "Heir"
    assert db.get_entities_snapshot(b)["characters"]["小王"]["translation"] == "Prince"
    assert admin_client.post(base + "/aliases/remove", json=body).json()["indexed"] == 0
    assert not db.get_chapter_terms(b, 1)
    editorial.restore(db, b, token, True)
    assert db.get_entities_snapshot(b)["characters"]["王子"]["note"] == "Heir"


@pytest.mark.parametrize(
    "notes",
    [
        ["[1]: 原文中的一句话", "[2]: 原文中的另一句话"],
        ["[12]: 原文中的一句话"],
        ["[1] 原文中的一句话"],
    ],
)
def test_untranslated_warning_skips_trailing_footnotes(notes):
    body = ["A reference[1]: 原文中的一句话", "Translated.", "", *notes, ""]
    warnings = list(continuity.findings(1, [], body))
    assert [(w["kind"], w["line"]) for w in warnings] == [("Untranslated", 1)]


def test_policy_and_signed_exceptions(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    b = db.create_book("Check")
    base = f"/api/studio/{b}"
    assert admin_client.post(base + "/policy", json={"hold": True}).status_code == 200

    def save(n, body):
        db.save_chapter(b, n, "Ch", ["原"] * 7, body, change_label="Translation")
        return db.get_chapter(book_id=b, chapter_number=n)["published_at"]

    assert save(1, ["Full"] * 7)
    assert not save(3, ["Short"])
    review = admin_client.get(base + "/review").json()
    assert review["saved"] == 2 and review["public"] == 1
    assert any(w["kind"] == "Order" for w in review["warnings"])
    warning = next(w for w in review["warnings"] if w["kind"] == "Length")
    assert (
        admin_client.post(
            base + "/exceptions", json=dict(fingerprint=warning["fingerprint"], reason="poem")
        ).status_code
        == 200
    )
    source = db.get_chapter(book_id=b, chapter_number=3)["untranslated"]
    assert not continuity.should_hold(db, b, 3, source, ["Short"])
    assert not save(1, ["Changed"])


def test_freeze_comparison(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    b = db.create_book("Examples")
    db.save_chapter(b, 2, "Sample", ["王子", "来到"], ["Prince", "arrived"])
    db.add_entity(
        "characters", "王子", "Prince", book_id=b, origin_chapter=1, note="Heir", note_chapter=1
    )
    db.add_entity("places", "来到", "Later", book_id=b, origin_chapter=5)
    url = f"/api/studio/{b}/cases"
    cid = admin_client.post(url, json={"chapter": 2}).json()
    case = admin_client.get(url).json()[0]
    assert case["glossary"] == [dict(source="王子", translation="Prince", note="Heir")]
    assert admin_client.post(f"{url}/{cid}", json=dict(variant="X", model="paid")).status_code == 422
    scores = admin_client.post(
        f"{url}/{cid}", json=dict(variant="baseline", output="Prince", cost=0.2)
    ).json()
    assert scores["cost"] == 0.2 and scores["missing"] == 1 and scores["consistent"] == 1
    assert scores["corrections"] == 500


def test_glossary_scope_paging_and_book_sort(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    ids = [db.create_book(title) for title in ("Zulu", "Alpha", "Empty")]
    for book in ids[:2]:
        db.add_entity("places", "山", "Hill", book_id=book, origin_chapter=4, note="valley")
    db.add_entity("places", "山", "Global hill")
    url = "/api/entities"
    data = admin_client.get(url + "/directory").json()
    assert data["global_count"] == 1 and sorted(b["entries"] for b in data["books"]) == [0, 1, 1]
    response = admin_client.get(
        url + "?sort=book&limit=1&offset=1&facets=true&origin_min=3&origin_max=5&search=valley"
    ).json()
    assert response["total"] == response["noted"] == 2
    assert response["entities"][0]["book_id"] == ids[0]
    db.add_entity("places", "水", "Water", book_id=ids[2])
    result = admin_client.get(url, params={
        "book_id": ids[:2], "limit": 1, "sort": "book", "facets": True,
    }).json()
    assert result["total"] == 2 and result["categories"] == {"places": 2}
    assert [e["book_id"] for e in result["entities"]] == [ids[1]]
    single = admin_client.get(url, params={"book_id": ids[0], "include_global": True}).json()
    assert {e["book_id"] for e in single["entities"]} == {ids[0], None}
    assert admin_client.get(url + "?global_only=true").json()["entities"][0]["book_id"] is None


def test_glossary_search_prioritizes_name_over_notes(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    book = db.create_book("Search Rank")
    # Alphabetically earlier category ("abilities") that only mentions "Lin" in its note
    # must still sort after name matches in later categories ("characters", "items", "places").
    db.add_entity("abilities", "九天剑", "Nine Heavens Sword", book_id=book, note="Lin's signature technique")
    db.add_entity("items", "老林剑", "Old Lin Blade", book_id=book, note="Belonged to Lin")
    db.add_entity("places", "林谷", "Lin Valley", book_id=book)
    db.add_entity("characters", "林", "Lin", book_id=book, note="Protagonist")
    db.add_entity("characters", "林风", "Lin Feng", book_id=book)
    db.add_entity("abilities", "林风诀", "Azure Art", book_id=book, note="Created by 林风")

    url = "/api/entities"
    # English search: exact -> prefix (sorted by category) -> substring -> note-only
    res = admin_client.get(
        url, params={"book_id": book, "search": "lin", "facets": True, "limit": 10, "offset": 0}
    ).json()
    assert res["total"] == 5
    assert [e["translation"] for e in res["entities"]] == [
        "Lin",                 # exact translation match
        "Lin Feng",            # prefix (characters)
        "Lin Valley",          # prefix (places)
        "Old Lin Blade",       # substring translation match
        "Nine Heavens Sword",  # note-only match
    ]

    # Paginated slice preserves the priority ordering
    page1 = admin_client.get(url, params={"book_id": book, "search": "lin", "limit": 2, "offset": 0}).json()
    page2 = admin_client.get(url, params={"book_id": book, "search": "lin", "limit": 2, "offset": 2}).json()
    assert [e["translation"] for e in page1["entities"]] == ["Lin", "Lin Feng"]
    assert [e["translation"] for e in page2["entities"]] == ["Lin Valley", "Old Lin Blade"]

    # Untranslated (Chinese) search: exact -> prefix -> substring -> note-only
    zh = admin_client.get(url, params={"book_id": book, "search": "林风"}).json()
    assert [e["untranslated"] for e in zh["entities"]] == [
        "林风",   # exact untranslated match
        "林风诀", # prefix untranslated match
    ]
    # Add a note-only Chinese mention in an earlier category to verify untranslated > note
    db.add_entity("abilities", "无名", "Nameless", book_id=book, note="Mentions 林风 only")
    zh2 = admin_client.get(url, params={"book_id": book, "search": "林风"}).json()
    assert [e["untranslated"] for e in zh2["entities"]] == ["林风", "林风诀", "无名"]

    # Explicit sort column still orders ties within each match tier
    desc = admin_client.get(
        url, params={"book_id": book, "search": "lin", "sort": "translation", "descending": True}
    ).json()
    assert [e["translation"] for e in desc["entities"]] == [
        "Lin",                 # exact
        "Lin Valley",          # prefix (desc)
        "Lin Feng",            # prefix (desc)
        "Old Lin Blade",       # substring
        "Nine Heavens Sword",  # note-only
    ]


def test_release_evidence(web_app, admin_client, monkeypatch):
    db = web_app.state._t9_ctx["entity_manager"]
    b = db.create_book("Book")
    db.update_book(b, is_public=1)
    for n in [1, 2, 4]:
        db.save_chapter(b, n, "Title", ["文"], ["Line"])
    with db._conn() as conn:
        conn.execute("UPDATE chapters SET published_at='2099-01-01T00:00:00' WHERE chapter_number=2")
    monkeypatch.setattr(releases.ebook_build, "served_version", lambda _: "v1")
    releases.record_epub(db, b, db.get_chapters_bulk(b), "v1")
    url = f"/api/studio/{b}/releases"
    rows = admin_client.get(url).json()["rows"]
    assert rows[0]["next"] == 4 and rows[1]["previous"] == 1 and rows[1]["reader"] == "scheduled"
    assert rows[0]["epub"] == "current"
    db.save_wp_state(b, 1, 42, "post", rows[0]["revision"])
    db.save_chapter(b, 1, "Changed", ["文"], ["Other"])
    detail = admin_client.get(url).json()
    assert {e["channel"] for e in detail["events"]} >= {"Reader", "WordPress", "epub"}
    row = detail["rows"][0]
    assert row["epub"] == row["wordpress"] == "stale"


def test_reader_counts_match_committed_events(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    logger = web_app.state._t9_ctx["view_logger"]
    a, b = db.create_book("A"), db.create_book("B")
    for view in [
        (a, 1, "ip"),
        (a, 1, "ip"),
        (a, 2, "ip"),
        (a, 0, "other"),
        (b, -1, "ip"),
        (b, 1, "another"),
    ]:
        logger.log_view(*view)
    logger.flush()
    url = "/api/reader-stats"
    data = admin_client.get(url + "/overview?duration=1h").json()
    assert data["addresses"] == 2 and data["latest"]
    assert sum(r["views"] for r in data["buckets"]) == 3
    assert sum(r["downloads"] for r in data["buckets"]) == 2
    assert data["books"][0]["epub"] == 1 and data["books"][1]["azw3"] == 1
    assert len(admin_client.get(url + f"/overview?book_id={a}").json()["top"]) == 2
    assert admin_client.get(url + f"?book_id={b}").json()["total_views"] == 2
    assert admin_client.get(url + "/overview?duration=0m").status_code == 400
    assert admin_client.get(url + "/overview?duration=99999999d").status_code == 400


def run_chunks(db, book, receipt, kill=False):
    from tests.test_engine_stream_close import _JsonReplyProvider, _engine, _wire_real_entity_helpers
    from unittest.mock import Mock

    provider = _JsonReplyProvider(
        dict(title="Test", chapter=1, content=["Text"], entities={}, summary="ok")
    )
    provider.chat_completion = Mock(wraps=provider.chat_completion)
    engine = _engine(provider)
    _wire_real_entity_helpers(engine, {})
    engine.receipt = receipt
    engine.split_by_n = lambda lines, n: [[s] for s in lines]
    if kill:
        orig = receipt.checkpoint

        def checkpoint(key, *args):
            orig(key, *args)
            if key == "chunk-3":
                os._exit(33)

        receipt.checkpoint = checkpoint
    result = engine.translate_chapter(["原"] * 4, book_id=book, chapter_number=1, stream=False)
    return provider.chat_completion.call_count, result["end_object"]["content"]


def test_process_death_after_chunk_and_commit(db, tmp_path):
    book = db.create_book("Receipts")
    script = """
from tests.test_studio import *
db=DatabaseManager(FakeConfig(sys.argv[1]),FakeLogger())
b=int(sys.argv[2])
if sys.argv[3]=='chunks':
    receipt=recovery.Receipt(db,b,1,['原']*4,{})
    run_chunks(db,b,receipt,True)
else:
    receipt=recovery.Receipt(db,b,1,['原']*4,{},resume=sys.argv[3])
    assert db.save_chapter(b,1,"Saved",["原"],["Text"],before_commit=receipt.finish)
    os._exit(34)
"""

    def worker(action):
        return subprocess.run(
            [sys.executable, "-c", script, str(tmp_path), str(book), action], timeout=45
        ).returncode

    assert worker("chunks") == 33
    (row,) = recovery.inbox(db)
    assert row["chunks"] == 3
    receipt = recovery.Receipt(db, book, 1, ["原"] * 4, {}, resume=row["id"])
    assert run_chunks(db, book, receipt) == (1, ["Text"] * 4)
    receipt.save(None, "stopped")
    assert worker(receipt.id) == 34
    assert not recovery.inbox(db) and len(db.list_chapters(book)) == 1
    with pytest.raises(ValueError):
        recovery.Receipt(db, book, 1, ["原"] * 4, {}, resume=row["id"])


def test_queue_recovery_refuses_steal_and_cli_retires_failed_attempt(db):
    b = db.create_book("Recovery")
    db.add_to_queue(b, ["原"], chapter_number=1)
    item = db.claim_next_queue_item(book_id=b)
    receipt = recovery.Receipt(db, b, 1, item["content"], {}, queue_id=item["id"])
    with pytest.raises(ValueError):
        recovery.Receipt(db, b, 1, item["content"], {}, queue_id=item["id"], resume=receipt.id)
    assert recovery.inbox(db) == []
    receipt.save("Review approved")
    recovery.interrupted(type("Interface", (), dict(receipt=receipt)), ValueError("failed"))
    assert recovery.inbox(db)[0]["stage"] == "Review approved"
    with db._conn() as conn:
        db.complete_claim(conn.cursor(), item)
    assert not recovery.inbox(db)


def test_studio_auth_and_public_isolation(api_client, public_web_app):
    from tests.api_client import SyncASGIClient

    assert api_client.get("/api/studio/inbox").status_code == 401
    public = SyncASGIClient(public_web_app)
    for path in ["/api/studio/inbox", "/api/reader-stats/overview", "/api/entities/directory"]:
        assert public.get(path).status_code == 404


def test_chapter_identity_follows_renumber(db):
    b = db.create_book("Stable")
    cid = db.save_chapter(b, 3, "Chapter", ["原"], ["Text"])
    db.renumber_chapter(b, 3, 8)
    assert db.list_chapter_titles(b, published_only=True, include_ids=True) == [
        dict(id=cid, chapter=8, title="Chapter")
    ]


def test_recent_continuity_pages_and_book_scoped_exceptions(web_app, admin_client):
    db = web_app.state._t9_ctx["entity_manager"]
    a, b = db.create_book("Alpha"), db.create_book("Beta")
    url = "/api/studio/review"
    assert admin_client.get(url).json()["chapters"] == []
    repeated = "A long sentence. " * 6
    db.save_chapter(a, 1, "First", ["原"], [repeated])
    for n in range(1, 11):
        db.save_chapter(b, n, f"Beta {n}", ["原"], [str(n)])
    for book in (a, b):
        db.save_chapter(book, 12, "Latest", ["原"] * 7, [repeated], publish=False)
    with db._conn() as conn:
        conn.execute("UPDATE chapters SET translation_date='2026-01-01'")
        conn.execute("UPDATE chapters SET translation_date='2026-01-03' WHERE book_id=? AND chapter_number=12", (a,))
    first = admin_client.get(url).json()
    assert len(first["chapters"]) == 10 and first["next"] == 10
    alpha, beta = first["chapters"][:2]
    assert [alpha["book_title"], beta["book_title"]] == ["Alpha", "Beta"]
    assert [alpha["chapter"], beta["chapter"]] == [12, 12]
    # Alpha's previous chapter is on the next page. Beta must not compare
    # against the adjacent (identical) translation from a different book.
    assert {w["kind"] for w in alpha["warnings"]} >= {"Length", "Repeated", "Order"}
    assert not any(w["kind"] == "Repeated" for w in beta["warnings"])
    assert first["chapters"][2]["warnings"] == []
    last = admin_client.get(url + "?offset=10").json()
    assert len(last["chapters"]) == 3 and last["next"] is None
    assert len({(ch["book_id"], ch["chapter"]) for ch in first["chapters"] + last["chapters"]}) == 13

    def length(ch):
        return next(w for w in ch["warnings"] if w["kind"] == "Length")

    fingerprint = length(alpha)["fingerprint"]
    assert fingerprint == length(beta)["fingerprint"]
    assert admin_client.post(f"/api/studio/{a}/exceptions", json={
        "fingerprint": fingerprint, "reason": "Intentional",
    }).status_code == 200
    alpha, beta = admin_client.get(url).json()["chapters"][:2]
    assert length(alpha)["reason"] == "Intentional" and length(beta)["reason"] is None
    assert length(admin_client.get(f"/api/studio/{a}/review").json()) == length(alpha)
