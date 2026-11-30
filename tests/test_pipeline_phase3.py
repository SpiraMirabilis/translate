"""Regression tests for Phase 3 (pipeline, providers, sync, footnotes, MCP)."""
import asyncio
import json
from types import SimpleNamespace
import pytest

from mcp.server.lowlevel.server import request_ctx
from starlette.requests import Request


def test_looks_session_limited_strict_ignores_prose_and_json():
    from providers.base import looks_session_limited

    long_prose = "He muttered: " + ("word " * 80) + "You've hit your session limit for today."
    assert looks_session_limited(long_prose) is False
    assert looks_session_limited('{"title": "You\'ve hit your session limit"}') is False
    assert looks_session_limited("You've hit your session limit · resets 2pm (UTC)") is True
    assert looks_session_limited(long_prose, strict=False) is True


def test_validate_json_response_handles_braces_in_strings():
    from providers.base import ModelProvider

    raw = 'prefix {"content": ["He said } loudly", "escaped \\"}\\" brace"]} trailing'
    stub = SimpleNamespace(_strip_markdown_fences=ModelProvider._strip_markdown_fences)
    parsed = ModelProvider.validate_json_response(stub, raw)
    assert parsed["content"] == ["He said } loudly", 'escaped "}" brace']


def test_json_recovery_separator_ignores_escaped_quotes_and_stray_quote():
    from json_recovery import classify, try_repair, COMPLETE, TRUNCATED

    # Escaped quote before comma shouldn't split array element
    payload = '{"title":"T","summary":"S","content":["a \\", b","c"]}'
    out, reason = try_repair(payload)
    assert out is not None, reason
    assert out["content"] == ['a ", b', "c"]

    # Odd stray quote after valid JSON closing brace should not crash/misclassify as truncated
    bad = '{"title":"T","summary":"S","content":["line 1"]}"'
    assert classify(bad) in (COMPLETE, TRUNCATED)


def test_output_formatter_escapes_html_outside_code_only_and_dedupes_fnref():
    import markdown
    from output_formatter import _md_convert, _linkify_footnotes

    # Raw HTML outside code is escaped; inside inline code and fenced blocks it is preserved
    md = "Outside <script>alert(1)</script> and `<tag>`\n\n```\n<block>\n```"
    html = _md_convert(md, markdown)
    assert "&lt;script&gt;" in html
    assert "<code>&lt;tag&gt;</code>" in html
    assert "&amp;lt;tag&amp;gt;" not in html

    # Duplicate footnote ref ids in same chapter get deduplicated
    html_with_fn = "<p>First ref⟦FN:1⟧ and second ref⟦FN:1⟧.</p>"
    linked = _linkify_footnotes(html_with_fn)
    assert linked.count('id="fnref1"') == 1
    assert linked.count('href="#fn1"') == 2


def test_strip_footnotes_preserves_code_and_markdown_links():
    from footnotes import strip_footnotes

    lines = [
        "Inline `arr[1]` and [1](https://example.com) and real note[1].",
        "```",
        "code[2] stays",
        "```",
        "Also second[2] goes.",
        "",
        "[1] Footnote one.",
        "[2] Footnote two.",
    ]
    cleaned = strip_footnotes(lines)
    joined = "\n".join(cleaned)
    assert "`arr[1]`" in joined
    assert "[1](https://example.com)" in joined
    assert "code[2] stays" in joined
    assert "real note." in joined
    assert "Also second goes." in joined
    assert "Footnote one." not in joined


def test_config_handles_empty_int_env_vars(monkeypatch):
    from config import TranslationConfig

    monkeypatch.setenv("MYSQL_PORT", "")
    monkeypatch.setenv("MAX_CHARS", "   ")
    cfg = TranslationConfig()
    assert cfg.mysql_port == 3306
    assert cfg._fallback_max_chars == 5000


def test_mcp_guard_blocks_pending_start_and_pause_drops_it(db):
    from mcp_server.deps import AppContext
    from mcp_server.guard import BookBusyError, ensure_book_idle, pause_book

    book_id = db.create_book(title="Pending Guard Book")
    stopped = []

    class _Admin:
        def status(self):
            return {"jobs": {}, "pending_book_ids": [book_id]}
        def stop_auto(self, bid):
            stopped.append(bid)
            return {"status": "not_running", "dropped_waiting": 1}

    app_ctx = AppContext(db=db, admin=_Admin())
    with pytest.raises(BookBusyError, match="queued translation start"):
        ensure_book_idle(app_ctx, book_id)

    res = pause_book(_Admin(), book_id, db=db)
    assert res["stopped"] is True
    assert res["dropped_pending"] is True
    assert stopped == [book_id]


def test_mcp_guard_pause_checks_awaiting_before_sleep_and_external_processing(db):
    from mcp_server.guard import pause_book

    book_id = db.create_book(title="Parked Book")
    slept = []

    class _ParkedAdmin:
        def status(self):
            return {"jobs": {str(book_id): {
                "status": "awaiting_review",
                "is_running": True,
                "chapter_number": 5,
                "auto_process": False,
            }}}
        def stop_auto(self, bid):
            return {}

    res = pause_book(_ParkedAdmin(), book_id, poll_seconds=10, sleep=slept.append, db=db)
    assert res["needs_human"] is True
    assert slept == []  # Did not sleep before noticing awaiting_review

    # External CLI processing row detection
    qid = db.add_to_queue(book_id, ["line"], title="Ch1", chapter_number=1)
    with db._conn() as conn:
        conn.cursor().execute("UPDATE queue SET status = 'processing' WHERE id = ?", (qid,))

    class _IdleAdmin:
        def status(self):
            return {"jobs": {}}

    res2 = pause_book(_IdleAdmin(), book_id, db=db)
    assert res2["stopped"] is False
    assert res2["external_processing"] is True


def test_mcp_research_scope_caps_book_progress_and_allows_chapter_zero_and_filters_notes(db, monkeypatch):
    from mcp_server.server import build_server

    monkeypatch.setenv("MCP_USAGE_LOG", "off")
    book_id = db.create_book(title="Scoped Book")
    for ch in (1, 2, 3):
        db.save_chapter(book_id=book_id, chapter_number=ch, title=f"Ch {ch}",
                        untranslated_content=[f"原文{ch}"], translated_content=[f"Text {ch}"])
    db.add_to_queue(book_id, ["q"], title="Ch 4", chapter_number=4)
    # Global row at ch1 + book-specific row at ch3 (future): scoped lookup at ch2
    # must filter origin_chapter <= 2 before prioritizing book rows.
    with db._conn() as conn:
        conn.cursor().execute(
            "INSERT INTO entities (category, untranslated, translation, book_id, origin_chapter, note, last_chapter) "
            "VALUES ('characters', '青龙', 'Azure Dragon', NULL, 1, 'Early note', '3')"
        )
    db.add_entity("skills", "青龙", "Azure Dragon Strike", book_id=book_id, origin_chapter=3, note="Future skill")

    server = build_server(db=db, read_only=True, stateless_http=True)

    def _call(name, **args):
        req = Request({"type": "http", "headers": [
            (b"x-t9-caller", b"translation"),
            (b"x-t9-book", str(book_id).encode()),
            (b"x-t9-chapter", b"2"),
        ]})
        async def _run():
            tok = request_ctx.set(SimpleNamespace(request=req))
            try:
                return (await server.call_tool(name, args))[0].text
            finally:
                request_ctx.reset(tok)
        return asyncio.run(_run())

    # t9_get_book caps progress at chapter 2
    book_data = json.loads(_call("t9_get_book", book_id=book_id))
    assert book_data["progress"]["translated"] == 2
    assert book_data["progress"]["highest_chapter"] == 2
    assert book_data["progress"]["queued"] == 0

    # t9_notes_as_of filters future category before ambiguity check
    note_data = json.loads(_call("t9_notes_as_of", book_id=book_id, chapter=2, entity="青龙"))
    assert note_data["category"] == "characters"
    assert note_data["note"] == "Early note"

    # chapter=0 is allowed on t9_notes_as_of
    zero_data = json.loads(_call("t9_notes_as_of", book_id=book_id, chapter=0))
    assert zero_data["chapter"] == 0

    # t9_list_entities JSON does not leak last_chapter > boundary
    ent_data = json.loads(_call("t9_list_entities", book_id=book_id, format="json"))
    chars = ent_data["entities"]["characters"]
    assert chars[0]["last_chapter"] is None


def test_combine_json_chunks_handles_none_summary_and_chunk2_gender_note():
    from translation_engine import TranslationEngine

    eng = object.__new__(TranslationEngine)
    eng.logger = SimpleNamespace(debug=lambda *a, **kw: None, info=lambda *a, **kw: None,
                                 warning=lambda *a, **kw: None, error=lambda *a, **kw: None)
    chunk1 = {
        "title": "Chapter 1",
        "summary": None,
        "content": ["Para 1"],
        "entities": {"characters": {"李明": {"translation": "Li Ming", "gender": "male"}}},
        "footnote_candidates": [],
    }
    chunk2 = {
        "title": "Chapter 1",
        "summary": "Part 2",
        "content": ["Para 2"],
        "entities": {"characters": {"王芳": {"translation": "Wang Fang", "gender": "female", "note": "Elder sister"}}},
        "footnote_candidates": [{"term": "qi"}],
    }
    combined = eng.combine_json_chunks(chunk1, chunk2, current_chapter=1)
    assert combined["summary"] == "Part 2"
    assert combined["entities"]["characters"]["王芳"]["gender"] == "female"
    assert combined["entities"]["characters"]["王芳"]["note"] == "Elder sister"
    assert combined["footnote_candidates"] == [{"term": "qi"}]


def test_ui_decase_preserves_paragraph_start_cap():
    from ui import UserInterface

    u = SimpleNamespace(
        _cleaned_translations={"铁剑": "Iron Sword"},
        logger=SimpleNamespace(info=lambda *a, **kw: None, debug=lambda *a, **kw: None),
    )
    lines = ["Iron Sword is strong. He held an Iron Sword."]
    out = UserInterface._decase_cleaned_entities(u, lines)
    assert out == ["Iron Sword is strong. He held an iron sword."]
