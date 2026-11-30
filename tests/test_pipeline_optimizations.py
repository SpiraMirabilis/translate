"""Tests for translation pipeline optimizations:
- Bounded, note-free `similar` entity matching and compact glossary serialization
- Cache-friendly system prompt ordering (static prefix before per-chapter suffix)
- Claude 2-block system cache breakpoint + streaming usage capture
- Codex CLI streaming usage capture
- Lossless recovery of missing root `}` when note_updates/footnote_candidates were
  nested inside `entities`, while still rejecting genuine mid-stream truncations
- Top-level key ordering in the response template (note_updates / footnote_candidates
  before entities)
- Duplicate translation warning filtering for pre-existing glossary aliases
"""
import json
import os
import stat
import sys
import types
from unittest.mock import MagicMock

import pytest

import json_recovery as jr
from db.core import SIMILAR_MAX_PER_ANCHOR, SIMILAR_MAX_PER_CATEGORY
from db.entities_repo import EntitiesRepo
from providers.claude_provider import ClaudeProvider
from providers.codex_provider import CodexProvider
from tests.conftest import FakeLogger
from translation_engine import TranslationEngine


class _Config:
    translation_model = "codex:gpt-6.2-sol"
    json_auto_repair = True
    entity_note_updates = True
    footnote_inline_scan = True
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _MiniRepo(EntitiesRepo):
    def __init__(self, logger):
        self.logger = logger


def _engine(repo=None, logger=None):
    log = logger or FakeLogger()
    return TranslationEngine(_Config(), log, entity_manager=repo)


# ── entities_inside_text bounds & speed ──────────────────────────────────────

def test_similar_is_capped_per_anchor_and_omits_notes():
    repo = _MiniRepo(FakeLogger())
    entities = {
        f"人{i}前輩": {
            "translation": f"Senior {i}",
            "last_chapter": i,
            "note": f"Very long character biography for Senior {i}" * 5,
        }
        for i in range(1, 20)
    }
    res = repo.entities_inside_text(["他拜見了一位前輩。"], entities, 50, do_count=False)
    assert res["exact"] == {}
    assert len(res["similar"]) == SIMILAR_MAX_PER_ANCHOR
    # Most recently seen entities win, and notes are stripped on similar hints.
    assert set(res["similar"].keys()) == {"人19前輩", "人18前輩", "人17前輩"}
    for entry in res["similar"].values():
        assert "note" not in entry
        assert entry["match"] == "suffix"


def test_similar_is_capped_per_category():
    repo = _MiniRepo(FakeLogger())
    # 40 distinct anchors all present in chapter text
    anchors = [f"{chr(0x4e00 + i)}{chr(0x4e50 + i)}" for i in range(40)]
    chapter = " ".join(anchors)
    entities = {
        f"甲{a}": {"translation": f"Term {i}", "last_chapter": i}
        for i, a in enumerate(anchors)
    }
    res = repo.entities_inside_text([chapter], entities, 100, do_count=False)
    assert len(res["similar"]) == SIMILAR_MAX_PER_CATEGORY


def test_exact_entities_still_keep_notes_and_are_uncapped():
    repo = _MiniRepo(FakeLogger())
    entities = {
        "秦銘": {"translation": "Qin Ming", "last_chapter": 1, "note": "Male protagonist."},
    }
    res = repo.entities_inside_text(["秦銘走進大殿。"], entities, 5, do_count=False)
    assert res["exact"]["秦銘"] == {"translation": "Qin Ming", "note": "Male protagonist."}


def test_empty_category_does_not_log_error():
    logger = MagicMock()
    repo = _MiniRepo(logger)
    res = repo.entities_inside_text(["正文"], {}, 1, do_count=False)
    assert res == {"exact": {}, "similar": {}}
    logger.error.assert_not_called()


# ── cache-friendly prompt assembly ───────────────────────────────────────────

SAMPLE_TEMPLATE = """\
You are a Chinese-to-English literary translator.

You are translating chapter {{CHAPTER_NUMBER}}.

The source-language title of this chapter is "{{CHAPTER_TITLE}}". Translate it.

---

CRITICAL RULES:
- Translate everything.

---

ENTITY RULES:
Entity categories: {{ENTITY_CATEGORIES}}.

---

PRE-TRANSLATED ENTITIES:

{{ENTITIES_JSON}}

---

BOOK-SPECIFIC NOTES:
- Keep terms consistent across the whole novel.
"""


def test_consecutive_chapters_share_entire_static_prefix():
    repo = _MiniRepo(FakeLogger())
    eng = _engine(repo=repo)
    glossary = {
        "characters": {
            "秦銘": {"translation": "Qin Ming", "gender": "male"},
            "文睿": {"translation": "Wenrui", "gender": "male"},
        },
        "places": {},
    }
    fn_ch1 = (
        "FOOTNOTE CANDIDATES:\n\nRULES HERE\n\n"
        "ALREADY FOOTNOTED in this book — do NOT flag these again:\n鴻門宴 = Feast at Hongmen\n\n"
        "OUTPUT: inline rules"
    )
    fn_ch2 = (
        "FOOTNOTE CANDIDATES:\n\nRULES HERE\n\n"
        "ALREADY FOOTNOTED in this book — do NOT flag these again:\n隔牆有耳 = walls have ears\n\n"
        "OUTPUT: inline rules"
    )

    p1 = eng.generate_system_prompt(
        ["秦銘出發。"], glossary, do_count=False, book_prompt_template=SAMPLE_TEMPLATE,
        chapter_number=101, chapter_title="第101章 出發",
        gendered_categories=["characters"], footnote_section=fn_ch1,
    )
    p2 = eng.generate_system_prompt(
        ["文睿抵達。"], glossary, do_count=False, book_prompt_template=SAMPLE_TEMPLATE,
        chapter_number=102, chapter_title="第102章 抵達",
        gendered_categories=["characters"], footnote_section=fn_ch2,
    )

    boundary = "\n\n---\n\nPRE-TRANSLATED ENTITIES:"
    assert boundary in p1 and boundary in p2
    static1, dyn1 = p1.split(boundary, 1)
    static2, dyn2 = p2.split(boundary, 1)
    assert static1 == static2
    assert "BOOK-SPECIFIC NOTES:" in static1
    assert "ENTITY NOTES:" in static1
    assert "FOOTNOTE CANDIDATES:" in static1
    assert "RESPONSE FORMAT:" in static1
    assert "ALREADY FOOTNOTED" not in static1
    assert "ALREADY FOOTNOTED" in dyn1 and "鴻門宴" in dyn1
    assert "ALREADY FOOTNOTED" in dyn2 and "隔牆有耳" in dyn2
    assert "You are translating chapter 101." in dyn1
    assert "You are translating chapter 102." in dyn2
    assert "第102章 抵達" in dyn2
    # Empty category ("places") is omitted in compact PRE-TRANSLATED ENTITIES JSON
    assert '"places"' not in dyn1.split("\n\n---\n\n")[0]


def test_response_template_places_optional_channels_before_entities():
    eng = _engine()
    tmpl = json.loads(eng._build_response_template(
        ["characters", "places"],
        {"characters": {"秦銘": {"translation": "Qin Ming", "gender": "male"}}},
        chapter_number=3,
        gendered_categories=["characters"],
        note_updates_enabled=True,
        footnote_candidates_enabled=True,
    ))
    keys = list(tmpl.keys())
    assert keys.index("note_updates") < keys.index("entities")
    assert keys.index("footnote_candidates") < keys.index("entities")


# ── unclosed-root nested-sibling JSON recovery ───────────────────────────────

def test_recovers_missing_root_brace_when_siblings_nested_in_entities():
    raw = (
        '{\n'
        '  "title": "Chapter 10",\n'
        '  "chapter": 10,\n'
        '  "summary": "A battle.",\n'
        '  "content": ["He drew his blade.", "", "Silence fell."],\n'
        '  "entities": {\n'
        '    "characters": {"秦銘": {"translation": "Qin Ming", "gender": "male"}},\n'
        '    "footnote_candidates": [\n'
        '      {"term_zh": "隔牆有耳", "term_en": "walls have ears", "body": "Idiom.", "sentence": "隔牆有耳。"}\n'
        '    ]\n'
        '  }'
    )
    parsed, reason = jr.try_recover_unclosed_root(raw)
    assert reason == "unclosed_root_with_nested_siblings"
    assert parsed["content"] == ["He drew his blade.", "", "Silence fell."]

    eng = _engine()
    outcome, recovered = eng._recover_unparseable_chunk(raw, attempt=0, max_retries=2, chunk_index=1, total_chunks=1)
    assert outcome == "parsed"
    eng.normalize_reply_metadata(recovered)
    assert "footnote_candidates" in recovered
    assert "footnote_candidates" not in recovered["entities"]


def test_genuine_truncation_ending_in_brace_is_not_recovered():
    """Cut off right after a category object inside entities (no nested sibling):
    must STILL be treated as truncated and retried, never silently saved."""
    raw = (
        '{\n'
        '  "title": "Chapter 10",\n'
        '  "summary": "A battle.",\n'
        '  "content": ["Half a chapter."],\n'
        '  "entities": {\n'
        '    "characters": {"秦銘": {"translation": "Qin Ming"}}'
    )
    parsed, reason = jr.try_recover_unclosed_root(raw)
    assert parsed is None
    assert reason != "unclosed_root_with_nested_siblings"

    eng = _engine()
    outcome, rec = eng._recover_unparseable_chunk(raw, attempt=0, max_retries=2, chunk_index=1, total_chunks=1)
    assert (outcome, rec) == ("retry", None)


def test_unclosed_root_rejects_provider_length_truncation_and_missing_required_fields():
    raw_complete_shape = (
        '{\n'
        '  "title": "Chapter 10",\n'
        '  "summary": "A battle.",\n'
        '  "content": ["Line one."],\n'
        '  "entities": {\n'
        '    "characters": {"秦銘": {"translation": "Qin Ming"}},\n'
        '    "footnote_candidates": []\n'
        '  }'
    )
    # Provider reported hitting max_tokens/length -> never recover
    assert jr.try_recover_unclosed_root(raw_complete_shape, finish_reason="max_tokens")[0] is None
    assert jr.try_recover_unclosed_root(raw_complete_shape, finish_reason="length")[0] is None
    assert jr.try_recover_unclosed_root(raw_complete_shape, finish_reason="MAX_TOKENS")[0] is None

    # Missing title/summary -> never recover
    raw_no_title = (
        '{\n'
        '  "content": ["Line one."],\n'
        '  "entities": {"characters": {}, "footnote_candidates": []}'
    )
    parsed, reason = jr.try_recover_unclosed_root(raw_no_title)
    assert parsed is None and reason == "missing_required_fields"


def test_streamed_reasoning_tokens_do_not_skew_progress_ratio():
    """Provider-billed completion_tokens (which include reasoning/thinking) go
    to log_api_call, while update_token_ratio stays calibrated to visible text."""
    from providers.base import StreamingResponse

    payload = json.dumps({
        "title": "Chapter 1",
        "chapter": 1,
        "summary": "Short.",
        "content": ["Hello world."],
        "entities": {"characters": {}},
    })

    class _ThinkingProvider:
        provider_name = "Fake Thinking"
        supports_mcp_tools = False

        def chat_completion(self, **kwargs):
            st = StreamingResponse(iter([
                types.SimpleNamespace(text=payload, done=False),
                types.SimpleNamespace(text="", done=True),
            ]))
            st.usage = {
                "prompt_tokens": 2000,
                "completion_tokens": 4000,  # includes ~3970 thinking tokens
                "total_tokens": 6000,
                "cached_tokens": 1500,
            }
            return st

        def get_streaming_content(self, chunk):
            return chunk.text

        def is_stream_complete(self, chunk):
            return chunk.done

        def validate_json_response(self, text):
            return json.loads(text)

    cfg = MagicMock()
    cfg.translation_model = "fake:thinking"
    cfg.get_client.return_value = (_ThinkingProvider(), "thinking-1")
    cfg.get_max_chars.return_value = 100000
    cfg.repetition_guard = False
    cfg.entity_note_updates = False
    cfg.json_auto_repair = True

    db = MagicMock()
    db.get_book.return_value = {"id": 1, "source_language": "zh", "title": "T"}
    db.get_book_prompt_template.return_value = None
    db.get_entities_snapshot.return_value = {"characters": {}}
    db.get_book_categories.return_value = ["characters"]
    db.get_book_gendered_categories.return_value = ["characters"]
    db.get_token_ratio.return_value = 1.0
    db.find_new_entities.return_value = {}
    db.combine_json_entities.side_effect = lambda a, b: a

    eng = TranslationEngine(cfg, MagicMock(), db)
    eng.generate_system_prompt = lambda *a, **k: "SYSTEM"
    eng.apply_historic_notes = lambda *a, **k: False
    eng._inline_footnote_section = lambda *a, **k: ""
    eng._mcp_tools_kwargs = lambda *a, **k: {}

    eng.translate_chapter(["你好世界。"], book_id=1, chapter_number=1, stream=True)

    # API call accounting records billed tokens (4000)
    log_kw = db.log_api_call.call_args.kwargs
    assert log_kw["prompt_tokens"] == 2000
    assert log_kw["completion_tokens"] == 4000
    assert log_kw["total_tokens"] == 6000

    # Progress calibration records visible-text estimate (len(payload) // 4), not 4000
    ratio_args = db.update_token_ratio.call_args.args
    assert ratio_args[2] == len(payload) // 4
    assert ratio_args[2] < 200


# ── Claude 2-block cache split & stream usage ────────────────────────────────

def test_claude_splits_system_prompt_at_cache_boundary_and_tracks_stream_usage():
    p = ClaudeProvider.__new__(ClaudeProvider)
    p.max_output_tokens = 8192
    calls = []

    class _FakeMessages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return iter([
                types.SimpleNamespace(
                    type="message_start",
                    message=types.SimpleNamespace(
                        usage=types.SimpleNamespace(
                            input_tokens=400,
                            cache_read_input_tokens=6000,
                            cache_creation_input_tokens=0,
                            output_tokens=0,
                        )
                    ),
                ),
                types.SimpleNamespace(
                    type="content_block_delta",
                    delta=types.SimpleNamespace(text='{"ok": true}'),
                ),
                types.SimpleNamespace(
                    type="message_delta",
                    usage=types.SimpleNamespace(output_tokens=88),
                ),
                types.SimpleNamespace(type="message_stop"),
            ])

    p.client = types.SimpleNamespace(messages=_FakeMessages())
    sys_prompt = "STATIC RULES\n\n---\n\nPRE-TRANSLATED ENTITIES:\n\n{}"
    stream = p.chat_completion(
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": "translate"},
        ],
        model="claude-sonnet-4-6",
        stream=True,
    )
    assert len(list(stream)) == 4
    sent_sys = calls[0]["system"]
    assert isinstance(sent_sys, list) and len(sent_sys) == 2
    assert sent_sys[0] == {
        "type": "text",
        "text": "STATIC RULES",
        "cache_control": {"type": "ephemeral"},
    }
    assert sent_sys[1]["text"].startswith("---\n\nPRE-TRANSLATED ENTITIES:")
    assert stream.usage["prompt_tokens"] == 6400
    assert stream.usage["cached_tokens"] == 6000
    assert stream.usage["completion_tokens"] == 88
    assert stream.usage["total_tokens"] == 6488


# ── Codex CLI stream usage ───────────────────────────────────────────────────

def test_codex_stream_populates_usage_with_cached_tokens(tmp_path):
    fake_bin = tmp_path / "codex"
    fake_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "_ = sys.stdin.read()\n"
        'print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": \'{"content":["ok"]}\'}}), flush=True)\n'
        'print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 5000, "cached_input_tokens": 3500, "output_tokens": 200}}), flush=True)\n'
    )
    fake_bin.chmod(fake_bin.stat().st_mode | stat.S_IEXEC)
    provider = CodexProvider(bin_path=str(fake_bin))
    stream = provider.chat_completion(
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        model="gpt-6.2-sol",
        stream=True,
        response_format={"type": "json_object"},
    )
    chunks = list(stream)
    assert provider.is_stream_complete(chunks[-1])
    assert stream.usage == {
        "prompt_tokens": 5000,
        "completion_tokens": 200,
        "total_tokens": 5200,
        "cached_tokens": 3500,
    }


# ── Duplicate translation warning filtering ──────────────────────────────────

def test_duplicate_translation_only_warns_when_new_entity_participates():
    logger = MagicMock()
    eng = _engine(logger=logger)
    ents = {
        "characters": {
            "魏大人": {"translation": "Magistrate Wei"},
            "魏縣令": {"translation": "Magistrate Wei"},
        }
    }
    # Both already known -> debug only
    eng._check_for_translation_duplicates(ents, new_entities={})
    assert logger.warning.call_count == 0
    assert logger.debug.call_count == 3

    # One newly introduced -> warning fires
    eng._check_for_translation_duplicates(
        ents, new_entities={"characters": {"魏縣令": {"translation": "Magistrate Wei"}}}
    )
    assert logger.warning.call_count == 3


# ── Batch 1: new-only entities, recent summaries, tighter MCP guidance ──────

def test_response_contract_requests_only_new_entities():
    from prompt_contract import response_contract_section

    out = response_contract_section("full", ["characters"], '{"title": "x"}')
    assert "do NOT repeat them" in out
    assert "ONLY newly introduced entities" in out
    assert "illustrates the JSON shape only" in out
    assert "If a category has no new entities" in out
    # Still never leaks optional channel names into the base contract
    assert "footnote_candidates" not in out


def test_generate_system_prompt_matches_entities_in_chapter_title():
    repo = _MiniRepo(FakeLogger())
    eng = _engine(repo=repo)
    entities = {
        "places": {
            "云雾宗": {"translation": "Cloudmist Sect", "last_chapter": 10},
        }
    }
    prompt = eng.generate_system_prompt(
        ["他回到了宗门。"], entities, do_count=False,
        book_prompt_template=SAMPLE_TEMPLATE, chapter_number=20,
        chapter_title="重返云雾宗",
    )
    assert '"云雾宗":{"translation":"Cloudmist Sect"}' in prompt


def test_get_recent_chapter_summaries_strictly_before_and_ordered():
    import sqlite3
    from contextlib import contextmanager
    from db.chapters_repo import ChaptersRepo

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE chapters (book_id INT, chapter_number INT, title TEXT, summary TEXT)"
    )
    conn.executemany(
        "INSERT INTO chapters VALUES (?, ?, ?, ?)",
        [
            (1, 1, "Awakening", "Ch 1 summary."),
            (1, 2, "The Road", "   "),               # whitespace-only skipped
            (1, 3, "First Clash", "Ch 3 summary."),
            (1, 4, None, "Ch 4 summary."),
            (1, 5, "Breakthrough", "Ch 5 summary."),
            (1, 6, "Future", "Ch 6 summary (must not leak)."),
            (2, 5, "Other Book", "Other book summary."),
        ],
    )
    conn.commit()

    class _FakeRepo(ChaptersRepo):
        def __init__(self):
            self.logger = MagicMock()

        @contextmanager
        def _conn(self, dict_rows=False):
            yield conn

    repo = _FakeRepo()
    # Retranslating chapter 6 sees 3, 4, 5 in chronological order (skips blank ch 2 & future ch 6)
    res = repo.get_recent_chapter_summaries(1, before_chapter=6, limit=3)
    assert res == [
        {"chapter": 3, "title": "First Clash", "summary": "Ch 3 summary."},
        {"chapter": 4, "title": None, "summary": "Ch 4 summary."},
        {"chapter": 5, "title": "Breakthrough", "summary": "Ch 5 summary."},
    ]
    # Retranslating chapter 4 sees only ch 1 and ch 3 (never ch 4/5/6)
    res_earlier = repo.get_recent_chapter_summaries(1, before_chapter=4, limit=3)
    assert [r["chapter"] for r in res_earlier] == [1, 3]
    # Chapter 1 or invalid inputs return []
    assert repo.get_recent_chapter_summaries(1, before_chapter=1, limit=3) == []
    assert repo.get_recent_chapter_summaries(1, before_chapter=None, limit=3) == []
    assert repo.get_recent_chapter_summaries(1, before_chapter=True, limit=3) == []
    assert repo.get_recent_chapter_summaries(None, before_chapter=5, limit=3) == []


def test_recent_summaries_live_in_dynamic_suffix_preserving_prefix_cache():
    em = MagicMock()
    em.entities_inside_text.return_value = {"exact": {}, "similar": {}}
    eng = _engine(repo=em)

    s1 = [{"chapter": 1, "title": "Start", "summary": "Hero leaves village."}]
    s2 = [
        {"chapter": 1, "title": "Start", "summary": "Hero leaves village."},
        {"chapter": 2, "title": "City", "summary": "Hero arrives at capital."},
    ]
    p1 = eng.generate_system_prompt(
        ["正文"], {"characters": {}}, do_count=False,
        book_prompt_template=SAMPLE_TEMPLATE, chapter_number=2,
        chapter_title="第二章", recent_summaries=s1,
    )
    p2 = eng.generate_system_prompt(
        ["正文"], {"characters": {}}, do_count=False,
        book_prompt_template=SAMPLE_TEMPLATE, chapter_number=3,
        chapter_title="第三章", recent_summaries=s2,
    )
    marker = "\n\n---\n\nPRE-TRANSLATED ENTITIES:"
    assert p1.split(marker, 1)[0] == p2.split(marker, 1)[0]
    assert "RECENT CHAPTER SUMMARIES" in p2
    assert p2.index("PRE-TRANSLATED ENTITIES:") < p2.index("RECENT CHAPTER SUMMARIES") < p2.index("CURRENT CHAPTER:")
    assert "- Chapter 2 (City): Hero arrives at capital." in p2

    # Absent when no summaries provided
    p0 = eng.generate_system_prompt(
        ["正文"], {"characters": {}}, do_count=False,
        book_prompt_template=SAMPLE_TEMPLATE, chapter_number=1,
    )
    assert "RECENT CHAPTER SUMMARIES" not in p0


def test_recent_chapter_summaries_helper_truncates_and_guards():
    em = MagicMock()
    em.get_recent_chapter_summaries.return_value = [
        {"chapter": 4, "title": " Long ", "summary": "word " * 200},
        {"chapter": 5, "title": "", "summary": "   "},
    ]
    eng = _engine(repo=em)
    cleaned = eng._recent_chapter_summaries(1, 6)
    assert len(cleaned) == 1
    assert cleaned[0]["title"] == "Long"
    assert len(cleaned[0]["summary"]) <= eng.RECENT_SUMMARY_MAX_CHARS
    assert cleaned[0]["summary"].endswith("…")
    # Skips DB call for chapter 1 or missing book_id
    em.get_recent_chapter_summaries.reset_mock()
    assert eng._recent_chapter_summaries(1, 1) == []
    assert eng._recent_chapter_summaries(None, 5) == []
    assert em.get_recent_chapter_summaries.call_count == 0


def test_every_engine_prompt_build_forwards_recent_summaries():
    import os
    import re
    src = open(
        os.path.join(os.path.dirname(__file__), "..", "translation_engine.py"),
        encoding="utf-8",
    ).read()
    calls = []
    for m in re.finditer(r"self\.generate_system_prompt\(", src):
        depth, i = 0, m.end() - 1
        while True:
            c = src[i]
            depth += c == "("
            depth -= c == ")"
            i += 1
            if depth == 0:
                break
        calls.append(src[m.start():i])
    assert len(calls) >= 3
    for call in calls:
        assert "recent_summaries=" in call, call


def test_mcp_tools_section_guides_exhaustive_exact_and_parallel_batching():
    from research_tools import mcp_tools_section

    text = mcp_tools_section({"book_id": 7, "book_title": "B", "chapter_number": 12, "max_turns": 8})
    assert "every exact glossary match" in text
    assert "0-1 lookups" in text
    assert "in parallel in the same turn" in text
    assert "beyond any recent summaries" in text
    # Preserves existing contracts tested elsewhere
    assert 'chapters="<12"' in text
    assert "t9_search_chapters" in text and "t9_get_book" in text
    assert "Gender and category reflect current truth" in text


# ── Batch 2: compact JSON response template & contract ──────────────────────

def test_response_template_and_contract_request_compact_json():
    from prompt_contract import response_contract_section

    eng = _engine()
    raw = eng._build_response_template(
        ["characters", "places"],
        {"characters": {"林风": {"translation": "Lin Feng", "gender": "male"}}, "places": {}},
        chapter_number=3,
        gendered_categories=["characters"],
        note_updates_enabled=True,
    )
    # Compact single-line JSON with no indentation whitespace
    assert "\n" not in raw
    assert ": " not in raw.split('"summary"')[0]
    parsed = json.loads(raw)
    assert parsed["chapter"] == 3
    assert parsed["entities"]["characters"]["林风"]["translation"] == "Lin Feng"

    contract = response_contract_section("full", ["characters"], raw)
    assert "Output must be valid JSON" in contract
    assert "compact JSON" in contract


def test_json_recovery_handles_compact_single_line_payloads():
    # Unclosed root with nested note_updates on compact single-line JSON
    compact_broken = (
        '{"title":"Ch 1","chapter":1,"summary":"S","content":["Line one.","Line two."],'
        '"entities":{"characters":{},"note_updates":{"林风":{"note":"Updated.","reason":"R"}}}'
    )
    recovered, reason = jr.try_recover_unclosed_root(compact_broken, finish_reason="stop")
    assert recovered is not None
    assert reason == "unclosed_root_with_nested_siblings"
    assert recovered["entities"]["note_updates"]["林风"]["note"] == "Updated."

    # Complete compact payload classifies as COMPLETE
    assert jr.classify(compact_broken + "}") == jr.COMPLETE


# ── Review follow-up fixes ──────────────────────────────────────────────────

def test_duplicate_translation_detects_new_vs_existing_when_model_emits_only_new():
    logger = MagicMock()
    eng = _engine(logger=logger)
    existing = {
        "characters": {
            "秦銘": {"translation": "Qin Ming"},
            "魏大人": {"translation": "Magistrate Wei"},
            "魏縣令": {"translation": "Magistrate Wei"},
        }
    }
    # Model only emits newly introduced entity (PR #7 contract); collides with existing 秦銘
    emitted = {"characters": {"小秦": {"translation": "Qin Ming"}}}
    eng._check_for_translation_duplicates(
        emitted, new_entities=emitted, existing_entities=existing
    )
    assert logger.warning.call_count == 3

    # Re-echoing an existing entity must NOT self-warn against itself
    logger.reset_mock()
    echoed = {"characters": {"秦銘": {"translation": "Qin Ming"}}}
    eng._check_for_translation_duplicates(
        echoed, new_entities={}, existing_entities=existing
    )
    assert logger.warning.call_count == 0
    assert logger.debug.call_count == 0


def test_get_recent_chapter_summaries_excludes_discussion_chapter_zero():
    import sqlite3
    from contextlib import contextmanager
    from db.chapters_repo import ChaptersRepo

    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE chapters (book_id INT, chapter_number INT, title TEXT, summary TEXT)"
    )
    conn.executemany(
        "INSERT INTO chapters VALUES (?, ?, ?, ?)",
        [
            (1, 0, "Book Discussion", "Sentinel discussion thread summary."),
            (1, 1, "Chapter One", "Real chapter 1 summary."),
        ],
    )
    conn.commit()

    class _FakeRepo(ChaptersRepo):
        def __init__(self):
            self.logger = MagicMock()

        @contextmanager
        def _conn(self, dict_rows=False):
            yield conn

    res = _FakeRepo().get_recent_chapter_summaries(1, before_chapter=2, limit=3)
    assert res == [{"chapter": 1, "title": "Chapter One", "summary": "Real chapter 1 summary."}]


def test_gemini_unspecified_finish_reason_does_not_mask_max_tokens():
    from providers.base import StreamingResponse

    broken_nested = (
        '{"title":"Ch 1","chapter":1,"summary":"S","content":["Line one."],'
        '"entities":{"characters":{},"note_updates":{"林风":{"note":"Updated.","reason":"R"}}}'
    )
    valid_retry = json.dumps({
        "title": "Ch 1",
        "chapter": 1,
        "summary": "S",
        "content": ["Line one."],
        "entities": {"characters": {}},
    })
    attempt_num = {"n": 0}

    class _FakeGeminiStreamProvider:
        provider_name = "Google Gemini"
        supports_mcp_tools = False

        def chat_completion(self, **kwargs):
            attempt_num["n"] += 1
            if attempt_num["n"] == 1:
                chunks = [
                    types.SimpleNamespace(
                        text=broken_nested[:40],
                        candidates=[types.SimpleNamespace(
                            finish_reason=types.SimpleNamespace(name="FINISH_REASON_UNSPECIFIED")
                        )],
                        done=False,
                    ),
                    types.SimpleNamespace(
                        text=broken_nested[40:],
                        candidates=[types.SimpleNamespace(
                            finish_reason=types.SimpleNamespace(name="MAX_TOKENS")
                        )],
                        done=True,
                    ),
                ]
            else:
                chunks = [
                    types.SimpleNamespace(
                        text=valid_retry,
                        candidates=[types.SimpleNamespace(
                            finish_reason=types.SimpleNamespace(name="STOP")
                        )],
                        done=True,
                    ),
                ]
            return StreamingResponse(iter(chunks))

        def get_streaming_content(self, chunk):
            return chunk.text

        def is_stream_complete(self, chunk):
            return chunk.done

        def validate_json_response(self, text):
            return json.loads(text)

    cfg = MagicMock()
    cfg.translation_model = "gemini:test"
    cfg.get_client.return_value = (_FakeGeminiStreamProvider(), "gemini-test")
    cfg.get_max_chars.return_value = 100000
    cfg.repetition_guard = False
    cfg.entity_note_updates = False
    cfg.json_auto_repair = True

    db = MagicMock()
    db.get_book.return_value = {"id": 1, "source_language": "zh", "title": "T"}
    db.get_book_prompt_template.return_value = None
    db.get_entities_snapshot.return_value = {"characters": {}}
    db.get_book_categories.return_value = ["characters"]
    db.get_book_gendered_categories.return_value = ["characters"]
    db.get_token_ratio.return_value = 1.0
    db.find_new_entities.return_value = {}
    db.combine_json_entities.side_effect = lambda a, b: a

    eng = TranslationEngine(cfg, MagicMock(), db)
    eng.generate_system_prompt = lambda *a, **k: "SYSTEM"
    eng.apply_historic_notes = lambda *a, **k: False
    eng._inline_footnote_section = lambda *a, **k: ""
    eng._mcp_tools_kwargs = lambda *a, **k: {}

    res = eng.translate_chapter(["正文。"], book_id=1, chapter_number=1, stream=True)
    # Attempt 1 hit MAX_TOKENS after an earlier FINISH_REASON_UNSPECIFIED chunk,
    # so it must have retried rather than recovering the truncated payload.
    assert attempt_num["n"] == 2
    assert res["end_object"]["content"] == ["Line one."]


def test_translate_chapter_prefers_explicit_chapter_number_over_echoed_example():
    from providers.base import StreamingResponse

    # Model mistakenly echoes chapter=3 from the static worked example while translating ch 42
    payload = json.dumps({
        "title": "Chapter 42",
        "chapter": 3,
        "summary": "S",
        "content": ["Hello."],
        "entities": {"characters": {"新角色": {"translation": "New Char"}}},
    })

    class _Provider:
        provider_name = "Fake"
        supports_mcp_tools = False

        def chat_completion(self, **kwargs):
            return StreamingResponse(iter([
                types.SimpleNamespace(text=payload, done=True),
            ]))

        def get_streaming_content(self, chunk):
            return chunk.text

        def is_stream_complete(self, chunk):
            return chunk.done

        def validate_json_response(self, text):
            return json.loads(text)

    cfg = MagicMock()
    cfg.translation_model = "fake:m"
    cfg.get_client.return_value = (_Provider(), "m")
    cfg.get_max_chars.return_value = 100000
    cfg.repetition_guard = False
    cfg.entity_note_updates = False
    cfg.json_auto_repair = True

    db = MagicMock()
    db.get_book.return_value = {"id": 1, "source_language": "zh", "title": "T"}
    db.get_book_prompt_template.return_value = None
    db.get_entities_snapshot.return_value = {"characters": {}}
    db.get_book_categories.return_value = ["characters"]
    db.get_book_gendered_categories.return_value = ["characters"]
    db.get_token_ratio.return_value = 1.0
    db.find_new_entities.side_effect = lambda old, new: EntitiesRepo.find_new_entities(None, old, new)
    db.combine_json_entities.side_effect = lambda a, b: EntitiesRepo.combine_json_entities(None, a, b)

    eng = TranslationEngine(cfg, MagicMock(), db)
    eng.generate_system_prompt = lambda *a, **k: "SYSTEM"
    eng.apply_historic_notes = lambda *a, **k: False
    eng._inline_footnote_section = lambda *a, **k: ""
    eng._mcp_tools_kwargs = lambda *a, **k: {}

    res = eng.translate_chapter(["新角色出场。"], book_id=1, chapter_number=42, stream=True)
    assert res["current_chapter"] == 42
    assert res["end_object"]["entities"]["characters"]["新角色"]["last_chapter"] == 42


def test_claude_does_not_emit_empty_static_block_when_boundary_leads_prompt():
    p = ClaudeProvider.__new__(ClaudeProvider)
    p.max_output_tokens = 8192
    calls = []

    class _FakeMessages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text="ok")],
                stop_reason="end_turn",
                usage=types.SimpleNamespace(input_tokens=1, output_tokens=1),
                model="m",
            )

    p.client = types.SimpleNamespace(messages=_FakeMessages())
    sys_prompt = "\n\n---\n\nPRE-TRANSLATED ENTITIES:\n\n{}"
    p.chat_completion(
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": "hi"},
        ],
        model="claude-sonnet-4-6",
        stream=False,
    )
    assert calls[0]["system"] == sys_prompt
