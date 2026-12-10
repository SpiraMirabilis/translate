"""claudecode reports real token usage: the CLI's result event carries the
call's usage (summed over every turn), and the stream exposes it as
OpenAI-shaped `usage` for the engine to log in api_calls."""
import json
import types

import pytest

import providers.claude_code_provider as mod
from providers.base import OverloadedError, SessionLimitError, StreamingResponse
from providers.claude_code_provider import ClaudeCodeProvider


class _Proc:
    def __init__(self, events):
        self.stdout = [json.dumps(e) + "\n" for e in events]
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def _text(t):
    return {"type": "stream_event", "event": {
        "type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}}


# Shape captured from a real `claude -p --output-format stream-json` run.
RESULT_USAGE = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 16741,
    "cache_read_input_tokens": 11980,
    "output_tokens": 46,
    "output_tokens_details": {"thinking_tokens": 42},
    "service_tier": "standard",
}


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_KEEP_SESSIONS", "1")
    return ClaudeCodeProvider(bin_path="/bin/true")


def _stream(provider, events):
    usage_out = {}
    stream = StreamingResponse(provider._stream_iter(_Proc(events), None, usage_out=usage_out))
    stream.usage = usage_out
    return stream


def test_result_usage_reaches_the_stream_before_done(provider):
    stream = _stream(provider, [
        _text('{"content": ["x"]}'),
        {"type": "result", "result": "", "is_error": False, "usage": RESULT_USAGE},
    ])
    for chunk in stream:
        if provider.is_stream_complete(chunk):
            break  # the engine stops reading here
    assert stream.usage == {
        "prompt_tokens": 2 + 16741 + 11980,
        "completion_tokens": 46,
        "total_tokens": 2 + 16741 + 11980 + 46,
        "thinking_tokens": 42,
        "cached_tokens": 11980,
        "cache_read_input_tokens": 11980,
        "cache_creation_input_tokens": 16741,
        "thinking_tokens": 42,
    }


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": 0, "output_tokens": 0}, "junk"])
def test_missing_usage_leaves_the_stream_empty(provider, usage):
    """No usage → empty dict, so the engine falls back to its estimate."""
    event = {"type": "result", "result": "", "is_error": False}
    if usage is not None:
        event["usage"] = usage
    stream = _stream(provider, [_text("hi"), event])
    list(stream)
    assert stream.usage == {}


def test_usage_dict_tolerates_bad_values():
    got = ClaudeCodeProvider._usage_dict({"input_tokens": "x", "output_tokens": "7"})
    assert got["prompt_tokens"] == 0 and got["completion_tokens"] == 7 and got["total_tokens"] == 7


def test_thinking_tokens_absent_when_not_reported():
    """No output_tokens_details → no key, so api_calls logs NULL, not 0."""
    got = ClaudeCodeProvider._usage_dict({"input_tokens": 5, "output_tokens": 7})
    assert "thinking_tokens" not in got


# --- non-streamed path: `--output-format json` -------------------------------

@pytest.fixture
def run_returns(provider, monkeypatch):
    """Make the non-streamed call see a given stdout/returncode."""
    monkeypatch.delenv("CLAUDE_CODE_DEBUG", raising=False)

    def set_(stdout, returncode=0, stderr=""):
        monkeypatch.setattr(mod.subprocess, "run", lambda cmd, **kw: types.SimpleNamespace(
            returncode=returncode, stdout=stdout, stderr=stderr))
    return set_


def _call(provider):
    return provider.chat_completion(
        messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        model="m", stream=False)


def _result(text, is_error=False, usage=None):
    out = {"type": "result", "result": text, "is_error": is_error}
    if usage is not None:
        out["usage"] = usage
    return json.dumps(out)


def test_non_stream_returns_text_and_usage(provider, run_returns):
    run_returns(_result("translated", usage=RESULT_USAGE))
    resp = _call(provider)
    assert provider.get_response_content(resp) == "translated"
    assert resp["usage"]["total_tokens"] == 2 + 16741 + 11980 + 46
    assert resp["usage"]["thinking_tokens"] == 42


def test_non_stream_without_usage_reports_zeroes(provider, run_returns):
    run_returns(_result("translated"))
    assert _call(provider)["usage"]["total_tokens"] == 0


NOTICE = "You've hit your session limit · resets 3:45pm (UTC)"


@pytest.mark.parametrize("returncode", [0, 1])
def test_non_stream_wrapped_session_limit_pauses(provider, run_returns, returncode):
    """The notice inside the JSON result must still raise SessionLimitError,
    not a plain failure (the raw stdout starts with "{" and the strict check
    refuses it)."""
    run_returns(_result(NOTICE, is_error=True), returncode=returncode)
    with pytest.raises(SessionLimitError):
        _call(provider)


def test_non_stream_wrapped_session_limit_without_error_flag(provider, run_returns):
    run_returns(_result(NOTICE))
    with pytest.raises(SessionLimitError):
        _call(provider)


def test_non_stream_error_result_is_not_returned_as_text(provider, run_returns):
    run_returns(_result("API Error: 529 Overloaded", is_error=True))
    with pytest.raises(OverloadedError):
        _call(provider)
    run_returns(_result("something broke", is_error=True))
    with pytest.raises(RuntimeError, match="something broke"):
        _call(provider)


def test_non_stream_bare_notice_still_detected(provider, run_returns):
    """If the CLI prints a bare notice instead of JSON, nothing changes."""
    run_returns(NOTICE)
    with pytest.raises(SessionLimitError):
        _call(provider)
