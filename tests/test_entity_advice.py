"""Exercise advice through the admin API without invoking real models."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.test_engine_stream_close import _JsonReplyProvider
from web.api import entities
from web.services.job_manager import job_registry


ENTRY = dict(untranslated="耿格格", translation="Gege Geng", category="characters")


@pytest.fixture
def advice(web_app, monkeypatch):
    db = web_app.state._t9_ctx["entity_manager"]
    book = db.create_book("The Qing Court")
    db.save_chapter(book, 43, "The palace", ["耿格格来了。"], ["Gege Geng arrived."])
    db.add_entity("characters", "耿格格", "Gege Geng", book_id=book, origin_chapter=43)
    entity = db.get_entity_id(book, "耿格格")
    provider = _JsonReplyProvider({"message": "Rank", "options": ["A", "B", "C"]})
    provider.supports_mcp_tools = True
    provider.chat_completion = Mock(wraps=provider.chat_completion)
    cfg = entities._translator.config
    monkeypatch.setattr(cfg, "claude_code_mcp_tools", True, raising=False)
    monkeypatch.setattr(cfg, "advice_model", "default:model", raising=False)
    monkeypatch.setattr(cfg, "get_client", Mock(return_value=(provider, "model")), raising=False)
    return db, book, entity, provider


def test_instructions_and_research_use_saved_entity_scope(advice, admin_client):
    db, book, entity, provider = advice
    other = db.create_book("Other")
    for name, owner, chapter in [("耿一", book, 1), ("耿二", book, 44), ("耿三", other, 1)]:
        db.add_entity("places", name, name, book_id=owner, origin_chapter=chapter)
    options = ["Lady Geng", "Consort Geng", "Madam Geng", "Mistress Geng", "Concubine Geng"]
    provider._text = json.dumps({"message": "Ranks", "options": options})
    instructions = "Give me five options without transliterating the rank."
    res = admin_client.post("/api/entities/advice", json={
        **ENTRY, "entity_id": entity, "book_id": other, "instructions": instructions,
    })
    assert res.status_code == 200, res.text
    assert res.json()["options"] == options
    call = provider.chat_completion.call_args.kwargs
    assert call["mcp_tools"]["book_id"] == book
    assert call["mcp_tools"]["chapter_number"] == 43
    assert "glossary" in call["mcp_tools"]["task"]
    node = json.loads(call["messages"][1]["content"])
    assert node["instructions"] == instructions
    assert node["context"] == "耿格格来了。"
    assert [t["untranslated"] for t in node["existing_translations"]] == ["耿一"]
    assert db.get_entity_by_id(entity)["translation"] == "Gege Geng"


@pytest.mark.parametrize("supported,enabled,saved", [
    (False, True, True), (True, False, True), (True, True, False), (True, True, True),
])
def test_blank_advice_and_tool_gates(advice, admin_client, supported, enabled, saved):
    _, book, entity, provider = advice
    provider.supports_mcp_tools = supported
    entities._translator.config.claude_code_mcp_tools = enabled
    res = admin_client.post("/api/entities/advice", json={
        **ENTRY, "book_id": book, "entity_id": entity if saved else None, "instructions": "  ",
    })
    assert res.json()["options"] == ["A", "B", "C"]
    call = provider.chat_completion.call_args.kwargs
    assert ("mcp_tools" in call) == (supported and enabled and saved)
    assert "three distinct alternatives by default" in call["messages"][0]["content"]
    assert "instructions" not in json.loads(call["messages"][1]["content"])


def test_review_uses_job_model_and_chapter(advice, admin_client, monkeypatch):
    _, book, _, provider = advice
    job = SimpleNamespace(status="awaiting_review", chapter_number=43, pending_review={
        "entities": {"characters": {"耿格格": {}}}, "advice_model": "codex:test",
        "context": "耿格格来了。",
    })
    monkeypatch.setattr(job_registry, "get", lambda key: job if key == book else None)
    res = admin_client.post("/api/entities/advice", json={**ENTRY, "live_review": True, "book_id": book})
    assert res.status_code == 200, res.text
    entities._translator.config.get_client.assert_called_once_with("codex:test")
    assert provider.chat_completion.call_args.kwargs["mcp_tools"]["chapter_number"] == 43


@pytest.mark.parametrize("last, expected", [("50", 50), ("9", 43), ("", 43), ("unknown", 43)])
def test_research_through_latest_mention(advice, admin_client, last, expected):
    db, book, entity, provider = advice
    db.save_chapter(book, 50, "Later", ["耿格格走了。"], ["Gege Geng left."])
    db.update_entity_by_id(entity, last_chapter=last)
    res = admin_client.post("/api/entities/advice", json={**ENTRY, "entity_id": entity})
    assert res.status_code == 200, res.text
    assert provider.chat_completion.call_args.kwargs["mcp_tools"]["chapter_number"] == expected


@pytest.mark.parametrize("draft", [None, "Updated rank guidance", ""])
def test_proposed_notes_are_optional_and_not_written_by_advice(advice, admin_client, draft):
    db, _, entity, provider = advice
    db.set_entity_note(entity, "Royal household", author="human")
    provider._text = json.dumps({
        "message": "Context",
        "options": [
            {"translation": "Lady Geng", "note": "Use Lady for this rank."},
            {"translation": "Madam Geng", "note": None},
            "Mistress Geng",
        ],
        "note": "A household rank, not a personal name.",
    })
    payload = {**ENTRY, "entity_id": entity}
    if draft is not None:
        payload["note"] = draft
    result = admin_client.post("/api/entities/advice", json=payload).json()
    request = json.loads(provider.chat_completion.call_args.kwargs["messages"][1]["content"])
    assert request["note"] == ("Royal household" if draft is None else draft)
    assert result["options"] == ["Lady Geng", "Madam Geng", "Mistress Geng"]
    assert result["notes"] == {"Lady Geng": "Use Lady for this rank."}
    assert result["note"] == "A household rank, not a personal name."
    assert db.get_entity_by_id(entity)["note"] == "Royal household"
