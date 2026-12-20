"""Cross-layer regressions for queue, chapter, publishing and editor workflows."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from db.chapters_repo import ChapterConflict
from translation_engine import TranslationCancelled
from web.api.translation import _cancel_job
from web.services.job_manager import Job, JobHub
from web.services.web_interface import WebInterface


def run(db, b, num, source, trigger=None, force_model=1):
    job = Job(JobHub(), book_id=b)
    job.pending_text = [source]
    job.chapter_number = num
    job.status = "running"
    ents = (
        {"characters": {"张三": {"translation": "Zhang San"}}}
        if trigger == "entity_review_needed"
        else {}
    )

    def fake(*a, **kw):
        return dict(
            end_object=dict(
                entities=deepcopy(ents),
                chapter=force_model,
                title="incoming",
                content=["new"],
            ),
            current_chapter=force_model,
            total_char_count=10,
            new_entities=deepcopy(ents),
            totally_new_entities=deepcopy(ents),
            old_entities={},
            real_old_entities={},
        )

    eng = SimpleNamespace(
        config=db.config,
        translate_chapter=fake,
        reconcile_illustration_markers=lambda a, b: b,
    )
    ui = WebInterface(eng, db, db.logger, job)
    ui.no_clean = True
    db.add_to_queue(b, [source], chapter_number=num)
    ui._current_queue_item = db.claim_next_queue_item(b)

    def send(msg):
        if msg["type"] == trigger:
            _cancel_job(job)
        elif msg["type"] in ["chapter_conflict_needed", "entity_review_needed"]:
            raise AssertionError(msg)

    job.send_message_sync = send
    try:
        ui.run_translation()
    finally:
        item = ui._current_queue_item
        if item:
            db.release_queue_item(item["id"], item["claimed_at"])


def test_cancel_conflict(db):
    b = db.create_book("book")
    db.save_chapter(b, 1, "first", ["stored"], ["old"])
    with pytest.raises(TranslationCancelled):
        run(db, b, 1, "different", "chapter_conflict_needed")
    assert db.list_queue(b)
    assert db.get_chapter(book_id=b, chapter_number=1)["content"] == ["old"]


def test_cancel_review(db):
    b = db.create_book("book")
    with pytest.raises(TranslationCancelled):
        run(db, b, 1, "different", "entity_review_needed")
    assert not db.get_chapter(book_id=b, chapter_number=1)
    assert db.list_queue(b)


def test_unnumbered(db):
    b = db.create_book("book")
    db.save_chapter(b, 1, "first", ["stored"], ["old"])
    with pytest.raises(ValueError, match="already exists"):
        run(db, b, None, "different")
    assert db.get_chapter(book_id=b, chapter_number=1)["content"] == ["old"]
    assert db.list_queue(b)


def test_failed_save(db, monkeypatch):
    b = db.create_book("book")
    monkeypatch.setattr(db, "save_chapter", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="save failed"):
        run(db, b, 1, "different")
    assert db.list_queue(b)


def test_lost_claim_rolls_back_save(db):
    b = db.create_book("book")
    db.add_to_queue(b, ["content"])
    stale = db.claim_next_queue_item(b)
    assert db.release_queue_item(stale["id"], stale["claimed_at"])
    newer = db.claim_next_queue_item(b)
    assert not db.release_queue_item(stale["id"], stale["claimed_at"])
    db.strict_writes = True
    with pytest.raises(RuntimeError):
        db.save_chapter(
            b,
            1,
            "title",
            ["content"],
            ["text"],
            before_commit=lambda cursor: db.complete_claim(cursor, stale),
        )
    assert not db.get_chapter(book_id=b, chapter_number=1)
    assert db.release_queue_item(newer["id"], newer["claimed_at"])


def test_released_but_unclaimed_claim_still_completes(db):
    # A claim handed back to the queue while its worker was still translating
    # (and not claimed again since) used to fail the save with "no longer
    # owned by this worker" and stop the run. The worker completes it instead.
    b = db.create_book("book")
    db.add_to_queue(b, ["content"])
    item = db.claim_next_queue_item(b)
    assert db.release_queue_item(item["id"])
    db.strict_writes = True
    db.save_chapter(b, 1, "title", ["content"], ["text"],
                    before_commit=lambda cursor: db.complete_claim(cursor, item))
    assert db.get_chapter(book_id=b, chapter_number=1)
    assert db.get_queue_count(b) == 0
    assert not db.list_queue(b, include_processing=True)


def test_replace(db, admin_client):
    b = db.create_book("book")
    db.save_chapter(b, 1, "first", ["stored"], ["old"])
    orig = db.get_chapter(book_id=b, chapter_number=1)["translation_date"]
    assert db.replace_in_chapters(b, "old", "new")["affected_chapters"] == 1
    r = admin_client.put(
        f"/api/books/{b}/chapters/1",
        json=dict(content=["old with edits"], expected_translation_date=orig),
    )
    assert r.status_code == 409, r.text
    db.save_chapter(b, 1, "first", ["stored"], ["later edit"])
    with pytest.raises(ChapterConflict):
        db.undo_replace(b)
    assert db.get_chapter(book_id=b, chapter_number=1)["content"] == ["later edit"]


def test_replace_preview_and_undo(db, admin_client):
    b = db.create_book("book")
    db.save_chapter(b, 1, "Title", ["source"], ["İ 🦊 Fox"] * 301)
    db.save_chapter(b, 2, "Fox", ["source"], ["unrelated"])
    url = f"/api/books/{b}/replace"
    args = dict(query="Fox", replacement="Cat")
    plan = admin_client.post(url + "/preview", json=args).json()
    assert plan["total_replacements"] == 301
    assert plan["title_replacements"] == 1
    assert plan["affected_chapters"] == 2
    db.save_chapter(b, 2, "Fox 2", ["source"], ["changed"])
    assert (
        admin_client.post(url, json=dict(args, plan_id=plan["plan_id"])).status_code
        == 409
    )
    assert db.get_chapter(book_id=b, chapter_number=1)["content"] == ["İ 🦊 Fox"] * 301
    res = admin_client.post(url, json=args).json()
    assert db.get_chapter(book_id=b, chapter_number=1)["content"] == ["İ 🦊 Cat"] * 301
    undo = f"/api/books/{b}/undo-replace"
    assert admin_client.post(undo).status_code == 422
    assert (
        admin_client.post(undo, params=dict(operation_id="unrelated")).status_code
        == 409
    )
    assert (
        admin_client.post(undo, params=dict(operation_id=res["operation_id"])).json()[
            "restored_chapters"
        ]
        == 2
    )
    assert db.get_chapter(book_id=b, chapter_number=2)["title"] == "Fox 2"
    assert (
        admin_client.post(url, json=dict(args, query="[", is_regex=True)).status_code
        == 400
    )


def test_reuse(db):
    b = db.create_book("book")
    db.save_chapter(b, 1, "first", ["stored"], ["old"])
    db.add_chapter_revision(b, 1, "first", ["old"])
    assert db.delete_chapter(book_id=b, chapter_number=1)
    db.save_chapter(b, 1, "other", ["different"], ["new"])
    assert not db.list_chapter_revisions(b, 1)


def test_claim(db):
    b = db.create_book("book")
    db.add_to_queue(b, ["test"], chapter_number=1)
    item = db.claim_next_queue_item(b)
    with db._conn() as c:
        c.execute("UPDATE queue SET claimed_at='2000-01-01T00:00:00'")
    assert db.release_dead_worker_claims() == 0
    db.release_stale_queue_claims()
    assert not db.claim_next_queue_item(b)
    assert db.list_queue(b, include_processing=True)[0]["id"] == item["id"]


def test_scrape(db, monkeypatch):
    from scrape_sync import ScrapeEngine, EnqueueFailed

    b = db.create_book("book")
    url = "https://source.example/1"
    db.update_book_scrape(
        b, linked=1, last_toc={"chapters": [{"url": url, "title": "第1章 hello"}]}
    )
    calls = []
    monkeypatch.setattr(db, "add_to_queue", lambda **kwargs: calls.append(kwargs))
    with pytest.raises(EnqueueFailed):
        ScrapeEngine(db).ingest(
            {"book_id": b, "reason": "catchup", "from_url": url},
            {"chapters": [dict(title="第1章 hello", text="test", sourceUrls=[url])]},
        )
    assert len(calls) == 1
    assert db.get_book_scrape(b)["cursor_url"] != url


def test_nu(db, monkeypatch):
    import nu_sync

    b = db.create_book("book")
    db.update_book(b, is_public=True)
    db.save_chapter(b, 1, "first", ["source"], ["translation"])
    db.update_book_nu(b, state="active", nu_slug="series", mode="auto", start_chapter=1)
    monkeypatch.setattr(nu_sync, "site_base", lambda: "https://site.example")
    sent = []
    monkeypatch.setattr(
        nu_sync, "submit_nu", lambda sc, path, body: sent.append(body) or {"id": "fake"}
    )
    engine = nu_sync.NuEngine(db, client_factory=lambda: None)
    engine.plan()
    assert db.open_nu_task(b, "release")
    nu_sync.set_mode(db, b, "off", start_chapter=2)
    engine.step_lane()
    assert not sent


def test_empty(db, admin_client):
    b = db.create_book("book")
    r = admin_client.post("/api/queue/add", json=dict(text="", book_id=b))
    assert r.status_code == 422, r.text
    assert not db.list_queue(b, include_processing=True)


def test_public():
    from web.api.public import shape_public_chapter

    body = ["Chapter 3 was missing from the manuscript.", "Next line."]
    assert shape_public_chapter({"chapter": 4, "content": body})["content"] == body


def test_cli_interrupt_releases_claim(db):
    from translator import TranslationApp

    b = db.create_book("book")
    db.add_to_queue(b, ["test"], chapter_number=1)
    app = TranslationApp.__new__(TranslationApp)
    app.entity_manager = db

    def interrupt():
        raise KeyboardInterrupt

    app.ui = SimpleNamespace(
        run_translation=interrupt, _current_queue_item=db.claim_next_queue_item(b)
    )
    with pytest.raises(KeyboardInterrupt):
        app.run()
    assert db.list_queue(b)


def test_null_cancel(db, monkeypatch):
    import asyncio
    from web.api import translation as api
    from web.services.job_manager import JobRegistry
    from web.services.start_queue import StartQueue

    hub = JobHub()
    registry = JobRegistry(hub, max_concurrent=3)
    starts = StartQueue(registry, hub)
    starts.configure(db, {})
    monkeypatch.setattr(api, "_registry", registry)
    monkeypatch.setattr(api, "_start_queue", starts)
    b = db.create_book("book")
    a = registry.begin(None)
    other = registry.begin(b)
    db.add_translation_request("text", b, {"text": "pending source"})
    from web.api import queue_api

    monkeypatch.setattr(queue_api, "_registry", registry)
    monkeypatch.setattr(queue_api, "_start_queue", starts)
    other.auto_process = True
    queue_api.stop_auto_process(queue_api.StopAutoRequest(job_id=other.job_id))
    assert not other.auto_process and db.list_translation_requests()

    result = asyncio.run(api.cancel_translation(api.CancelRequest(book_id=None)))
    assert (
        a.is_cancelled() and not other.is_cancelled() and result["dropped_waiting"] == 0
    )
    assert db.list_translation_requests()
    asyncio.run(api.cancel_translation(api.CancelRequest(job_id=other.job_id)))
    assert other.is_cancelled() and db.list_translation_requests()


def test_empty_filter(db, admin_client):
    b = db.create_book("book")
    for n in (1, 2):
        db.save_chapter(b, n, "first", ["source"], ["old"])
    r = admin_client.post(
        f"/api/books/{b}/replace",
        json={"query": "old", "replacement": "new", "chapter_numbers": []},
    )
    assert r.json()["affected_chapters"] == 0


def test_provider():
    from providers.openai_provider import OpenAIProvider

    p = OpenAIProvider.__new__(OpenAIProvider)
    p.max_output_tokens = 8192
    sent = []

    def fake(**kw):
        sent.append(kw)
        if len(sent) > 4:
            raise RuntimeError("test stop")
        if "max_completion_tokens" in kw:
            raise TypeError("unexpected keyword max_completion_tokens")
        raise ValueError("use max_completion_tokens instead of max_tokens")

    p.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake))
    )
    with pytest.raises(RuntimeError, match="disagree"):
        p.chat_completion([], model="test", max_tokens=120)
    assert len(sent) == 2
    assert sent[0]["max_tokens"] == 120 and sent[1]["max_completion_tokens"] == 120


def test_two_workers(db):
    b = db.create_book("book")
    for n in (1, 2):
        db.add_to_queue(b, ["test"], chapter_number=n)
    assert db.claim_next_queue_item(b, worker_id="worker1")["chapter_number"] == 1
    assert not db.claim_next_queue_item(b, worker_id="worker2")
    other = db.create_book("other")
    db.add_to_queue(other, ["other"])
    assert db.claim_next_queue_item(worker_id="worker2")["book_id"] == other


def test_purge_gaps(db, monkeypatch):
    from web.cdn_cache import chapter_tag

    b = db.create_book("book")
    for n in (1, 5):
        db.save_chapter(b, n, "title", ["src"], ["content"])
    tags = []
    monkeypatch.setattr(db, "enqueue_cdn_purge", tags.extend)
    db.enqueue_chapter_purge(b, 3)
    assert all(chapter_tag(b, n) in tags for n in (1, 3, 5))


def test_success_acknowledges_queue(db):
    book = db.create_book("book")
    run(db, book, 7, "source")
    assert db.get_chapter(book_id=book, chapter_number=7)["content"] == ["new"]
    assert not db.list_queue(book, include_processing=True)


def test_shift_rolls_back_when_claim_is_lost(db):
    book = db.create_book("book")
    for n in (1, 2):
        db.add_to_queue(book, ["text"], chapter_number=n)
    stale = db.claim_next_queue_item(book)
    db.release_queue_item(stale["id"], stale["claimed_at"])
    with pytest.raises(RuntimeError):
        db.insert_queue_slot(book, 2, stale)
    assert [row["chapter_number"] for row in db.list_queue(book)] == [1, 2]


def test_scrape_partial_retry_same_url(db, monkeypatch):
    from scrape_sync import ScrapeEngine, EnqueueFailed

    book = db.create_book("book")
    url = "https://source.example/page"
    db.update_book_scrape(book, linked=1)
    task_id = db.create_scrape_task(book, "chapters", reason="catchup", from_url=url)
    batch = {
        "chapters": [
            dict(title=f"第{n}章 hello", text=str(n), sourceUrls=[url]) for n in (1, 2)
        ]
    }
    engine = ScrapeEngine(db)
    add = db.add_to_queue

    def fail_second(**kw):
        return add(**kw) if kw["chapter_number"] == 1 else None

    with monkeypatch.context() as patch:
        patch.setattr(db, "add_to_queue", fail_second)
        with pytest.raises(EnqueueFailed):
            engine.ingest(db.get_scrape_task(task_id), batch)
    assert not db.get_book_scrape(book)["cursor_url"]
    (first,) = db.list_queue(book)
    db.remove_from_queue(first["id"])
    report = engine.ingest(db.get_scrape_task(task_id), batch)
    assert report["added"] == [2]
    assert db.get_book_scrape(book)["cursor_url"] == url


def test_nu_batch_filters_changed_baseline(db, monkeypatch):
    import nu_sync

    b = db.create_book("book")
    db.update_book(b, is_public=True)
    for n in (1, 2):
        db.save_chapter(b, n, "title", ["source"], ["translation"])
    db.update_book_nu(b, state="active", nu_slug="series", mode="auto", start_chapter=2)
    task = db.create_nu_task(b, "release_batch", options={"chapters": [1, 2]})
    monkeypatch.setattr(nu_sync, "site_base", lambda: "https://site.example")
    engine = nu_sync.NuEngine(db, client_factory=lambda: None)
    body = engine._body(db.get_nu_task(task))
    assert [item["release"] for item in body["releases"]] == ["c2"]
    assert db.get_nu_task(task)["options"]["chapters"] == [2]
    assert not db.get_nu_release(b, 1)


@pytest.mark.parametrize("requested,expected", [(None, 500), (120, 120), (800, 500)])
def test_adapter_limits(monkeypatch, requested, expected):
    from providers.claude_provider import ClaudeProvider
    from providers import gemini_provider as gemini

    claude = ClaudeProvider.__new__(ClaudeProvider)
    claude.max_output_tokens = 500
    sent = []

    def stream(**kwargs):
        sent.append(kwargs)
        return iter(())

    claude.client = SimpleNamespace(messages=SimpleNamespace(create=stream))
    claude.chat_completion([], model="test", max_tokens=requested, stream=True)
    assert sent[-1]["max_tokens"] == expected

    client = gemini.GeminiProvider.__new__(gemini.GeminiProvider)
    client.max_output_tokens = 500
    client.client = SimpleNamespace(
        models=SimpleNamespace(generate_content_stream=stream)
    )
    monkeypatch.setattr(
        gemini,
        "genai_types",
        SimpleNamespace(GenerateContentConfig=dict),
        raising=False,
    )
    monkeypatch.setattr(client, "_build_safety_settings", lambda: [])
    monkeypatch.setattr(
        client, "_convert_messages_to_gemini_format", lambda messages: (None, [])
    )
    client.chat_completion([], model="test", max_tokens=requested, stream=True)
    assert sent[-1]["config"]["max_output_tokens"] == expected
