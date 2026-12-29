"""The opt-in `web_search=N` option (backfill_original_urls.py): Claude Code
gets WebSearch/WebFetch only when asked, and the Anthropic API provider adds
the server tool, resumes pause_turn and reports searches. Translation calls
(no web_search) keep their tools off. Codex is covered in test_codex_provider."""
import json
import types

import pytest

import providers.claude_code_provider as ccmod
from providers.claude_code_provider import ClaudeCodeProvider
from providers.claude_provider import ClaudeProvider


# --- Claude Code CLI ---------------------------------------------------------

@pytest.fixture
def cc(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_DEBUG", raising=False)
    provider = ClaudeCodeProvider(bin_path="/bin/true")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
            {"type": "result", "result": '{"url": null}', "is_error": False,
             "usage": {"input_tokens": 5, "output_tokens": 7}}))
    monkeypatch.setattr(ccmod.subprocess, "run", run)
    provider.calls = calls
    return provider


def _arg(cmd, flag):
    return cmd[cmd.index(flag) + 1] if flag in cmd else None


def test_claude_code_translation_keeps_tools_off(cc):
    cc.chat_completion([{"role": "user", "content": "hi"}], model="sonnet")
    cmd = cc.calls[-1]
    assert _arg(cmd, "--tools") == "" and "--allowedTools" not in cmd and "--max-turns" not in cmd


def test_claude_code_web_search_allows_search_and_fetch_only(cc):
    resp = cc.chat_completion([{"role": "user", "content": "find it"}], model="sonnet", web_search=6)
    cmd = cc.calls[-1]
    assert _arg(cmd, "--tools") == "WebSearch,WebFetch"
    assert _arg(cmd, "--allowedTools") == "WebSearch,WebFetch"
    assert _arg(cmd, "--max-turns") == "14"
    assert "--strict-mcp-config" in cmd                       # still no account MCP servers
    assert cc.get_response_content(resp) == '{"url": null}'


def test_claude_code_web_search_needs_a_plain_call(cc):
    with pytest.raises(ValueError):
        cc.chat_completion([{"role": "user", "content": "x"}], model="sonnet", web_search=2, stream=True)


# --- Anthropic API -----------------------------------------------------------

def _msg(stop, blocks, searches=0, container=None):
    usage = types.SimpleNamespace(input_tokens=100, output_tokens=10, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0,
                                  server_tool_use=types.SimpleNamespace(web_search_requests=searches))
    return types.SimpleNamespace(stop_reason=stop, content=blocks, usage=usage, model="claude-sonnet-5-5",
                                 container=container)


def _api(responses):
    p = ClaudeProvider.__new__(ClaudeProvider)
    p.max_output_tokens = 8192
    calls = []

    def create(**kw):
        calls.append(kw)
        return responses.pop(0)
    p.client = types.SimpleNamespace(messages=types.SimpleNamespace(create=create))
    return p, calls


def test_api_translation_sends_no_tools():
    p, calls = _api([_msg("end_turn", [types.SimpleNamespace(type="text", text="ok")])])
    p.chat_completion([{"role": "user", "content": "hi"}], model="claude-sonnet-5-5")
    assert "tools" not in calls[0]


def test_api_web_search_resumes_pause_turn_and_sums_usage():
    search = types.SimpleNamespace(type="server_tool_use", name="web_search", input={"query": "起点 没钱修什么仙"})
    first = _msg("pause_turn", [search], searches=2, container=types.SimpleNamespace(id="c1"))
    final = _msg("end_turn", [types.SimpleNamespace(type="text", text='{"url": "https://www.qidian.com/book/1/"}')],
                 searches=1)
    p, calls = _api([first, final])
    resp = p.chat_completion([{"role": "user", "content": "find it"}], model="claude-sonnet-5-5", web_search=6)
    assert calls[0]["tools"] == [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6}]
    assert calls[1]["messages"][-1] == {"role": "assistant", "content": [search]}   # paused turn sent back as is
    assert calls[1]["container"] == "c1"
    assert p.get_response_content(resp) == '{"url": "https://www.qidian.com/book/1/"}'
    assert resp["usage"]["web_searches"] == 3 and resp["usage"]["prompt_tokens"] == 200
    assert resp["searches"] == ["起点 没钱修什么仙"]


def test_claude_code_failure_with_empty_stderr_names_the_result(monkeypatch):
    provider = ClaudeCodeProvider(bin_path="/bin/true")
    monkeypatch.setattr(ccmod.subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(
        returncode=1, stderr="", stdout=json.dumps({"type": "result", "subtype": "error_max_turns",
                                                    "is_error": False, "result": ""})))
    with pytest.raises(RuntimeError, match="error_max_turns"):
        provider.chat_completion([{"role": "user", "content": "x"}], model="sonnet", web_search=2)


def test_claude_code_effort_overrides_environment_per_call(cc, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_EFFORT", "low")
    for model, expected in [("sonnet#effort=max", "max"), ("sonnet", "low")]:
        cc.chat_completion([{"role": "user", "content": "hi"}], model=model)
        assert _arg(cc.calls[-1], "--model") == "sonnet"
        assert _arg(cc.calls[-1], "--effort") == expected
