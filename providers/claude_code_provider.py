"""
Claude Code CLI provider.

Shells out to the local `claude` binary in `-p` (print) mode so that
translation jobs can ride on the user's Claude Code session/auth without
needing a separate API key.

The translation system prompt is delivered via `--system-prompt-file`, which
both passes it to the model as a true system message AND suppresses Claude
Code's default system prompt (CLAUDE.md auto-discovery, working-directory
info, env info, tool definitions, etc.). Tools are disabled with `--tools ""`
since translation never calls them (a caller that passes `web_search=N`,
like backfill_original_urls.py, gets WebSearch/WebFetch and nothing else).
Sessions are not persisted
(`--no-session-persistence`) so they don't show up in `claude --resume`.

Streaming uses `--output-format stream-json --verbose
--include-partial-messages` so the translation engine's progress bar receives
real incremental chunks.
"""
import json
import logging
import os
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from typing import Dict, List, Optional, Any, Union

from .base import (
    resolve_cli,
    ModelProvider,
    StreamingResponse,
    OverloadedError,
    looks_overloaded,
    SessionLimitError,
    looks_session_limited,
)

from research_tools import (MCP_SERVER_NAME, _mcp_reachable, cli_prompt_parts,
                            mcp_tools_section,
                            valid_research_config)

logger = logging.getLogger(__name__)


_DEBUG_LOG_PATH = "/tmp/t9-claude-code-debug.log"


def _drain_stderr(proc: subprocess.Popen, sink: deque) -> threading.Thread:
    """Spawn a daemon thread that keeps the subprocess's stderr pipe drained,
    preventing deadlocks when the CLI emits more than ~64KB to stderr while
    we're blocked reading stdout. The last few KB are kept in `sink` so we
    can include them in error messages.

    When CLAUDE_CODE_DEBUG is set, every line is also appended to
    /tmp/t9-claude-code-debug.log with a timestamp + pid prefix so multiple
    concurrent calls don't interleave incomprehensibly.
    """
    debug = os.environ.get("CLAUDE_CODE_DEBUG")
    debug_fh = None
    if debug:
        try:
            debug_fh = open(_DEBUG_LOG_PATH, "a", encoding="utf-8")
            debug_fh.write(f"\n=== claude pid={proc.pid} starting ===\n")
            debug_fh.flush()
        except Exception:
            debug_fh = None

    def pump():
        import time as _time
        try:
            for line in proc.stderr:
                sink.append(line)
                if debug_fh is not None:
                    try:
                        debug_fh.write(f"[{_time.strftime('%H:%M:%S')} pid={proc.pid}] {line}")
                        debug_fh.flush()
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            if debug_fh is not None:
                try:
                    debug_fh.close()
                except Exception:
                    pass
    t = threading.Thread(target=pump, daemon=True)
    t.start()
    return t


class _Chunk:
    """Internal stream chunk recognized by get_streaming_content / is_stream_complete."""
    __slots__ = ("text", "done")

    def __init__(self, text: Optional[str] = None, done: bool = False):
        self.text = text
        self.done = done


# The CLI loads CLAUDE.md files (from the working directory upwards) and the
# project's auto-memory index into every call. Run from the repo, that was
# ~13.5k tokens of developer notes in front of every chapter — measured
# 2026-12-10: 14,461 input tokens for a trivial call from the repo, 976 from an
# empty directory. Both switches matter: the variables drop the files, and the
# fixed empty directory keeps the CLI's environment block identical from call
# to call, whatever directory the service runs in.
_CALL_ENV_OFF = {
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
}


def _call_env() -> Dict[str, str]:
    return {**os.environ, **_CALL_ENV_OFF}


def _call_cwd() -> Optional[str]:
    """A directory of our own, outside any project, for the CLI to run in; None
    (inherit) when one cannot be had."""
    path = os.path.join(tempfile.gettempdir(), f"t9-claude-cli-{os.getuid()}")
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            return None
    except OSError:
        return None
    return path


class ClaudeCodeProvider(ModelProvider):
    """Provider that invokes the local `claude` CLI in print mode."""

    supports_web_search = True

    # The engine passes `mcp_tools` only to providers that say they take it.
    supports_mcp_tools = True

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, **kwargs):
        super().__init__(api_key or "", base_url, **kwargs)

        self.bin_path = resolve_cli("claude", "CLAUDE_CODE_BIN", "Claude Code", kwargs.get("bin_path"))
        self.timeout = kwargs.get("timeout", 1800)

    def _split_messages(self, messages: List[Dict[str, Any]]) -> tuple:
        """Split messages into (system_prompt, user_prompt) strings."""
        sys_parts, user_parts = [], []
        for msg in messages:
            content = msg.get("content", "")
            if isinstance(content, list):
                content = "\n".join(
                    item.get("text", "") for item in content
                    if item.get("type") == "text"
                )
            if msg.get("role") == "system":
                sys_parts.append(content)
            else:
                user_parts.append(content)
        return "\n\n".join(sys_parts), "\n\n".join(user_parts)

    def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        temperature: float = 1.0,
        top_p: float = 1.0,
        max_tokens: int = 8192,
        response_format: Optional[Dict[str, str]] = None,
        stream: bool = False,
        thinking_effort: Optional[str] = None,  # absorbed; see base (no-op here)
        **kwargs,
    ) -> Union[Dict[str, Any], StreamingResponse]:
        json_mode = bool(response_format and response_format.get("type") == "json_object")
        mcp_tools = kwargs.pop("mcp_tools", None)
        # Opt-in web research (backfill_original_urls.py): the CLI's own
        # WebSearch/WebFetch, nothing else. Translation never passes it.
        web_search = kwargs.pop("web_search", None)
        if web_search and stream:
            raise ValueError("claude CLI: web_search is only supported with stream=False")
        if mcp_tools and (not valid_research_config(mcp_tools)
                          or not _mcp_reachable(mcp_tools.get("url", ""))):
            logger.warning("claude CLI: MCP server %s unreachable — translating without tools",
                           mcp_tools.get("url"))
            mcp_tools = None

        system_prompt, user_prompt = self._split_messages(messages)
        # Only the part that is the same for every chapter of the book stays in
        # the system prompt; the per-chapter tail travels in the user message
        # so the system prompt is read from the prompt cache.
        system_prompt, user_prompt = cli_prompt_parts(system_prompt, user_prompt, mcp_tools)
        if json_mode:
            user_prompt += (
                "\n\nIMPORTANT: You must respond with valid JSON only. "
                "Do not include any text before or after the JSON object. "
                "Do not wrap the JSON in markdown code fences."
            )

        # Translation is a straightforward task — extended thinking would
        # burn minutes of latency for no quality gain, and our streaming
        # only forwards text_delta events (not thinking_delta), so a
        # high-effort run looks like an indefinite hang to the user.
        # Honors CLAUDE_CODE_EFFORT to override (low|medium|high|xhigh|max).
        effort = os.environ.get("CLAUDE_CODE_EFFORT", "medium")

        cmd = [
            self.bin_path, "-p",
            "--model", model,
            "--no-session-persistence",
            "--tools", "WebSearch,WebFetch" if web_search else "",
            "--effort", effort,
            # Disable MCP entirely. `--tools ""` blocks built-in tools but
            # not MCP servers — without this the CLI loads every MCP server
            # registered in the user's claude.ai account (Gmail, Calendar,
            # Drive, etc.) on every call, slowing startup and exposing the
            # translation to unrelated tools in the session init payload.
            "--strict-mcp-config",
            "--mcp-config", self._mcp_config(mcp_tools),
        ]
        allowed, max_turns = [], 0
        if mcp_tools:
            # --tools "" keeps the built-ins off; the t9 server's tools are
            # allowed wholesale (it is read-only), and the turn cap bounds how
            # many lookups one chunk can make.
            allowed.append(f"mcp__{MCP_SERVER_NAME}")
            max_turns += int(mcp_tools.get("max_turns") or 8)
        if web_search:
            # A search and a fetch of what it found per allowed search, plus
            # the answer turn.
            allowed += ["WebSearch", "WebFetch"]
            max_turns += 2 * int(web_search) + 2
        if allowed:
            cmd += ["--allowedTools", ",".join(allowed), "--max-turns", str(max_turns)]
        if os.environ.get("CLAUDE_CODE_DEBUG"):
            # --debug writes to its own log destination, not stderr; use
            # --debug-file so we actually capture the output.
            cmd += ["--debug-file", "/tmp/t9-claude-code-debug.log"]

        sys_path = None
        if system_prompt:
            fd, sys_path = tempfile.mkstemp(suffix=".txt", prefix="t9-cc-sys-", text=True)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(system_prompt)
            except Exception:
                os.unlink(sys_path)
                raise
            cmd += ["--system-prompt-file", sys_path]

        logger.info(
            "claude CLI call: model=%s stream=%s json_mode=%s sys_chars=%d user_chars=%d timeout=%ss mcp=%s web=%s",
            model, stream, json_mode, len(system_prompt), len(user_prompt), self.timeout,
            "on" if mcp_tools else "off", web_search or "off",
        )

        self._sweep_orphan_session_files()

        handed_off = False  # sys_path ownership passed to the stream iterator
        try:
            if stream:
                cmd += [
                    "--output-format", "stream-json",
                    "--verbose",
                    "--include-partial-messages",
                ]
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    start_new_session=os.name == "posix",
                    cwd=_call_cwd(),
                    env=_call_env(),
                )
                # Drain stderr in a thread to prevent pipe-buffer deadlock.
                # `--verbose` (required by stream-json) can emit substantial
                # logs; if we never read them, claude blocks on the stderr
                # write while we're blocked reading stdout.
                stderr_buf: deque = deque(maxlen=200)
                stderr_thread = _drain_stderr(proc, stderr_buf)
                try:
                    proc.stdin.write(user_prompt)
                    proc.stdin.close()
                except Exception as e:
                    self._signal_stream_process(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        if pipe:
                            try:
                                pipe.close()
                            except Exception:
                                pass
                    self._unlink(sys_path)
                    raise RuntimeError(f"claude CLI stdin closed unexpectedly: {e}")
                # Ownership of sys_path passes to the iterator's finally block.
                handed_off = True
                usage_out: Dict[str, int] = {}
                cc_stream = StreamingResponse(self._stream_iter(proc, sys_path, stderr_buf,
                                                                tools=bool(mcp_tools),
                                                                stderr_thread=stderr_thread,
                                                                close_pipes=True,
                                                                usage_out=usage_out))
                cc_stream.usage = usage_out
                return cc_stream

            # JSON output wraps the answer with the call's token usage.
            cmd += ["--output-format", "json"]
            try:
                try:
                    result = subprocess.run(
                        cmd,
                        input=user_prompt,
                        capture_output=True,
                        text=True,
                        timeout=self.timeout,
                        cwd=_call_cwd(),
                        env=_call_env(),
                    )
                except subprocess.TimeoutExpired as e:
                    captured = (e.stderr or b"").decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
                    raise RuntimeError(
                        f"claude CLI timed out after {self.timeout}s. "
                        f"Last stderr: {captured.strip()[-2000:] or '(empty)'}"
                    )
            finally:
                self._unlink(sys_path)

            # With --output-format json a notice arrives wrapped in the result
            # object, which the strict checks below refuse (it starts with
            # "{"): unwrap it first. An error result is judged on its text the
            # way the streaming path judges its result event.
            content, usage, is_error = self._parse_json_result(result.stdout)
            if is_error:
                if looks_session_limited(content, strict=False):
                    raise SessionLimitError(content.strip()[:300], reset_text=content)
                if looks_overloaded(content, strict=False):
                    raise OverloadedError(content.strip()[:200])
                raise RuntimeError(f"claude CLI error: {content.strip()[:2000] or 'unknown error'}")

            # A usage-limit notice (session or weekly) can arrive on stdout
            # (typically exit 0) or stderr; surface it as a SessionLimitError
            # so the engine pauses until the reset time rather than failing
            # the chunk.
            if looks_session_limited(content) or looks_session_limited(result.stderr):
                notice = content.strip() or result.stderr.strip()
                raise SessionLimitError(notice[:300], reset_text=notice)

            if result.returncode != 0:
                stderr_tail = result.stderr.strip()[-2000:]
                # A 529 may exit non-zero with the notice on stderr (or stdout).
                if looks_overloaded(result.stderr, strict=False) or looks_overloaded(result.stdout, strict=False):
                    raise OverloadedError(stderr_tail or result.stdout.strip()[:200] or "529 Overloaded")
                # An empty stderr says nothing: name the result's subtype
                # (error_max_turns, …) or show the end of stdout instead.
                detail = stderr_tail
                if not detail:
                    try:
                        parsed = json.loads(result.stdout)
                        detail = f"{parsed.get('subtype')}: {str(parsed.get('result') or '')[:300]}"
                    except (ValueError, AttributeError):
                        detail = result.stdout.strip()[-500:]
                raise RuntimeError(
                    f"claude CLI failed (exit {result.returncode}): {detail}"
                )
            # When the API is saturated the CLI prints "API Error: 529
            # Overloaded" to stdout and exits 0; surface it as a retryable
            # overload rather than letting it fail downstream JSON parsing.
            if looks_overloaded(content):
                raise OverloadedError(content.strip()[:200])
            if json_mode:
                content = self._strip_markdown_fences(content)
            self._schedule_orphan_cleanup()
            return self._wrap_response(content, model, usage)
        except Exception:
            # If anything blew up before we handed sys_path to the iterator,
            # clean up — including a Popen that failed to start in stream mode
            # (which previously leaked the system-prompt tmpfile).
            if not handed_off:
                self._unlink(sys_path)
            raise

    @staticmethod
    def _mcp_config(mcp_tools: Optional[Dict[str, Any]]) -> str:
        """--mcp-config JSON: no servers at all, or just the read-only t9 one.

        The X-T9-* headers land in the server's usage log, so each lookup
        records the book and chapter it was made for.
        """
        if not mcp_tools:
            return '{"mcpServers":{}}'
        headers = {"X-T9-Caller": "translation"}
        if mcp_tools.get("book_id") is not None:
            headers["X-T9-Book"] = str(mcp_tools["book_id"])
        if mcp_tools.get("chapter_number") is not None:
            headers["X-T9-Chapter"] = str(mcp_tools["chapter_number"])
        return json.dumps({"mcpServers": {MCP_SERVER_NAME: {
            "type": "http", "url": mcp_tools["url"], "headers": headers}}})

    def _stream_iter(self, proc: subprocess.Popen, sys_path: Optional[str],
                     stderr_buf: Optional[deque] = None, tools: bool = False,
                     stderr_thread=None, close_pipes: bool = False,
                     usage_out: Optional[Dict[str, int]] = None):
        got_partial = False
        got_result = False
        timed_out = threading.Event()
        timer = None
        if self.timeout and self.timeout > 0:
            def _on_timeout():
                timed_out.set()
                if proc.poll() is None:
                    self._signal_stream_process(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
            timer = threading.Timer(self.timeout, _on_timeout)
            timer.daemon = True
            timer.start()
        # With tools a call spans several assistant messages, and one that ends
        # in a tool call may open with prose ("Let me check the glossary") that
        # must not reach the JSON. So in tools mode a message's text is held
        # until it is known to be the answer: it opens with "{" or a fence, or
        # the message ends without calling a tool. A message that turns out to
        # be a tool call has its held text dropped.
        held: List[str] = []
        live = not tools
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                etype = event.get("type")

                if etype == "stream_event":
                    inner = event.get("event", {})
                    itype = inner.get("type")
                    if tools and itype == "message_start":
                        held, live = [], False
                    elif tools and itype == "content_block_start" and \
                            (inner.get("content_block") or {}).get("type") == "tool_use":
                        held, live = [], False
                    elif tools and itype == "message_delta":
                        stop = (inner.get("delta") or {}).get("stop_reason")
                        if stop == "tool_use":
                            held = []
                        elif held:
                            got_partial = True
                            yield _Chunk(text="".join(held))
                            held, live = [], True
                    elif itype == "content_block_delta":
                        delta = inner.get("delta", {})
                        if delta.get("type") == "text_delta":
                            text = delta.get("text")
                            if text and live:
                                got_partial = True
                                yield _Chunk(text=text)
                            elif text:
                                held.append(text)
                                head = "".join(held).lstrip()
                                if head.startswith(("{", "`")) or len(head) > 4000:
                                    got_partial = True
                                    yield _Chunk(text="".join(held))
                                    held, live = [], True
                elif etype == "assistant" and not got_partial:
                    msg = event.get("message", {})
                    blocks = msg.get("content", [])
                    if tools and isinstance(blocks, list) and any(
                            b.get("type") == "tool_use" for b in blocks):
                        continue  # a lookup turn, not the answer
                    if isinstance(blocks, list):
                        text = "".join(
                            b.get("text", "") for b in blocks
                            if b.get("type") == "text"
                        )
                        if text:
                            # A session-limit notice also arrives as a single
                            # non-streamed assistant message; pause on it rather
                            # than emitting it as translated text.
                            if looks_session_limited(text):
                                self._unlink(sys_path)
                                sys_path = None
                                raise SessionLimitError(text.strip()[:300], reset_text=text)
                            # A 529 arrives as a single non-streamed assistant
                            # message ("API Error: 529 Overloaded"); surface it
                            # as a retryable overload, not as response text.
                            if looks_overloaded(text):
                                self._unlink(sys_path)
                                sys_path = None
                                raise OverloadedError(text.strip()[:200])
                            yield _Chunk(text=text)
                elif etype == "result":
                    got_result = True
                    if held:  # tools mode: the answer's tail was still held
                        got_partial = True
                        yield _Chunk(text="".join(held))
                        held = []
                    # The CLI is done with the system-prompt file by now;
                    # unlink eagerly because the consumer typically breaks out
                    # of the loop on `done=True`, which would leave this
                    # generator suspended and its `finally` unrun until GC.
                    self._unlink(sys_path)
                    sys_path = None
                    result_text = event.get("result", "")
                    # The result event carries the whole call's usage, summed
                    # over every turn (MCP lookup turns included). Fill it in
                    # before yielding done: the consumer stops reading there.
                    if usage_out is not None:
                        usage_out.update(self._usage_dict(event.get("usage")))
                    if event.get("is_error"):
                        if looks_session_limited(result_text, strict=False):
                            raise SessionLimitError(str(result_text).strip()[:300], reset_text=str(result_text))
                        if looks_overloaded(result_text, strict=False):
                            raise OverloadedError(str(result_text).strip()[:200])
                        raise RuntimeError(f"claude CLI error: {str(result_text).strip()[:2000] or 'unknown error'}")
                    yield _Chunk(done=True)
                    break
        except BaseException:
            if not got_result and proc.returncode is None:
                # Kill the whole group before waiting can reap its leader.
                self._signal_stream_process(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
            raise
        finally:
            if timer is not None:
                timer.cancel()
            try:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._signal_stream_process(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if close_pipes:
                    for pipe in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                        if pipe:
                            try:
                                pipe.close()
                            except Exception:
                                pass
                if stderr_thread is not None:
                    try:
                        stderr_thread.join(timeout=1)
                    except Exception:
                        pass
                self._unlink(sys_path)
                self._schedule_orphan_cleanup()

        if timed_out.is_set():
            stderr = "".join(stderr_buf) if stderr_buf else ""
            raise RuntimeError(
                f"claude CLI timed out after {self.timeout}s. "
                f"Last stderr: {stderr.strip()[-2000:] or '(empty)'}"
            )

        if proc.returncode not in (0, None):
            stderr = "".join(stderr_buf) if stderr_buf else ""
            if looks_session_limited(stderr, strict=False):
                raise SessionLimitError(stderr.strip()[-300:], reset_text=stderr)
            if looks_overloaded(stderr, strict=False):
                raise OverloadedError(stderr.strip()[-200:] or "529 Overloaded")
            raise RuntimeError(
                f"claude CLI failed (exit {proc.returncode}): {stderr.strip()[-2000:]}"
            )

    @staticmethod
    def _signal_stream_process(proc: subprocess.Popen, sig: int) -> None:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, sig)
            else:
                proc.kill()
        except ProcessLookupError:
            pass

    @staticmethod
    def _unlink(path: Optional[str]) -> None:
        if not path:
            return
        try:
            os.unlink(path)
        except OSError:
            pass

    @staticmethod
    def _sweep_orphan_session_files() -> None:
        """Delete ai-title-only session files Claude Code writes as a
        background side effect of each --print call.

        Even with --no-session-persistence, the CLI fires off a background
        title-generation prompt whose result is written to
        ~/.claude/projects/<encoded-cwd>/<uuid>.jsonl as a single ai-title
        line. They have no resume value but accumulate by the thousand and
        push real conversations out of `claude --resume`.

        Safety: only deletes files whose every line is an ai-title event,
        are <1KB, and haven't been modified in the last 30s (so an
        interactive session that just happens to have written its first
        line isn't caught).
        """
        if os.environ.get("CLAUDE_CODE_KEEP_SESSIONS"):
            return
        cwd = os.path.realpath(_call_cwd() or os.getcwd())
        encoded = "-" + cwd.lstrip("/").replace("/", "-")
        proj_dir = os.path.expanduser(f"~/.claude/projects/{encoded}")
        if not os.path.isdir(proj_dir):
            return
        cutoff = __import__("time").time() - 30
        try:
            entries = list(os.scandir(proj_dir))
        except OSError:
            return
        for entry in entries:
            if not entry.name.endswith(".jsonl"):
                continue
            try:
                st = entry.stat()
                if st.st_size > 1024 or st.st_mtime > cutoff:
                    continue
                with open(entry.path, "r", encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                continue
            saw_line = False
            only_titles = True
            for line in content.split("\n"):
                line = line.strip()
                if not line:
                    continue
                saw_line = True
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    only_titles = False
                    break
                if obj.get("type") != "ai-title":
                    only_titles = False
                    break
            if saw_line and only_titles:
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass

    def _schedule_orphan_cleanup(self) -> None:
        """Sweep ~35s after a call completes (gives Claude Code's background
        title-generation enough time to write its file plus the 30s mtime
        cutoff used by the sweep itself)."""
        if os.environ.get("CLAUDE_CODE_KEEP_SESSIONS"):
            return
        t = threading.Timer(35.0, self._sweep_orphan_session_files)
        t.daemon = True
        t.start()

    @staticmethod
    def _usage_dict(usage: Any) -> Dict[str, int]:
        """OpenAI-shaped usage from the CLI's result event. As with the
        Anthropic API, `input_tokens` is only the uncached remainder, so
        prompt_tokens adds the cache reads and writes back in. Output tokens
        include thinking. Empty when the event carries no usage."""
        if not isinstance(usage, dict):
            return {}

        def n(key):
            try:
                return int(usage.get(key) or 0)
            except (TypeError, ValueError):
                return 0

        cache_read = n("cache_read_input_tokens")
        cache_write = n("cache_creation_input_tokens")
        prompt = n("input_tokens") + cache_read + cache_write
        completion = n("output_tokens")
        if not (prompt or completion):
            return {}
        out = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "cached_tokens": cache_read,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        }
        # Only when reported: an absent key logs NULL ("not reported"), not 0.
        details = usage.get("output_tokens_details")
        if isinstance(details, dict) and details.get("thinking_tokens") is not None:
            try:
                out["thinking_tokens"] = int(details["thinking_tokens"])
            except (TypeError, ValueError):
                pass
        return out

    @classmethod
    def _parse_json_result(cls, stdout: str) -> tuple:
        """``(text, usage, is_error)`` from `--output-format json`. Anything
        that is not the result object (a bare notice the CLI printed instead)
        is returned as text with no usage and no error flag, so the caller's
        notice checks still see it."""
        try:
            data = json.loads(stdout)
        except (TypeError, ValueError):
            return stdout, {}, False
        if not isinstance(data, dict) or "result" not in data:
            return stdout, {}, False
        return (str(data.get("result") or ""), cls._usage_dict(data.get("usage")),
                bool(data.get("is_error")))

    def _wrap_response(self, content: str, model: str,
                       usage: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
        return {
            "choices": [
                {
                    "message": {"content": content, "role": "assistant"},
                    "finish_reason": "stop",
                }
            ],
            "usage": usage or {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
            "model": model,
        }

    def get_response_content(self, response: Dict[str, Any]) -> str:
        return response["choices"][0]["message"]["content"]

    def get_streaming_content(self, chunk: Any) -> Optional[str]:
        if isinstance(chunk, _Chunk):
            return chunk.text
        return None

    def is_stream_complete(self, chunk: Any) -> bool:
        return isinstance(chunk, _Chunk) and chunk.done

    @property
    def provider_name(self) -> str:
        return "Claude Code CLI"

    @property
    def supported_features(self) -> List[str]:
        return ["streaming", "system_messages", "json_mode_via_prompt"]
