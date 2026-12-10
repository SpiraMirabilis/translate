"""The static/per-chapter prompt split for CLI providers, and the cache and
thinking token columns that make its effect measurable."""
import json
import types

import pytest

import research_tools as research
from prompt_contract import DYNAMIC_SECTION_BOUNDARY, split_static_prefix
from providers.claude_code_provider import ClaudeCodeProvider
from translation_engine import usage_extras

STATIC = "BOOK RULES\n\n---\n\nRESPONSE FORMAT: json"
TOOLS = {"url": "http://127.0.0.1:8766/mcp", "book_id": 7, "book_title": "B", "max_turns": 8}


def _prompt(chapter):
    return (STATIC + DYNAMIC_SECTION_BOUNDARY + f'\n\n{{"characters":{{"exact":{{"甲{chapter}":{{}}}}}}}}\n'
            f"\n---\n\nCURRENT CHAPTER:\n{chapter}\n")


def test_split_static_prefix_cuts_at_the_per_chapter_boundary():
    static, dynamic = split_static_prefix(_prompt(5))
    assert static == STATIC
    assert dynamic.startswith("PRE-TRANSLATED ENTITIES:\n\n{") and "CURRENT CHAPTER:\n5" in dynamic


@pytest.mark.parametrize("prompt", ["", None, "a utility prompt",
                                    DYNAMIC_SECTION_BOUNDARY + "\n\n{}"])
def test_split_static_prefix_leaves_prompts_without_a_static_part_alone(prompt):
    assert split_static_prefix(prompt) == (prompt or "", "")


@pytest.mark.parametrize("tools", [None, TOOLS])
def test_cli_system_prompt_is_identical_across_chapters(tools):
    parts = [research.cli_prompt_parts(_prompt(ch), f"Translate: text {ch}",
                                       tools and {**tools, "chapter_number": ch})
             for ch in (11, 12)]
    (sys_a, user_a), (sys_b, user_b) = parts
    assert sys_a == sys_b and sys_a.startswith(STATIC)
    assert "PRE-TRANSLATED ENTITIES:" not in sys_a
    # Everything per-chapter is in the user message, ahead of the source text.
    assert user_a != user_b
    for ch, user in ((11, user_a), (12, user_b)):
        assert user.startswith(research.CHAPTER_CONTEXT_HEADER)
        assert user.index("PRE-TRANSLATED ENTITIES:") < user.index(f"CURRENT CHAPTER:\n{ch}") \
            < user.index(f"Translate: text {ch}")
        assert user.endswith(f"Translate: text {ch}")
        if tools:
            assert f"You are on chapter {ch}." in user and f"chapter={ch}" in user
    if tools:
        assert "RESEARCH TOOLS (read-only):" in sys_a and "book_id=7" in sys_a
        assert "chapter 11" not in sys_a and "chapter=11" not in sys_a


def test_cli_prompt_without_a_per_chapter_tail_is_sent_as_before():
    tools = {**TOOLS, "chapter_number": 3}
    assert research.cli_prompt_parts("SYS", "hi") == ("SYS", "hi")
    assert research.cli_prompt_parts("SYS", "hi", tools, tools_suffix="\n- extra") == \
        ("SYS" + research.mcp_tools_section(tools) + "\n- extra", "hi")


def test_claude_code_sends_only_the_static_part_as_system_prompt(monkeypatch):
    import providers.claude_code_provider as mod
    monkeypatch.setenv("CLAUDE_CODE_KEEP_SESSIONS", "1")
    seen = {}

    def fake_run(cmd, **kw):
        with open(cmd[cmd.index("--system-prompt-file") + 1], encoding="utf-8") as f:
            seen.update(system=f.read(), user=kw["input"])
        return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
            "type": "result", "is_error": False, "result": '{"content": ["x"]}',
            "usage": {"input_tokens": 3, "cache_creation_input_tokens": 900,
                      "cache_read_input_tokens": 18000, "output_tokens": 50,
                      "output_tokens_details": {"thinking_tokens": 20}}}))

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    resp = ClaudeCodeProvider(bin_path="/bin/true").chat_completion(
        [{"role": "system", "content": _prompt(9)}, {"role": "user", "content": "Translate: 原文"}],
        model="m", response_format={"type": "json_object"})
    assert seen["system"] == STATIC
    assert "PRE-TRANSLATED ENTITIES:" in seen["user"] and "Translate: 原文" in seen["user"]
    # The non-streaming path reports real usage too (it used to log zeros).
    assert resp["choices"][0]["message"]["content"] == '{"content": ["x"]}'
    assert resp["usage"] == {
        "prompt_tokens": 18903, "completion_tokens": 50, "total_tokens": 18953,
        "cached_tokens": 18000, "cache_read_input_tokens": 18000,
        "cache_creation_input_tokens": 900, "thinking_tokens": 20}


def test_usage_extras_maps_provider_names_and_keeps_unreported_as_none():
    assert usage_extras({"cached_tokens": 5, "cache_creation_input_tokens": 7, "thinking_tokens": 2}) == \
        {"cached_tokens": 5, "cache_creation_tokens": 7, "thinking_tokens": 2}
    assert usage_extras({"cache_read_input_tokens": 0}) == \
        {"cached_tokens": 0, "cache_creation_tokens": None, "thinking_tokens": None}
    assert usage_extras(None) == \
        {"cached_tokens": None, "cache_creation_tokens": None, "thinking_tokens": None}


def test_api_call_log_stores_cache_and_thinking_tokens(db):
    kw = dict(session_id="s", book_id=None, chapter_number=1, chunk_index=1, total_chunks=1,
              system_prompt="sys", user_prompt="u", response_text="r", model_name="m", provider="p")
    full = db.log_api_call(**kw, prompt_tokens=100, completion_tokens=10, total_tokens=110,
                           cached_tokens=80, cache_creation_tokens=15, thinking_tokens=4)
    bare = db.log_api_call(**kw)
    row = db.get_api_call(full)
    assert (row["cached_tokens"], row["cache_creation_tokens"], row["thinking_tokens"]) == (80, 15, 4)
    row = db.get_api_call(bare)
    assert (row["cached_tokens"], row["cache_creation_tokens"], row["thinking_tokens"]) == (None, None, None)


# ── worked example and the "similar" bucket ──────────────────────────────────

from tests.test_pipeline_optimizations import SAMPLE_TEMPLATE, _MiniRepo, _engine  # noqa: E402
from tests.conftest import FakeLogger  # noqa: E402


def _static(glossary, **kw):
    prompt = _engine(repo=_MiniRepo(FakeLogger())).generate_system_prompt(
        ["他拜見了秦銘。"], glossary, do_count=False, book_prompt_template=SAMPLE_TEMPLATE,
        chapter_number=7, gendered_categories=["characters"], **kw)
    return prompt, split_static_prefix(prompt)


def test_worked_example_does_not_depend_on_the_glossary_contents():
    """Editing an entity, or a category getting its first entries, must not
    change the static prefix — only the category list may."""
    empty = {"characters": {}, "places": {}, "sects": {}}
    full = {
        "characters": {"秦銘": {"translation": "Qin Ming", "gender": "male", "note": "MC"},
                       "文睿": {"translation": "Wenrui", "gender": "male"}},
        "places": {"黑白山": {"translation": "Black-White Mountain"}},
        "sects": {},
    }
    _, (static_empty, _) = _static(empty)
    _, (static_full, dyn_full) = _static(full)
    assert static_empty == static_full
    assert "Qin Ming" not in static_full and "Qin Ming" in dyn_full
    # Every category is still in the example: a missing one stops being used.
    example = static_full[static_full.index("++++"):]
    for cat in full:
        assert f'"{cat}"' in example
    _, (static_more, _) = _static({**full, "artifacts": {}})
    assert static_more != static_full and '"artifacts"' in static_more


def test_similar_bucket_is_dropped_only_when_asked():
    glossary = {"characters": {
        "秦銘": {"translation": "Qin Ming", "gender": "male"},
        "秦銘之父": {"translation": "Qin Ming's Father", "gender": "male"},
        "王老前輩": {"translation": "Senior Wang", "gender": "male"},
    }}
    eng = _engine(repo=_MiniRepo(FakeLogger()))
    args = dict(do_count=False, book_prompt_template=SAMPLE_TEMPLATE, chapter_number=7,
                gendered_categories=["characters"])
    with_similar = eng.generate_system_prompt(["秦銘拜見了李老前輩。"], glossary, **args)
    without = eng.generate_system_prompt(["秦銘拜見了李老前輩。"], glossary, omit_similar=True, **args)
    static_a, dyn_a = split_static_prefix(with_similar)
    static_b, dyn_b = split_static_prefix(without)
    assert static_a == static_b                       # the gate never touches the cached part
    assert '"similar"' in dyn_a and "Senior Wang" in dyn_a
    assert '"similar"' not in dyn_b and "Senior Wang" not in dyn_b
    assert '"exact"' in dyn_b and "Qin Ming" in dyn_b


@pytest.mark.parametrize("healthy,setting,expected", [
    (True, True, True), (False, True, False), (True, False, False), ("raise", True, False)])
def test_similar_is_replaced_only_by_verified_research_tools(monkeypatch, healthy, setting, expected):
    def probe(url):
        if healthy == "raise":
            raise research.ResearchCompatibilityError("old server")
        return healthy

    monkeypatch.setattr(research, "_mcp_reachable", probe)
    eng = _engine()
    eng.config.research_replaces_similar = setting
    tools = {**TOOLS, "chapter_number": 4}
    assert eng._research_replaces_similar({"mcp_tools": tools}) is expected
    assert bool(tools.get("similar_omitted")) is expected
    # The addendum hands the search to the model exactly when the bucket is gone.
    assert ('carries no "similar" bucket' in research.mcp_tools_static_section(tools)) is expected


def test_no_tools_keeps_similar():
    assert _engine()._research_replaces_similar({}) is False
