import json

import pytest

from tests.test_engine_stream_close import _JsonReplyProvider
from web.services.chapter_comparison import REVIEWERS


@pytest.mark.parametrize("queued", [True, False])
def test_blind_chapter_trial(web_app, admin_client, monkeypatch, queued):
    db = web_app.state._t9_ctx["entity_manager"]
    book = db.create_book("Trial")
    db.set_book_prompt_template(book, "Translate carefully.")
    db.save_chapter(book, 2, "Saved", ["王子遇见李。"], ["Original"])
    db.add_entity("characters", "王子", "Prince", book_id=book, origin_chapter=1,
                  note="Heir", note_chapter=1, gender="male")
    prince = db.get_entity_id(book, "王子")
    db.set_entity_gender(prince, "female", chapter_number=2)
    db.set_entity_note(prince, "Later reveal", chapter_number=3)
    db.add_entity("characters", "李", "Spoiler", book_id=book, origin_chapter=2)
    if queued:
        db.add_to_queue(book, ["王子遇见李。"], title="Queued", chapter_number=2)
        db.set_queue_item_instructions(db.list_queue(book)[0]["id"], "Use plain speech")
    before = db.get_entities_snapshot(book)
    url = f"/api/studio/{book}/trials"
    kind = "queue" if queued else "chapter"
    options = admin_client.get(url).json()
    assert options["reviewers"] == list(REVIEWERS)
    models = ["claudecode:sonnet", "codex:gpt-6.2-sol"]
    reviewers = list(REVIEWERS) if queued else [REVIEWERS[1]]
    body = dict(source_type=kind, source_id=options[kind][0]["id"], models=models,
                reviewers=reviewers, approve_charge=True)
    calls = []

    def client(spec):
        if spec in reviewers:
            reply = dict(translation=85, entities=92, translation_feedback="Clear prose",
                         entity_feedback="Valid addition")
            if spec == REVIEWERS[0]:
                reply["entities"] = 101
        else:
            reply = dict(title="Test", chapter=2, content=["Prince met Li."], summary="ok",
                         entities={"characters": {"李": {"translation": "Li"}}},
                         note_updates={"王子": {"gender": "female", "reason": "Reveal"}})
        provider = _JsonReplyProvider(reply)
        send = provider.chat_completion

        def track(**kwargs):
            calls.append((spec, kwargs["messages"]))
            return send(**kwargs)

        provider.chat_completion = track
        return provider, spec.split(":")[1]

    monkeypatch.setattr(db.config, "get_client", client, raising=False)
    monkeypatch.setattr(db.config, "get_max_chars", lambda spec: 5000, raising=False)
    other = db.create_book("Other")
    assert admin_client.post(f"/api/studio/{other}/trials", json=body).status_code == 422
    for invalid in [dict(approve_charge=False), dict(reviewers=[]), dict(reviewers=models),
                    dict(models=models[:1]), dict(models=models[:1]*2)]:
        assert admin_client.post(url, json=body | invalid).status_code == 422
    assert not calls
    response = admin_client.post(url, json=body)
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    data = admin_client.get(f"{url}/{run_id}").json()
    assert data["status"] == ("partial" if queued else "complete"), data
    assert admin_client.get(f"/api/studio/{other}/trials/{run_id}").status_code == 404
    assert [m for m, _ in calls] == models + reviewers * 2
    for model in models:
        assert data["translations"][model]["previous"]["王子"]["gender"] == "male"
        assert data["reviews"][model][REVIEWERS[1]]["entities"] == 92
        if queued:
            assert "error" in data["reviews"][model][REVIEWERS[0]]
    for spec, messages in calls:
        assert "Spoiler" not in str(messages)
        if spec in reviewers:
            payload = json.loads(messages[1]["content"])
            assert all(m not in messages[1]["content"] for m in models)
            assert payload["candidate"]["note_updates"]["王子"]["gender"] == "female"
            assert payload["prior_glossary"]["characters"]["王子"]["note"] == "Heir"
            assert payload["prior_glossary"]["characters"]["王子"]["gender"] == "male"
        elif queued:
            assert "Use plain speech" in str(messages)
    assert db.get_entities_snapshot(book) == before
    assert db.get_chapter(book_id=book, chapter_number=2)["content"] == ["Original"]
    assert len(db.list_queue(book)) == int(queued)
    assert db.config.translation_model == "test:model"


def test_failed_translator_does_not_block_review(db, monkeypatch):
    from fastapi import BackgroundTasks
    from web.api.studio import ChapterTrial
    from web.services import chapter_comparison as trials

    book = db.create_book("Failure isolation")
    db.save_chapter(book, 1, "Chapter", ["文"], ["Saved"])
    req = ChapterTrial(source_type="chapter", source_id=db.list_chapters(book)[0]["id"],
                       models=["bad", "good"], reviewers=[REVIEWERS[0]], approve_charge=True)
    tasks = BackgroundTasks()
    run_id = trials.start(db, book, req, tasks)["id"]
    with pytest.raises(RuntimeError):
        trials.start(db, book, req, tasks)

    def translate(ctx, src, spec):
        if spec == "bad":
            raise ValueError("private provider error")
        return {"content": ["Translated"]}

    monkeypatch.setattr(trials, "translate", translate)
    monkeypatch.setattr(trials, "grade", lambda *args: {"entities": 98, "translation": 96})
    task = tasks.tasks[0]
    task.func(*task.args, **task.kwargs)
    row = trials.read(db, book, run_id)[0]
    assert row["status"] == "partial"
    assert "private" not in row["translations"]["bad"]["error"]
    assert list(row["reviews"]) == ["good"]


def test_missing_cli_reports_installation_hint(db, monkeypatch, tmp_path):
    import asyncio
    from fastapi import BackgroundTasks
    from config import TranslationConfig
    from web.api.studio import ChapterTrial
    from web.services import chapter_comparison as trials

    book = db.create_book("Missing CLI")
    db.save_chapter(book, 1, "Chapter", ["文"], ["Saved"])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("AGY_BIN", raising=False)
    monkeypatch.setattr(type(db.config), "get_client", TranslationConfig.get_client, raising=False)
    monkeypatch.setattr(type(db.config), "parse_model_spec", TranslationConfig.parse_model_spec, raising=False)
    models = ["agy:gemini-4-neon-high", "agy:gemini-4-neon-low"]
    req = ChapterTrial(source_type="chapter", source_id=db.list_chapters(book)[0]["id"],
                       models=models, reviewers=[REVIEWERS[0]], approve_charge=True)
    tasks = BackgroundTasks()
    run_id = trials.start(db, book, req, tasks)["id"]
    asyncio.run(tasks())
    row = trials.read(db, book, run_id)[0]
    assert row["status"] == "failed"
    for model in models:
        assert row["translations"][model]["error"] == (
            "agy CLI not found. Install Antigravity CLI or set AGY_BIN."
        )
