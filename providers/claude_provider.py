"""
Claude provider implementation using the Anthropic API.

This provider supports Claude models (Claude 3.5 Sonnet, Claude 3 Opus, etc.)
through the official Anthropic API.
"""
from typing import Dict, List, Optional, Any, Union
from .effort import split_effort
from .base import ModelProvider, StreamingResponse, OverloadedError
from prompt_contract import DYNAMIC_SECTION_BOUNDARY

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False


# Models that reject the `temperature` parameter outright (e.g. claude-opus-4-8).
# Populated lazily the first time the API rejects it, so subsequent calls in the
# same process skip sending temperature and avoid a wasted round-trip.
_MODELS_REJECTING_TEMPERATURE = set()

# Models that don't accept adaptive thinking + output_config.effort (i.e.
# predate that API). Same lazy-memoization pattern as above.
_MODELS_REJECTING_EFFORT = set()


class _ClaudeStream(StreamingResponse):
    """StreamingResponse wrapper that captures token & cache usage from
    Anthropic SSE events (message_start and message_delta)."""

    def __next__(self):
        chunk = super().__next__()
        ctype = getattr(chunk, "type", None)
        if ctype == "message_start":
            msg = getattr(chunk, "message", None)
            usage = getattr(msg, "usage", None)
            if usage:
                u = ClaudeProvider._usage_dict(usage)
                u["cached_tokens"] = u.get("cache_read_input_tokens", 0)
                self.usage.update(u)
        elif ctype == "message_delta":
            delta = getattr(chunk, "delta", None)
            stop_reason = getattr(delta, "stop_reason", None)
            if stop_reason:
                self.finish_reason = "stop" if stop_reason == "end_turn" else stop_reason
            usage = getattr(chunk, "usage", None)
            if usage:
                out_tok = getattr(usage, "output_tokens", 0) or 0
                if out_tok:
                    self.usage["completion_tokens"] = out_tok
                    self.usage["total_tokens"] = self.usage.get("prompt_tokens", 0) + out_tok
        return chunk


class ClaudeProvider(ModelProvider):

    supports_web_search = True
    """
    Provider for Anthropic Claude models.
    
    Supports:
    - Claude 3.5 Sonnet
    - Claude 3 Opus  
    - Claude 3 Haiku
    - Other Claude models as they become available
    
    Note: Requires 'anthropic' package to be installed.
    """
    
    def __init__(self, api_key: str, base_url: Optional[str] = None, **kwargs):
        """
        Initialize Claude provider.

        Args:
            api_key: Anthropic API key
            base_url: Not used for Claude, kept for interface compatibility
            **kwargs: Additional configuration
                     Supports max_output_tokens for configuring output token limit
        """
        if not ANTHROPIC_AVAILABLE:
            raise ImportError(
                "anthropic package is required for Claude provider. "
                "Install with: pip install anthropic"
            )

        super().__init__(api_key, base_url, **kwargs)

        # Store provider-specific configuration
        self.max_output_tokens = kwargs.get('max_output_tokens') or 8192

        import httpx
        self.client = anthropic.Anthropic(
            api_key=api_key,
            timeout=httpx.Timeout(
                connect=self.connect_timeout_seconds,
                read=self.request_timeout_seconds,
                write=60.0,
                pool=30.0,
            ),
            max_retries=self.max_retries,
        )
    
    def chat_completion(
        self,
        messages: List[Dict[str, Any]], 
        model: str,
        temperature: float = 1.0,
        top_p: float = 1.0,
        max_tokens: Optional[int] = None,
        response_format: Optional[Dict[str, str]] = None,
        stream: bool = False,
        thinking_effort: Optional[str] = None,
        **kwargs
    ) -> Union[Dict[str, Any], StreamingResponse]:
        """
        Perform Claude chat completion.
        
        Note: Claude API has some differences from OpenAI:
        - System messages are handled separately
        - JSON mode is implemented via prompt instructions
        - Different parameter names and ranges
        """
        model, selected = split_effort("anthropic", model)
        thinking_effort = selected or thinking_effort
        # Convert OpenAI-style messages to Claude format
        system_message = None
        claude_messages = []
        
        for msg in messages:
            if msg["role"] == "system":
                # Claude handles system messages separately
                if isinstance(msg["content"], list):
                    # Extract text from content list
                    system_message = "\n".join([
                        item["text"] for item in msg["content"] 
                        if item.get("type") == "text"
                    ])
                else:
                    system_message = msg["content"]
            else:
                # Convert content format if needed
                if isinstance(msg["content"], list):
                    content = "\n".join([
                        item["text"] for item in msg["content"]
                        if item.get("type") == "text"
                    ])
                else:
                    content = msg["content"]
                
                claude_messages.append({
                    "role": msg["role"],
                    "content": content
                })
        
        # Handle JSON mode via prompt instruction.
        # Note: prefilling (trailing assistant message) is not supported on newer models.
        # Instead we instruct the model and strip any markdown fences from the response.
        json_mode = response_format and response_format.get("type") == "json_object"
        if json_mode:
            json_instruction = (
                "\n\nIMPORTANT: You must respond with valid JSON only. "
                "Do not include any text before or after the JSON object. "
                "Do not wrap the JSON in markdown code fences."
            )
            if claude_messages:
                claude_messages[-1]["content"] += json_instruction
        
        # Prepare Claude-specific parameters
        # Note: Anthropic API rejects requests with both temperature and top_p set.
        # Use temperature as the primary sampling parameter; only fall back to top_p
        # if the caller explicitly omits temperature (leaves it at default 1.0 sentinel).
        request_params = {
            "model": model,
            "messages": claude_messages,
            "max_tokens": self.max_output_tokens if max_tokens is None else min(max_tokens, self.max_output_tokens),
            "stream": stream,
            # Automatic prompt caching: the API places the breakpoint on the
            # last cacheable block, so the system prompt (book prompt + glossary)
            # and any shared prefix are read back at ~0.1x on the next chunk.
            "cache_control": {"type": "ephemeral"},
        }
        # Opus 5.6 always thinks adaptively, including at default effort.
        allow_temperature = model != "claude-opus-5-6" and model not in _MODELS_REJECTING_TEMPERATURE
        if allow_temperature:
            request_params["temperature"] = temperature

        if system_message:
            # Translation prompts place all static book instructions before the
            # per-chapter PRE-TRANSLATED ENTITIES suffix. Putting an explicit
            # cache breakpoint on the static prefix lets Anthropic reuse it at
            # ~0.1x across consecutive chapters even though the dynamic suffix
            # changes every chapter.
            cache_boundary = DYNAMIC_SECTION_BOUNDARY
            if cache_boundary in system_message:
                static_part, dynamic_tail = system_message.split(cache_boundary, 1)
                if static_part.strip():
                    request_params["system"] = [
                        {
                            "type": "text",
                            "text": static_part,
                            "cache_control": {"type": "ephemeral"},
                        },
                        {
                            "type": "text",
                            "text": cache_boundary.lstrip("\n") + dynamic_tail,
                        },
                    ]
                else:
                    request_params["system"] = system_message
            else:
                request_params["system"] = system_message

        # Reasoning-effort control. Models that reason by default
        # (claude-sonnet-5) otherwise spend the entire max_tokens budget
        # thinking and return zero text on large inputs; "low" bounds it.
        # The adaptive-thinking + output_config.effort shape is only accepted
        # by newer models. Adaptive thinking also requires temperature to be
        # unset (the API rejects any explicit temperature, including 0), so we
        # drop it here and restore it in the fallback if effort is unsupported.
        effort_active = bool(thinking_effort) and model not in _MODELS_REJECTING_EFFORT
        if selected or effort_active:
            request_params["thinking"] = {"type": "adaptive"}
            request_params["output_config"] = {"effort": thinking_effort}
            request_params.pop("temperature", None)

        # Opt-in web research (backfill_original_urls.py): the server-side
        # web search tool, at most `web_search` searches. Translation never
        # passes it.
        web_search = kwargs.pop("web_search", None)
        if web_search:
            if stream:
                raise ValueError("Claude: web_search is only supported with stream=False")
            request_params["tools"] = [{"type": "web_search_20260318", "name": "web_search",
                                        "max_uses": int(web_search)}]

        # Add any additional parameters
        request_params.update(kwargs)

        # Attempt the call, progressively dropping parameters the model rejects
        # (memoized per process so later calls skip the wasted round-trip). Effort
        # is best-effort: if the model doesn't support adaptive thinking, drop it
        # and restore the caller's temperature rather than failing.
        while True:
            try:
                response = self.client.messages.create(**request_params)
                break
            except anthropic.BadRequestError as e:
                msg = str(e).lower()
                # Only treat this as an effort rejection when the error actually
                # implicates the effort params — an unrelated 400 (bad content,
                # too many tokens, …) must not memoize the model as
                # effort-rejecting and silently downgrade every later call.
                if not selected and "output_config" in request_params and (
                        "output_config" in msg or "thinking" in msg or "effort" in msg):
                    _MODELS_REJECTING_EFFORT.add(model)
                    request_params.pop("output_config", None)
                    request_params.pop("thinking", None)
                    if allow_temperature:
                        request_params["temperature"] = temperature
                    continue
                # Some newer models (e.g. claude-opus-4-8) reject `temperature`
                # entirely ("temperature is deprecated for this model").
                if "temperature" in msg and "temperature" in request_params:
                    _MODELS_REJECTING_TEMPERATURE.add(model)
                    del request_params["temperature"]
                    continue
                raise
            except anthropic.APIStatusError as e:
                # 529 "Overloaded" is transient — surface it as a retryable
                # overload so the engine waits and retries instead of failing.
                if getattr(e, "status_code", None) == 529 or "overload" in str(e).lower():
                    raise OverloadedError(str(e)[:300])
                raise
        
        if web_search:
            return self._web_search_result(request_params, response, model, json_mode)

        if stream:
            return _ClaudeStream(response)
        else:
            # Models with extended thinking (e.g. claude-sonnet-5) prepend
            # ThinkingBlocks; collect only the text blocks.
            raw_content = "".join(
                block.text for block in (response.content or [])
                if getattr(block, "type", None) == "text"
            )
            if json_mode:
                raw_content = self._strip_markdown_fences(raw_content)

            # Convert to OpenAI-compatible format
            return {
                "choices": [
                    {
                        "message": {
                            "content": raw_content,
                            "role": "assistant"
                        },
                        "finish_reason": "stop" if response.stop_reason == "end_turn" else response.stop_reason
                    }
                ],
                "usage": self._usage_dict(response.usage),
                "model": response.model if hasattr(response, 'model') else model
            }
    
    def _web_search_result(self, request_params, response, model, json_mode, max_resumes=5):
        """Finish a web-search turn: resume `pause_turn` (the server's search
        loop hit its iteration limit) by sending the paused content back
        unchanged, then return the usual OpenAI-shaped dict, with usage summed
        over every request plus `web_searches`, and the queries in `searches`."""
        responses = [response]
        convo = list(request_params["messages"])
        container = getattr(response, "container", None)
        for _ in range(max_resumes):
            if response.stop_reason != "pause_turn":
                break
            convo.append({"role": "assistant", "content": response.content})
            params = dict(request_params, messages=convo)
            if container is not None:
                params["container"] = container.id
            response = self.client.messages.create(**params)
            responses.append(response)
            container = getattr(response, "container", None) or container
        if response.stop_reason == "pause_turn":
            raise RuntimeError(f"Claude web search still paused after {max_resumes} resumes")
        text = "".join(b.text for r in responses for b in (r.content or [])
                       if getattr(b, "type", None) == "text")
        if json_mode:
            text = self._strip_markdown_fences(text)
        usage: Dict[str, int] = {}
        searches = 0
        for r in responses:
            for k, v in self._usage_dict(r.usage).items():
                usage[k] = usage.get(k, 0) + v
            stu = getattr(r.usage, "server_tool_use", None)
            searches += (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        usage["web_searches"] = searches
        queries = [(getattr(b, "input", None) or {}).get("query")
                   for r in responses for b in (r.content or [])
                   if getattr(b, "type", None) == "server_tool_use" and getattr(b, "name", "") == "web_search"]
        return {
            "choices": [{"message": {"content": text, "role": "assistant"},
                         "finish_reason": "stop" if response.stop_reason == "end_turn" else response.stop_reason}],
            "usage": usage,
            "searches": [q for q in queries if q],
            "model": getattr(response, "model", model),
        }

    @staticmethod
    def _usage_dict(usage: Any) -> Dict[str, int]:
        """OpenAI-shaped usage. With caching on, Anthropic's `input_tokens`
        counts only the uncached remainder, so prompt_tokens adds the cache
        read/write tokens back in to stay the full prompt size."""
        if not usage:
            return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        uncached = getattr(usage, "input_tokens", 0) or 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        prompt = uncached + cache_read + cache_write
        completion = getattr(usage, "output_tokens", 0) or 0
        return {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_write,
        }

    def get_response_content(self, response: Dict[str, Any]) -> str:
        """Extract content from completed response."""
        return response["choices"][0]["message"]["content"]
    
    def get_streaming_content(self, chunk: Any) -> Optional[str]:
        """Extract content from streaming chunk."""
        if hasattr(chunk, 'type'):
            if chunk.type == 'content_block_delta':
                if hasattr(chunk, 'delta') and hasattr(chunk.delta, 'text'):
                    return chunk.delta.text
            elif chunk.type == 'content_block_start':
                if hasattr(chunk, 'content_block') and hasattr(chunk.content_block, 'text'):
                    return chunk.content_block.text
        return None
    
    def is_stream_complete(self, chunk: Any) -> bool:
        """Check if streaming is complete."""
        return hasattr(chunk, 'type') and chunk.type == 'message_stop'
    
    @property
    def provider_name(self) -> str:
        """Return provider name."""
        return "Anthropic Claude"
    
    @property
    def supported_features(self) -> List[str]:
        """Return supported features."""
        return [
            "streaming",
            "system_messages",
            "temperature_control",
            "top_p_control", 
            "max_tokens",
            "json_mode_via_prompt"  # JSON mode via prompt instructions
        ]
    
    # _strip_markdown_fences and validate_json_response are inherited from ModelProvider