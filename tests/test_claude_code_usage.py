"""claudecode reports real token usage: the CLI's result event carries the
call's usage (summed over every turn), and the stream exposes it as
OpenAI-shaped `usage` for the engine to log in api_calls."""
import json

import pytest

from providers.base import StreamingResponse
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
        "cached_tokens": 11980,
        "cache_read_input_tokens": 11980,
        "cache_creation_input_tokens": 16741,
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

