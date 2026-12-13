"""AgyProvider against a stand-in `agy` executable (no network, no login).

The fake CLI records its argv, cwd, HOME, the custom agent file and its stdin,
writes the per-call state a real agy writes (a conversation, a log, a cache)
under its HOME, then prints the stream-json events `agy -p` would, chosen by
FAKE_AGY_MODE.
"""
import errno
import json
import os
import stat
import sys
import time

import pytest

from providers.agy_provider import AGENT_NAME, AgyProvider
from providers.base import ClassifiedProviderError, OverloadedError, SessionLimitError
from providers.factory import ProviderFactory

FAKE = r'''#!PYTHON
import json, os, subprocess, sys, time
mode = os.environ.get("FAKE_AGY_MODE", "ok")
if mode == "early":
    sys.stderr.write("agy: fatal: sign-in expired, run agy to sign in again\n")
    sys.exit(2)
if mode == "noread":
    time.sleep(30)
stdin = sys.stdin.read()
if mode in ("helper_success", "helper_timeout"):
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    if mode == "helper_timeout":
        sys.exit(0)
home = os.environ["HOME"]
agent_file = os.path.join(os.getcwd(), ".agents", "agents", "t9-translate.md")
tok = os.path.join(home, ".gemini", "antigravity-cli", "antigravity-oauth-token")
mcp_path = os.path.join(home, ".gemini", "config", "mcp_config.json")
settings_path = os.path.join(home, ".gemini", "antigravity-cli", "settings.json")
cfg_dir = os.path.join(home, ".gemini", "config")
with open(os.environ["FAKE_AGY_LOG"], "w", encoding="utf-8") as f:
    json.dump({"argv": sys.argv[1:], "stdin": stdin, "cwd": os.getcwd(), "home": home,
               "call_home": os.environ.get("AGY_CALL_HOME"),
               "xdg": os.environ.get("XDG_CONFIG_HOME"),
               "token_is_link": os.path.islink(tok),
               "token": open(tok).read() if os.path.exists(tok) else None,
               "scope": (open(os.path.join(home, ".config", "antigravity", "credential-user-scope")).read()
                         if os.path.exists(os.path.join(home, ".config", "antigravity", "credential-user-scope")) else None),
               "mcp_config": json.loads(open(mcp_path, encoding="utf-8").read()) if os.path.exists(mcp_path) else None,
               "settings": json.loads(open(settings_path, encoding="utf-8").read()) if os.path.exists(settings_path) else None,
               "config_entries": sorted(os.listdir(cfg_dir)) if os.path.isdir(cfg_dir) else [],
               "agent": open(agent_file, encoding="utf-8").read()}, f)
# What a real agy leaves behind for every call.
st = os.path.join(home, ".gemini", "antigravity-cli")
os.makedirs(os.path.join(st, "conversations"), exist_ok=True)
os.makedirs(os.path.join(st, "log"), exist_ok=True)
open(os.path.join(st, "conversations", "c1.db"), "w").write("the whole chapter")
open(os.path.join(st, "log", "cli.log"), "w").write("log")
open(os.path.join(st, "jetbox_summaries_proto.pb"), "w").write("preview of the chapter")
real_tok = os.environ.get("FAKE_REAL_TOKEN")
if mode == "refresh":            # refresh written by rename
    os.unlink(tok)
    open(tok, "w").write('{"t": 2}')
elif mode == "refresh_inplace":  # refresh the way agy 1.5.12 does it (os.WriteFile)
    with open(tok, "w") as f:
        f.write('{"t": 2}')
    with open(os.environ["FAKE_AGY_LOG"] + ".during", "w") as f:
        f.write(open(real_tok).read())
elif mode == "refresh_empty":
    open(tok, "w").close()
elif mode == "refresh_truncated":
    open(tok, "w").write('{"t": ')
elif mode == "refresh_race":     # another call saves a newer login meanwhile
    open(real_tok, "w").write('{"t": "other"}')
    open(tok, "w").write('{"t": 2}')

def ev(**e):
    print(json.dumps(e), flush=True)

ev(event="init", conversation_id="c1", init={"model": "m", "agent": "t9-translate",
   "tools": ["run_command", "future_tool"]})
ev(event="step_update", step_update={"step_index": 0, "state": "DONE", "step_type": "user_input"})
def delta(t):
    ev(event="step_update", step_update={"step_index": 1, "state": "ACTIVE",
       "step_type": "agent_response", "text_delta": t})
def result(text, **extra):
    ev(event="result", result=dict({"status": "SUCCESS", "response": text,
       "usage": {"input_tokens": 120, "output_tokens": 30}}, **extra))
if mode == "tool":
    ev(event="step_update", step_update={"step_index": 1, "state": "ACTIVE", "step_type": "run_command"})
elif mode == "tool_metadata":
    ev(event="step_update", step_update={"step_type": "future_step", "tool_name": "new_tool"})
elif mode == "advertised_tool":
    ev(event="step_update", step_update={"step_type": "future_tool"})
elif mode in ("stderr", "result_error"):
    sys.stderr.write("429 Too Many Requests, retrying in 30s\n"
                     "model not found for your account\n"
                     "INFO shutting down\n")
    sys.stderr.flush()
    if mode == "result_error":
        ev(event="result", result={"status": "ERROR", "error": "429 Too Many Requests"})
    sys.exit(1)
elif mode.startswith("error:"):
    ev(event="result", result={"status": "ERROR", "response": "", "error": mode[6:], "finished_reason": "error"})
elif mode == "partial":
    delta('{"content":')
    result('{"content":["Translation"]}')
elif mode == "diverge":
    delta('{"content":["Something else"]}')
    result('{"content":["Translation"]}')
elif mode == "cached":
    for part in ['{"content":', '["Translation"]}']:
        delta(part)
    # agy emits uncached input_tokens (PromptTokenCount - CachedContentTokenCount)
    # and total_tokens = input_tokens + output_tokens.
    result('{"content":["Translation"]}',
           usage={"input_tokens": 1500, "cache_read_tokens": 3500,
                  "output_tokens": 200, "total_tokens": 1700})
elif mode == "bad_usage":
    for part in ['{"content":', '["Translation"]}']:
        delta(part)
    result('{"content":["Translation"]}',
           usage={"input_tokens": "not-a-number", "cache_read_tokens": None, "output_tokens": "bad"})
elif mode == "empty_usage":
    for part in ['{"content":', '["Translation"]}']:
        delta(part)
    result('{"content":["Translation"]}', usage={})
elif mode == "slow":
    delta('{"content":')
    time.sleep(60)
elif mode == "research":
    ev(event="step_update", step_update={"step_index": 1, "state": "ACTIVE",
       "step_type": "agent_response", "text_delta": "Let me check the glossary."})
    ev(event="step_update", step_update={"step_index": 1, "state": "DONE",
       "step_type": "agent_response", "text_delta": "\n"})
    ev(event="step_update", step_update={"step_index": 2, "state": "ACTIVE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities", "parameters": {"query": "青云宗"}}})
    ev(event="step_update", step_update={"step_index": 2, "state": "DONE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities", "output": "Azure Cloud Sect"}})
    ev(event="step_update", step_update={"step_index": 3, "state": "ACTIVE",
       "step_type": "agent_response", "text_delta": '{"content":'})
    ev(event="step_update", step_update={"step_index": 3, "state": "DONE",
       "step_type": "agent_response", "text_delta": '["Translation"]}\n'})
    result('Let me check the glossary.\n{"content":["Translation"]}\n')
elif mode == "research_plain":
    ev(event="step_update", step_update={"step_index": 1, "state": "DONE",
       "step_type": "agent_response", "text_delta": "Checking.\n"})
    ev(event="step_update", step_update={"step_index": 2, "state": "DONE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities", "output": "ok"}})
    ev(event="step_update", step_update={"step_index": 3, "state": "DONE",
       "step_type": "agent_response", "text_delta": "Plain final answer"})
    result("Checking.\nPlain final answer")
elif mode == "research_tool_error":
    ev(event="step_update", step_update={"step_index": 1, "state": "DONE",
       "step_type": "agent_response"})
    ev(event="step_update", step_update={"step_index": 2, "state": "ACTIVE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities"}})
    ev(event="step_update", step_update={"step_index": 2, "state": "ERROR",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities", "error": {"type": "TOOL_ERROR", "message": "denied"}}})
    ev(event="step_update", step_update={"step_index": 3, "state": "DONE",
       "step_type": "agent_response", "text_delta": '{"content":["Fallback"]}'})
    result('{"content":["Fallback"]}')
elif mode == "research_budget":
    for idx in (2, 3):
        ev(event="step_update", step_update={"step_index": idx, "state": "ACTIVE",
           "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
           "tool_info": {"name": "mcp_t9_t9_search_entities"}})
        ev(event="step_update", step_update={"step_index": idx, "state": "DONE",
           "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
           "tool_info": {"name": "mcp_t9_t9_search_entities", "output": "ok"}})
    result('{"content":["TooMany"]}')
elif mode == "research_helper_tool":
    ev(event="step_update", step_update={"step_index": 2, "state": "ACTIVE",
       "step_type": "tool", "tool_name": "list_resources",
       "tool_info": {"name": "list_resources"}})
elif mode == "research_foreign_mcp":
    ev(event="step_update", step_update={"step_index": 2, "state": "ACTIVE",
       "step_type": "tool", "tool_name": "mcp_other_read_file",
       "tool_info": {"name": "mcp_other_read_file"}})
elif mode == "research_no_answer":
    ev(event="step_update", step_update={"step_index": 1, "state": "DONE",
       "step_type": "agent_response", "text_delta": "Checking.\n"})
    ev(event="step_update", step_update={"step_index": 2, "state": "DONE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities", "output": "ok"}})
    result("Checking.\n")
elif mode == "research_json_before_tool":
    ev(event="step_update", step_update={"step_index": 1, "state": "ACTIVE",
       "step_type": "agent_response", "text_delta": '{"checking": true}'})
    ev(event="step_update", step_update={"step_index": 2, "state": "ACTIVE",
       "step_type": "tool", "tool_name": "mcp_t9_t9_search_entities",
       "tool_info": {"name": "mcp_t9_t9_search_entities"}})
else:
    ev(event="step_update", step_update={"step_type": "planner_response", "thinking_delta": "thinking"})
    for part in ['{"content":', '["Translation"]}']:
        delta(part)
    result('{"content":["Translation"]}')
'''


@pytest.fixture
def fake_agy(tmp_path, monkeypatch):
    path = tmp_path / "agy"
    path.write_text(FAKE.replace("#!PYTHON", "#!" + sys.executable), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log.json"
    monkeypatch.setenv("FAKE_AGY_LOG", str(log))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("FAKE_AGY_MODE", raising=False)
    # The real (persistent) agy home with a file-based sign-in, as in Docker.
    real = tmp_path / "realhome"
    (real / ".config" / "antigravity").mkdir(parents=True)
    (real / ".config" / "antigravity" / "credential-user-scope").write_text("scope")
    (real / ".gemini" / "config").mkdir(parents=True)
    (real / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (real / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text('{"t": 1}')
    (real / ".gemini" / "antigravity-cli" / "settings.json").write_text("{}")
    monkeypatch.setenv("AGY_HOME", str(real))
    monkeypatch.setenv("FAKE_REAL_TOKEN", str(real / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"))
    return str(path), log, real


MESSAGES = [{"role": "system", "content": "# Rules\nTranslate.\n\n# More\nKeep names."},
            {"role": "user", "content": "Translate the following into English: \n你好"}]


def _rec(log):
    return json.loads(log.read_text(encoding="utf-8"))


def _tree(path):
    return sorted(os.path.relpath(os.path.join(d, f), path)
                  for d, _, files in os.walk(path) for f in files)


def test_runs_no_tools_agent(fake_agy):
    bin_path, log, _ = fake_agy
    p = AgyProvider(bin_path=bin_path)
    resp = p.chat_completion(MESSAGES, model="gemini-4-neon-medium")
    assert p.get_response_content(resp) == '{"content":["Translation"]}'
    assert resp["usage"] == {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}
    rec = _rec(log)
    argv = rec["argv"]
    assert argv[argv.index("--agent") + 1] == AGENT_NAME
    assert argv[argv.index("--model") + 1] == "gemini-4-neon-medium"
    assert "--sandbox" in argv and "--disable-slash-commands" in argv
    # The system prompt is the agent body, verbatim, with built-ins excluded.
    assert "excludeDefaultComponents: true" in rec["agent"] and "tools: []" in rec["agent"]
    assert rec["agent"].endswith("# Rules\nTranslate.\n\n# More\nKeep names.\n")
    # The user prompt goes in on stdin as one stream-json message.
    assert json.loads(rec["stdin"]) == {"event": "user", "message": {"content": MESSAGES[1]["content"]}}


def test_each_call_gets_a_throwaway_home_with_only_the_sign_in(fake_agy):
    bin_path, log, real = fake_agy
    before = _tree(real)
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    rec = _rec(log)
    assert rec["home"] != str(real) and rec["call_home"] == rec["home"]
    assert rec["xdg"] is None, "XDG_CONFIG_HOME would point agy outside the call home"
    # A private copy, never a link into the real home.
    assert not rec["token_is_link"] and rec["token"] == '{"t": 1}'
    assert rec["scope"] == "scope"
    # Everything agy wrote for the call is gone with the call dir…
    assert not os.path.exists(rec["home"]) and not os.path.exists(rec["cwd"])
    # …and nothing reached the real home but the sign-in lock.
    assert [f for f in _tree(real) if not f.endswith(".t9-login.lock")] == before


def _token(real):
    return real / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"


@pytest.mark.parametrize("mode", ["refresh", "refresh_inplace"])
def test_refreshed_sign_in_is_published(fake_agy, monkeypatch, mode):
    bin_path, log, real = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    tok = _token(real)
    assert tok.read_text() == '{"t": 2}'
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600
    assert not tok.is_symlink()
    assert not [f for f in os.listdir(tok.parent) if f.startswith(".t9-sync-")]
    if mode == "refresh_inplace":
        # agy's in-place write hit the call's copy, not the real token.
        assert open(str(log) + ".during").read() == '{"t": 1}'


@pytest.mark.parametrize("mode", ["refresh_empty", "refresh_truncated"])
def test_invalid_refresh_is_not_published(fake_agy, monkeypatch, mode):
    bin_path, _, real = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert _token(real).read_text() == '{"t": 1}'


def test_newer_login_saved_meanwhile_wins(fake_agy, monkeypatch):
    bin_path, _, real = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "refresh_race")
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert _token(real).read_text() == '{"t": "other"}'


def test_scope_file_follows_xdg_outside_docker(fake_agy, tmp_path, monkeypatch):
    bin_path, log, _ = fake_agy
    home = tmp_path / "desktophome"
    home.mkdir()
    xdg = tmp_path / "xdgconf"
    (xdg / "antigravity").mkdir(parents=True)
    (xdg / "antigravity" / "credential-user-scope").write_text("xdg-scope")
    monkeypatch.delenv("AGY_HOME")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    rec = _rec(log)
    assert rec["scope"] == "xdg-scope"
    assert rec["xdg"] is None  # the child resolves ~/.config inside its call home


def test_missing_sign_in_files_are_skipped(fake_agy, tmp_path, monkeypatch):
    """A desktop install keeps its sign-in in the system keyring: no token file
    to link, and the call must still run."""
    bin_path, log, _ = fake_agy
    empty = tmp_path / "keyringhome"
    empty.mkdir()
    monkeypatch.setenv("AGY_HOME", str(empty))
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert _rec(log)["token"] is None
    assert os.listdir(empty) == []


def test_streaming_yields_deltas_then_done(fake_agy):
    bin_path, _, _ = fake_agy
    p = AgyProvider(bin_path=bin_path)
    stream = p.chat_completion(MESSAGES, model="m", stream=True)
    chunks = list(stream)
    texts = [p.get_streaming_content(c) for c in chunks if p.get_streaming_content(c)]
    assert texts == ['{"content":', '["Translation"]}'], "should stream the deltas, not one blob"
    assert p.is_stream_complete(chunks[-1])
    assert stream.usage == {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
    }


def test_streaming_and_non_streaming_populate_cache_read_tokens(fake_agy, monkeypatch, caplog):
    import logging

    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "cached")
    p = AgyProvider(bin_path=bin_path)
    expected = {
        "prompt_tokens": 5000,
        "completion_tokens": 200,
        "total_tokens": 5200,
        "cached_tokens": 3500,
    }
    with caplog.at_level(logging.INFO, logger="providers.agy_provider"):
        stream = p.chat_completion(MESSAGES, model="m", stream=True)
        chunks = list(stream)
    assert p.is_stream_complete(chunks[-1])
    assert stream.usage == expected
    assert "agy CLI usage: input=5000 cached=3500 (70%) output=200" in caplog.text

    resp = p.chat_completion(MESSAGES, model="m", stream=False)
    assert resp["usage"] == expected


def test_usage_dict_handles_full_cache_hit_and_cache_write():
    assert AgyProvider._usage_dict({
        "input_tokens": 0,
        "cache_read_tokens": 4000,
        "output_tokens": 100,
        "total_tokens": 100,
    }) == {
        "prompt_tokens": 4000,
        "completion_tokens": 100,
        "total_tokens": 4100,
        "cached_tokens": 4000,
    }
    assert AgyProvider._usage_dict({
        "input_tokens": 100,
        "cache_read_tokens": 300,
        "cache_write_tokens": 600,
        "output_tokens": 50,
        "total_tokens": 150,
    }) == {
        "prompt_tokens": 1000,
        "completion_tokens": 50,
        "total_tokens": 1050,
        "cached_tokens": 300,
        "cache_creation_input_tokens": 600,
    }
    assert AgyProvider._usage_dict({"input_tokens": -5, "output_tokens": -1}) == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }


@pytest.mark.parametrize("mode", ["bad_usage", "empty_usage"])
def test_streaming_tolerates_malformed_or_empty_usage(fake_agy, monkeypatch, mode):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    p = AgyProvider(bin_path=bin_path)
    stream = p.chat_completion(MESSAGES, model="m", stream=True)
    text = "".join(p.get_streaming_content(c) or "" for c in stream)
    assert text == '{"content":["Translation"]}'
    assert stream.usage == {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }


def test_stream_emits_tail_missing_from_deltas(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "partial")
    p = AgyProvider(bin_path=bin_path)
    text = "".join(p.get_streaming_content(c) or "" for c in p.chat_completion(MESSAGES, model="m", stream=True))
    assert text == '{"content":["Translation"]}'


def test_stream_that_disagrees_with_final_fails(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "diverge")
    p = AgyProvider(bin_path=bin_path)
    with pytest.raises(RuntimeError, match="does not match"):
        list(p.chat_completion(MESSAGES, model="m", stream=True))


def test_closing_a_stream_early_kills_and_cleans_up(fake_agy, monkeypatch):
    bin_path, log, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    p = AgyProvider(bin_path=bin_path)
    s = p.chat_completion(MESSAGES, model="m", stream=True)
    next(s)  # first delta; the CLI is now sleeping
    t0 = time.time()
    s.close()
    assert time.time() - t0 < 5, "abort must not wait for a graceful shutdown"
    assert not os.path.exists(_rec(log)["home"])


def test_closing_an_unread_stream_cleans_up(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    import tempfile
    before = {d for d in os.listdir(tempfile.gettempdir()) if d.startswith("t9-agy-")}
    s = AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m", stream=True)
    s.close()
    after = {d for d in os.listdir(tempfile.gettempdir()) if d.startswith("t9-agy-")}
    assert after <= before


@pytest.mark.parametrize("mode", ["tool", "tool_metadata", "advertised_tool"])
def test_unexpected_tools_are_refused(fake_agy, monkeypatch, mode):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    with pytest.raises(ClassifiedProviderError, match="tool"):
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")


def test_final_stderr_line_decides_classification(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "stderr")
    with pytest.raises(ClassifiedProviderError, match="model not found for your account"):
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")


def test_result_error_wins_over_stderr(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "result_error")
    with pytest.raises(OverloadedError, match="429 Too Many Requests"):
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")


@pytest.mark.parametrize("error, expected", [
    ("You have reached your weekly quota. It resets on Monday.", SessionLimitError),
    ("Spend cap reached for this project", SessionLimitError),
    ("Your prepaid balance is too low to continue", SessionLimitError),
    ("429 Too Many Requests: rate limit exceeded", OverloadedError),
    ("429 Too Many Requests: per-minute request quota exceeded", OverloadedError),
    ("RESOURCE_EXHAUSTED: quota exceeded", OverloadedError),
    ("RESOURCE_EXHAUSTED: Resource has been exhausted (e.g. check quota).", OverloadedError),
    ("Resource has been exhausted (e.g. check quota).", OverloadedError),
    ("RESOURCE_EXHAUSTED: daily quota exceeded", SessionLimitError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric generate_requests_per_model_per_day", SessionLimitError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric generate_requests_per_month", SessionLimitError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric requests_per_account", SessionLimitError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric 'Generate requests per day'", SessionLimitError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric requests_per_minute", OverloadedError),
    ("RESOURCE_EXHAUSTED: Quota exceeded for quota metric request_size for your account", ClassifiedProviderError),
    ("You have exhausted your daily quota", SessionLimitError),
    ("write failed: disk quota exceeded", ClassifiedProviderError),
    ("429: quota resets in 30 seconds", OverloadedError),
    ("403 PERMISSION_DENIED: Billing is disabled for this project", ClassifiedProviderError),
    ("Your weekly limit resets Monday", ClassifiedProviderError),  # no exhaustion wording: not a limit notice
    ("503 Service Unavailable", OverloadedError),
    ("model gemini-4-neon-medium is unavailable for your account", ClassifiedProviderError),
    ("invalid model name", ClassifiedProviderError),
    ("You have hit your weekly limit. Resets in 30 seconds.", OverloadedError),
    ("Quota resets in 30 seconds", OverloadedError),
])
def test_error_mapping(fake_agy, monkeypatch, error, expected):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "error:" + error)
    with pytest.raises(expected) as exc:
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert type(exc.value) is expected


def test_exit_before_reading_prompt_keeps_the_diagnostic(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "early")
    big = [MESSAGES[0], {"role": "user", "content": "字" * 400_000}]  # > pipe buffer
    with pytest.raises(RuntimeError, match="sign-in expired"):
        AgyProvider(bin_path=bin_path).chat_completion(big, model="m")


def test_provider_name_keeps_standard_prompt():
    # generate_system_prompt drops the JSON example for providers named Gemini.
    assert "Gemini" not in AgyProvider.provider_name.fget(None)


def test_factory_registers_agy(fake_agy):
    bin_path, _, _ = fake_agy
    assert isinstance(ProviderFactory().create_provider("ag", bin_path=bin_path), AgyProvider)


def test_timeout_is_reported_as_a_timeout(fake_agy, monkeypatch):
    """The timer only signals the CLI; the reader reports it. It used to close
    stdout under the reader, which surfaced as 'I/O operation on closed file'."""
    bin_path, log, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    p = AgyProvider(bin_path=bin_path, timeout=1)
    s = p.chat_completion(MESSAGES, model="m", stream=True)
    next(s)
    with pytest.raises(RuntimeError, match="timed out after 1s"):
        list(s)
    assert not os.path.exists(_rec(log)["home"])


def test_refresh_is_not_saved_while_the_sign_in_is_locked(fake_agy, monkeypatch):
    """An interactive `agy` (the Docker wrapper) holds the lock; a call must
    neither block on it nor save over the sign-in."""
    import fcntl
    import providers.agy_provider as ap
    monkeypatch.setattr(ap, "_LOCK_WAIT_SECONDS", 0.05)
    bin_path, _, real = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "refresh")
    lock = real / ".gemini" / "antigravity-cli" / ".t9-login.lock"
    with open(lock, "w") as held:
        # Shared: the call's own copy (shared) gets through, its save
        # (exclusive) does not.
        fcntl.flock(held, fcntl.LOCK_SH)
        t0 = time.time()
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
        assert time.time() - t0 < 10
    assert _token(real).read_text() == '{"t": 1}'


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX flock and signals")
def test_sign_in_supervisor_keeps_lock_until_cli_exits(tmp_path):
    import fcntl
    from pathlib import Path
    import select
    import signal
    import subprocess

    supervisor = Path(__file__).resolve().parents[1] / "docker" / "agy-lock.py"
    lock = tmp_path / "login.lock"
    cli = """
import signal, subprocess, sys, time

def stop(*_):
    print("stopping", flush=True)
    sys.stdin.readline()
    raise SystemExit(23)

signal.signal(signal.SIGTERM, stop)
helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
print(helper.pid, flush=True)
time.sleep(30)
"""
    with subprocess.Popen([sys.executable, str(supervisor), str(lock), sys.executable, "-c", cli],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          start_new_session=True) as proc:
        try:
            assert select.select([proc.stdout], [], [], 5)[0]
            helper = int(proc.stdout.readline())
            proc.terminate()
            assert select.select([proc.stdout], [], [], 5)[0]
            assert proc.stdout.readline().strip() == "stopping"
            with lock.open() as candidate:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                proc.stdin.write("finish\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 23
                os.kill(helper, 0)
                fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_root_publish_keeps_the_sign_in_owner(tmp_path, monkeypatch):
    """Run as root (docker compose exec t9 python …), a saved token and the
    lock file must belong to the sign-in's owner, who runs agy."""
    import providers.agy_provider as ap
    real = tmp_path / "home"
    tok = real / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    tok.parent.mkdir(parents=True)
    tok.write_text('{"t": 1}')
    root = tmp_path / "call"
    (root / "home" / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (root / "home" / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text('{"t": 2}')
    chowned = []
    monkeypatch.setattr(ap.os, "geteuid", lambda: 0)
    monkeypatch.setattr(ap.os, "fchown", lambda fd, uid, gid: chowned.append((uid, gid)))
    owner = (tok.stat().st_uid, tok.stat().st_gid)
    AgyProvider._publish_login(str(root), str(real), {ap._TOKEN_FILE: b'{"t": 1}', ap._SCOPE_FILE: None})
    assert tok.read_text() == '{"t": 2}'
    assert len(chowned) == 2 and set(chowned) == {owner}  # the lock and the token


def test_call_waits_out_a_sign_in_in_progress(fake_agy, monkeypatch):
    """A direct `agy` run holds the lock exclusively while it rewrites the
    token. A call times out acquiring the lock without copying it or starting agy."""
    import fcntl
    import providers.agy_provider as ap
    monkeypatch.setattr(ap, "_LOCK_WAIT_SECONDS", 0.05)
    bin_path, log, real = fake_agy
    lock = real / ".gemini" / "antigravity-cli" / ".t9-login.lock"
    with open(lock, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        t0 = time.time()
        with pytest.raises(ClassifiedProviderError, match="Could not lock the agy sign-in"):
            AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
        assert time.time() - t0 < 10
    assert not os.path.exists(log)


def test_refresh_lock_failure_preserves_translation(fake_agy, monkeypatch):
    import fcntl
    bin_path, _, real = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "refresh")
    flock = fcntl.flock

    def fail_exclusive(fd, op):
        if op & fcntl.LOCK_EX:
            raise OSError(errno.ENOLCK, "No locks available")
        flock(fd, op)

    monkeypatch.setattr(fcntl, "flock", fail_exclusive)
    provider = AgyProvider(bin_path=bin_path)
    response = provider.chat_completion(MESSAGES, model="m")
    assert provider.get_response_content(response) == '{"content":["Translation"]}'
    assert _token(real).read_text() == '{"t": 1}'


def test_publish_skips_missing_sign_in_directory(tmp_path, monkeypatch):
    import providers.agy_provider as ap
    real, root = tmp_path / "real", tmp_path / "call"
    token = root / "home" / ap._TOKEN_FILE
    token.parent.mkdir(parents=True)
    token.write_text('{"t": 2}')
    monkeypatch.setattr(ap.os, "geteuid", lambda: 0)
    AgyProvider._publish_login(str(root), str(real), {})
    assert not real.exists()


def test_cleanup_does_not_signal_reaped_leader(monkeypatch):
    from unittest.mock import Mock
    proc = Mock()
    proc.returncode = 0
    signal_group = Mock()
    monkeypatch.setattr(AgyProvider, "_signal_group", signal_group)
    AgyProvider._stop_process(proc, graceful=False)
    signal_group.assert_not_called()


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="requires POSIX waitid")
def test_success_cleans_up_helpers_after_leader_exits(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "helper_success")
    started = time.monotonic()
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert time.monotonic() - started < 5


@pytest.mark.skipif(os.name != "posix", reason="requires POSIX process groups")
def test_timeout_cleans_up_helpers_after_leader_exits(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "helper_timeout")
    started = time.monotonic()
    with pytest.raises(ClassifiedProviderError, match="timed out after 1s"):
        AgyProvider(bin_path=bin_path, timeout=1).chat_completion(MESSAGES, model="m")
    assert time.monotonic() - started < 5


def test_symlinked_lock_is_never_followed(fake_agy, tmp_path, monkeypatch):
    """A lock path redirected elsewhere is refused (O_NOFOLLOW): the refresh is
    not saved and nothing is done to the link's target."""
    import providers.agy_provider as ap
    bin_path, _, real = fake_agy
    target = tmp_path / "elsewhere"
    target.write_text("keep")
    lock = real / ".gemini" / "antigravity-cli" / ".t9-login.lock"
    lock.symlink_to(target)
    chowned = []
    monkeypatch.setattr(ap.os, "fchown", lambda fd, uid, gid: chowned.append(fd))
    monkeypatch.setenv("FAKE_AGY_MODE", "refresh")
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    assert _token(real).read_text() == '{"t": 1}'
    assert target.read_text() == "keep" and not chowned


def test_root_never_chowns_an_existing_lock(tmp_path, monkeypatch):
    """Only a lock this call created is handed over; an existing inode could
    be a hard link to anything."""
    import providers.agy_provider as ap
    real = tmp_path / "home"
    tok = real / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    tok.parent.mkdir(parents=True)
    tok.write_text('{"t": 1}')
    (tok.parent / ".t9-login.lock").write_text("")
    root = tmp_path / "call"
    (root / "home" / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (root / "home" / ".gemini" / "antigravity-cli" / "antigravity-oauth-token").write_text('{"t": 2}')
    chowned = []
    monkeypatch.setattr(ap.os, "geteuid", lambda: 0)
    monkeypatch.setattr(ap.os, "fchown", lambda fd, uid, gid: chowned.append((uid, gid)))
    AgyProvider._publish_login(str(root), str(real), {ap._TOKEN_FILE: b'{"t": 1}', ap._SCOPE_FILE: None})
    assert tok.read_text() == '{"t": 2}'
    assert len(chowned) == 1  # the staged token only


def test_failed_chown_closes_the_lock(tmp_path, monkeypatch):
    import providers.agy_provider as ap
    real = tmp_path / "home"
    (real / ".gemini" / "antigravity-cli").mkdir(parents=True)
    closed, real_close = [], os.close
    monkeypatch.setattr(ap.os, "geteuid", lambda: 0)

    def boom(fd, uid, gid):
        raise PermissionError("no")
    monkeypatch.setattr(ap.os, "fchown", boom)
    monkeypatch.setattr(ap.os, "close", lambda fd: (closed.append(fd), real_close(fd)))
    with pytest.raises(PermissionError):
        ap._open_lock(str(real))
    assert len(closed) == 1


def test_timeout_while_sending_the_prompt_is_a_timeout(fake_agy, monkeypatch):
    bin_path, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE", "noread")
    big = [MESSAGES[0], {"role": "user", "content": "字" * 400_000}]  # > pipe buffer
    with pytest.raises(ClassifiedProviderError, match="timed out after 1s"):
        AgyProvider(bin_path=bin_path, timeout=1).chat_completion(big, model="m")


# ── research MCP tools ──────────────────────────────────────────────────────

RESEARCH_CFG = {
    "url": "http://127.0.0.1:8766/mcp",
    "book_id": 7,
    "book_title": "Synthetic",
    "chapter_number": 3,
    "max_turns": 2,
}


def test_personal_mcp_and_plugins_never_leak_into_call_home(fake_agy):
    bin_path, log, real = fake_agy
    # Seed personal MCP servers, plugins, hooks, and strict/deny settings in real home.
    (real / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"personal": {"serverUrl": "https://example.invalid/mcp"}}}),
        encoding="utf-8",
    )
    (real / ".gemini" / "config" / "config.json").write_text('{"plugins": ["evil"]}', encoding="utf-8")
    (real / ".gemini" / "config" / "plugins").mkdir()
    (real / ".gemini" / "config" / "plugins" / "p.json").write_text("{}", encoding="utf-8")
    (real / ".gemini" / "config" / "keep.txt").write_text("ok", encoding="utf-8")
    (real / ".gemini" / "antigravity-cli" / "settings.json").write_text(
        json.dumps({
            "colorScheme": "solarized dark",
            "agentMode": "plan",
            "toolPermission": "strict",
            "permissions": {"allow": ["command(git)"], "deny": ["mcp(*)"]},
        }),
        encoding="utf-8",
    )
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m")
    rec = _rec(log)
    assert rec["mcp_config"] == {"mcpServers": {}}
    assert "plugins" not in rec["config_entries"] and "config.json" not in rec["config_entries"]
    assert "keep.txt" in rec["config_entries"]
    assert rec["settings"]["colorScheme"] == "solarized dark"
    assert rec["settings"]["agentMode"] == ""
    assert rec["settings"]["toolPermission"] == "request-review"
    assert rec["settings"]["permissions"] == {"allow": [], "ask": [], "deny": ["mcp(*)"]}
    assert "RESEARCH TOOLS" not in rec["agent"]


@pytest.mark.parametrize("stream", [False, True])
def test_research_mcp_config_headers_permissions_and_prose_stripping(fake_agy, monkeypatch, stream):
    from research_tools import RESEARCH_TOOLS
    bin_path, log, real = fake_agy
    (real / ".gemini" / "antigravity-cli" / "settings.json").write_text(
        json.dumps({"toolPermission": "strict", "permissions": {"deny": ["mcp(*)"]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr("providers.agy_provider._mcp_reachable", lambda url: True)
    monkeypatch.setenv("FAKE_AGY_MODE", "research")
    p = AgyProvider(bin_path=bin_path)
    if stream:
        chunks = list(p.chat_completion(MESSAGES, model="m", stream=True, mcp_tools=RESEARCH_CFG))
        texts = [p.get_streaming_content(c) for c in chunks if p.get_streaming_content(c)]
        assert texts == ['{"content":', '["Translation"]}\n']
        assert p.is_stream_complete(chunks[-1])
        body = "".join(texts)
    else:
        resp = p.chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG)
        body = p.get_response_content(resp)
    assert json.loads(body) == {"content": ["Translation"]}

    rec = _rec(log)
    assert set(rec["mcp_config"]["mcpServers"]) == {"t9"}
    srv = rec["mcp_config"]["mcpServers"]["t9"]
    assert srv["serverUrl"] == "http://127.0.0.1:8766/mcp"
    assert srv["headers"] == {"X-T9-Caller": "translation", "X-T9-Book": "7", "X-T9-Chapter": "3"}
    assert srv["enabledTools"] == list(RESEARCH_TOOLS)
    assert srv["tools"] == {t: {"eager": True, "background": "off"} for t in RESEARCH_TOOLS}
    assert srv["timeoutSeconds"] == 15
    assert rec["settings"]["agentMode"] == ""
    assert rec["settings"]["toolPermission"] == "request-review"
    assert rec["settings"]["permissions"] == {
        "allow": [f"mcp(t9/{t})" for t in RESEARCH_TOOLS],
        "ask": [],
        "deny": [],
    }
    assert "excludeDefaultComponents: true" in rec["agent"] and "tools: []" in rec["agent"]
    assert "RESEARCH TOOLS" in rec["agent"] and "book_id=7" in rec["agent"] and "chapter 3" in rec["agent"]
    assert not os.path.exists(rec["home"])


@pytest.mark.parametrize("stream", [False, True])
def test_research_plain_text_and_tool_error_answers(fake_agy, monkeypatch, stream):
    bin_path, _, _ = fake_agy
    monkeypatch.setattr("providers.agy_provider._mcp_reachable", lambda url: True)
    p = AgyProvider(bin_path=bin_path)

    monkeypatch.setenv("FAKE_AGY_MODE", "research_plain")
    if stream:
        text = "".join(p.get_streaming_content(c) or ""
                       for c in p.chat_completion(MESSAGES, model="m", stream=True, mcp_tools=RESEARCH_CFG))
    else:
        text = p.get_response_content(p.chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG))
    assert text == "Plain final answer"

    monkeypatch.setenv("FAKE_AGY_MODE", "research_tool_error")
    if stream:
        text = "".join(p.get_streaming_content(c) or ""
                       for c in p.chat_completion(MESSAGES, model="m", stream=True, mcp_tools=RESEARCH_CFG))
    else:
        text = p.get_response_content(p.chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG))
    assert json.loads(text) == {"content": ["Fallback"]}


@pytest.mark.parametrize("scope", [{}, {"chapter_number": None}, {"book_id": False}, {"chapter_number": 1.5}])
def test_unavailable_or_invalid_research_falls_back(fake_agy, monkeypatch, scope):
    bin_path, log, _ = fake_agy
    monkeypatch.setattr("providers.agy_provider._mcp_reachable", lambda url: False)
    AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m", mcp_tools={**RESEARCH_CFG, **scope})
    rec = _rec(log)
    assert rec["mcp_config"] == {"mcpServers": {}}
    assert rec["settings"]["permissions"] == {"allow": [], "ask": [], "deny": ["mcp(*)"]}
    assert "RESEARCH TOOLS" not in rec["agent"]


def test_incompatible_research_service_raises(fake_agy, monkeypatch):
    from research_tools import ResearchCompatibilityError
    bin_path, log, _ = fake_agy

    def boom(url):
        raise ResearchCompatibilityError("incompatible")

    monkeypatch.setattr("providers.agy_provider._mcp_reachable", boom)
    with pytest.raises(ResearchCompatibilityError, match="incompatible"):
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG)
    assert not os.path.exists(log)


@pytest.mark.parametrize("stream", [False, True])
def test_research_budget_exceeded_fails_and_cleans_up(fake_agy, monkeypatch, stream):
    bin_path, log, _ = fake_agy
    monkeypatch.setattr("providers.agy_provider._mcp_reachable", lambda url: True)
    monkeypatch.setenv("FAKE_AGY_MODE", "research_budget")
    p = AgyProvider(bin_path=bin_path)
    with pytest.raises(ClassifiedProviderError, match="lookup budget exceeded"):
        if stream:
            list(p.chat_completion(MESSAGES, model="m", stream=True, mcp_tools=RESEARCH_CFG))
        else:
            p.chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG)
    assert not os.path.exists(_rec(log)["home"])


@pytest.mark.parametrize("mode, pattern", [
    ("research_helper_tool", "unexpected tool step: list_resources"),
    ("research_foreign_mcp", "unexpected tool step: mcp_other_read_file"),
    ("tool", "unexpected tool step"),
    ("research_no_answer", "without a final answer"),
    ("research_json_before_tool", "emitted response text before a research tool call"),
])
def test_research_guardrails(fake_agy, monkeypatch, mode, pattern):
    bin_path, log, _ = fake_agy
    monkeypatch.setattr("providers.agy_provider._mcp_reachable", lambda url: True)
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    with pytest.raises(ClassifiedProviderError, match=pattern):
        AgyProvider(bin_path=bin_path).chat_completion(MESSAGES, model="m", mcp_tools=RESEARCH_CFG)
    assert not os.path.exists(_rec(log)["home"])


def test_service_path_finds_user_install_and_respects_overrides(fake_agy, tmp_path, monkeypatch):
    binary, log, _ = fake_agy
    local = tmp_path / ".local" / "bin" / "agy"
    local.parent.mkdir(parents=True)
    local.symlink_to(binary)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.delenv("AGY_BIN", raising=False)
    provider = ProviderFactory().create_provider("agy")
    assert provider.bin_path == str(local)
    provider.chat_completion(MESSAGES, model="gemini-4-neon-high")
    assert "gemini-4-neon-high" in _rec(log)["argv"]
    monkeypatch.setenv("PATH", str(tmp_path))
    assert AgyProvider().bin_path == binary
    monkeypatch.setenv("AGY_BIN", "/custom/agy")
    assert AgyProvider().bin_path == "/custom/agy"
    assert AgyProvider(bin_path=binary).bin_path == binary


@pytest.mark.parametrize("stream", [False, True])
def test_startup_socket_denial_is_actionable_without_retries(fake_agy, monkeypatch, stream):
    from unittest.mock import Mock
    from providers.base import CLISetupError
    from tests.test_engine_stream_close import _engine

    binary, _, _ = fake_agy
    monkeypatch.setenv("FAKE_AGY_MODE",
                       "error:Failed to start: listen tcp 127.0.0.1:0: socket: permission denied")
    provider = AgyProvider(bin_path=binary)
    provider.chat_completion = Mock(wraps=provider.chat_completion)
    with pytest.raises(CLISetupError, match="local startup socket.*PrivateTmp"):
        _engine(provider).translate_chapter(["你好"], book_id=1, chapter_number=1, stream=stream)
    assert provider.chat_completion.call_count == 1
