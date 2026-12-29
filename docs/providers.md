# Providers

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Provider System Architecture
The application uses a modular provider system for AI models:
- **Provider Factory**: Creates appropriate provider instances based on configuration
- **Provider Interface**: Standardized API for all providers (chat_completion, streaming, etc.)
- **Configuration**: JSON-based provider definitions with support for custom providers
- **Extensibility**: Easy to add new providers by implementing the ModelProvider interface

## Provider Configuration
The provider system is configured via `providers/models.json`:
- **providers**: Map of provider configurations with API settings and per-provider max_chars
- **aliases**: Short names for providers (e.g., "oai" → "openai", "gemini" → "google")
- **max_chars**: Per-provider chunk sizes optimized for each model's capabilities
- **Extensible**: Add custom providers by editing the JSON file

## Reasoning effort

Choose effort below a supported model in Settings or on an individual job.
T9 keeps the selection with the model, for example `codex:gpt-6.3-astra#effort=high`.
The adapter removes the suffix before calling the provider. Choosing Default clears
the override. Task hints then apply, followed by the CLI environment setting
(`CODEX_EFFORT` or `CLAUDE_CODE_EFFORT`, both default to medium) or API defaults.
Gemini 2.5 uses a thinking-token budget. Antigravity uses the model ID itself.
OpenRouter forwards effort to the selected route, whose support varies.

Update `providers/effort.py` when a model gains new levels. The admin UI reads
the same ordered rules from `/api/settings/providers` that the adapters validate.

## Supported Providers
- **OpenAI**: GPT-4, GPT-3.5-turbo, etc. (max_chars: 5000)
- **DeepSeek**: deepseek-chat (via OpenAI-compatible API) (max_chars: 5000)
- **Anthropic Claude**: Claude 3.5 Sonnet, Claude 3 Opus, Claude 3 Haiku (max_chars: 8000)
- **xAI**: grok-4.5 (default), grok-4.3, grok-4.20 variants — OpenAI-compatible chat-completions API at api.x.ai, reuses OpenAIProvider (max_chars: 8000, alias `grok`, key: `XAI_KEY`)
- **Meta**: muse-spark-1.1 — OpenAI-compatible Meta Model API at api.meta.ai, reuses OpenAIProvider (max_chars: 12000, alias `muse`, key: `META_KEY`; 1M context / 131k max output)
- **Moonshot**: kimi-k3 (default) — OpenAI-compatible API at api.moonshot.ai, reuses OpenAIProvider (max_chars: 8000, alias `kimi`, key: `MOONSHOT_KEY`)
- **Cache and thinking columns** (migration 43, 2026-12-10): `cached_tokens` (read from the provider's prompt cache), `cache_creation_tokens` (written to it) — both parts of `prompt_tokens` — and `thinking_tokens` (part of `completion_tokens`). NULL = the provider did not report it, which is not zero; every row before the migration is NULL. `translation_engine.usage_extras` maps the provider names. Cache hit rate for a book: `SUM(cached_tokens) / SUM(prompt_tokens)`.
- **CLI providers send only the static prompt as the system prompt** (`research_tools.cli_prompt_parts`, 2026-12-10). A CLI's system prompt is one cache block: with the per-chapter glossary inside it, every chapter re-billed the whole prompt at the cache-write rate (measured: 0 tokens read). Everything from `prompt_contract.DYNAMIC_SECTION_BOUNDARY` (`PRE-TRANSLATED ENTITIES:`) on now travels at the top of the user message under a `CONTEXT FOR THIS CHAPTER` header, as does the chapter-specific half of the RESEARCH TOOLS addendum (`mcp_tools_chapter_note`). `api_calls.system_prompt` still stores the prompt as the engine built it, before the split. ⚠️ Anything per-chapter added to the system prompt ahead of that boundary silently ends caching for the book — `test_cli_system_prompt_is_identical_across_chapters` guards the provider side.
- **Claude Code runs outside the repo** (`_call_cwd`, `_call_env`): in `/tmp/t9-claude-cli-<uid>` with `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`. Run from the service directory, the CLI loaded this repo's `CLAUDE.md` and the auto-memory index into every chapter: 14,461 input tokens for a trivial call versus 976 from an empty directory.
- **Token usage in `api_calls`**: every provider fills `prompt_tokens`/`completion_tokens`/`total_tokens` from what it reports. `prompt_tokens` is the *full* prompt, cache reads and writes included (Anthropic, Claude Code and agy report only the uncached remainder as `input_tokens`; the providers add the cache back). `completion_tokens` includes thinking. **Claude Code CLI** reads the stream-json `result` event's `usage`, summed over every turn including MCP lookups (since 2026-12-10; before that, `completion_tokens` was `len(text)//4` and `prompt_tokens` 0). Its non-streamed path uses `--output-format json` and reports the same usage; ⚠️ a usage-limit notice then arrives *inside* the JSON result, so it is unwrapped before `looks_session_limited` (whose strict check refuses text starting with `{`), and an `is_error` result raises as on the streaming path. Migration 43 adds `cached_tokens`, `cache_creation_tokens` and `thinking_tokens`: parts of prompt/completion, not extra; NULL = not reported, distinct from 0. When a provider reports nothing, the engine logs the `len//4` estimate as completion.
- **Codex CLI** (`codex`, alias `cx`): `providers/codex_provider.py` shells out to `codex exec --json --ephemeral` on the user's ChatGPT login — the counterpart of `claudecode`. System prompt goes in via `-c model_instructions_file=` (replaces Codex's coding-agent base prompt); runs in an empty temp dir, read-only sandbox, `--ignore-user-config`. Agent features are disabled with `-c features.X=false`, **never `--disable X`** — an unknown name is a hard error for `--disable` but only a warning for `-c`, so a Codex release that renames a feature can't break translation. Usage limits ("…or try again at 3:45 PM", every plan's wording) raise `SessionLimitError`; workspace out-of-credits / spend cap too (no reset time → fallback interval); capacity/5xx → `OverloadedError`. No token deltas in `exec --json`: streaming yields the whole answer at turn end. Optional scoped research uses the existing read-only MCP server; see README.md for configuration and historical-data limits. Tests: `tests/test_codex_provider.py` (fake CLI).
- **Antigravity CLI** (`agy`, alias `ag`): `providers/agy_provider.py` shells out to Google's `agy` (Gemini 4 Neon/Hydrogen/Argon, Gemini 3.8 Flash, on the user's Antigravity sign-in). agy is an agent harness (~9.6k tokens of its own instructions plus browser/shell/file tools by default), so each call writes a throwaway workspace holding `.agents/agents/t9-translate.md` with `excludeDefaultComponents: true` and `tools: []` and the translation system prompt as the agent body — only our prompt reaches the model (~430 input tokens on a trivial call). ⚠️ agy stores every call (conversation ~1 MB, search index, first-message previews in `jetbox_summaries_proto.pb`, `cache/last_conversations.json`, a ~20 KB log) with no off switch, and restores a deleted summary row on a later run — so each call gets a **throwaway HOME** (`<tmp>/t9-agy-*/home`) holding a private **copy** of the sign-in (`_LOGIN_FILES`/`_LOGIN_DIRS`: the scope file, the oauth token, settings.json, installation_id, `.gemini/config`) and the whole call dir is removed after. ⚠️ Copies, never symlinks: agy 1.5.12 refreshes the token with an in-place `os.WriteFile`, which through a link truncates the real token. `_publish_login` writes a changed token/scope back only if valid (non-empty, still JSON), under a `flock` on `.t9-login.lock` shared by all T9 processes (tried for 2 s, then the refresh is simply not kept — a translation never blocks on it), and only if the real file still equals the call's snapshot (a newer login wins); the sign-in is also *copied* under a shared hold of that lock (busy for 2 s → `OverloadedError`, so a call never copies a half-written token). The lock is opened `O_NOFOLLOW`, must be a regular file, and run as root only a lock the call just created is chowned (plus the staged token) to the sign-in owner. The Docker wrapper holds the same lock for any direct run (`agy` sign-in, `agy models`) on an fd agy itself inherits, so it lasts exactly as long as agy; a call never saves over a sign-in made meanwhile; outside Docker that guarantee covers T9's own writers only. The call timeout only SIGKILLs the process group; the reader reports "timed out after Ns". Real home = `AGY_HOME` else `$HOME` (scope file via `XDG_CONFIG_HOME` outside Docker); the Docker wrapper honours `AGY_CALL_HOME` and, run as root, chowns a root-made `t9-agy-*` call dir inside `AGY_CALL_TMP` (Python's temp dir) to the sign-in owner, and exits with an error rather than starting agy on a dir it can't read. A keyring sign-in (desktop) is unaffected. Account limits → `SessionLimitError` only with an account noun *and* exhaustion wording ("reached your weekly quota") or an unambiguous pay-as-you-go phrase (spend cap reached, prepaid balance, out of credits); rate limit/429/per-minute quota/"resets in 30 seconds"/5xx/capacity → `OverloadedError`; a limit that lifts within seconds or minutes ("weekly limit … resets in 30 seconds") is `OverloadedError` too; disk quota, "billing is disabled", PERMISSION_DENIED and bare "unavailable" are plain failures (they would otherwise park the queue forever). Plain failures are `ClassifiedProviderError` (`providers/base.py`), which the engine never re-sniffs with `looks_session_limited`/`looks_overloaded`. The engine now closes every provider stream it abandons (`finally` around the stream loop in `translate_chapter`; `StreamingResponse.close()` in `providers/base.py` forwards to the wrapped generator, which is where Claude Code reaps its CLI) — before this, a repetition-guard break or a mid-stream cancel left the CLI process running beside its retry; `tests/test_engine_stream_close.py`. Runs `--agent t9-translate --sandbox --disable-slash-commands`; the user prompt goes in on stdin as one stream-json message (`{"event":"user","message":{"content":…}}`) because prompts exceed the 128 KB argv limit; real text deltas stream back. Effort is part of the model id. Optional scoped research (`supports_mcp_tools = True`): `_copy_login` excludes personal `~/.gemini/config` customizations (`mcp_config.json`, `config.json`, `plugins*`, `hooks.json`, `skills*`, `rules*`, `agents`, `GEMINI.md`, `AGENTS.md`), and `_write_call_configs` writes a clean per-call `mcp_config.json` (empty when off, or only the scoped `t9` server with `X-T9-*` headers, `enabledTools`, eager foreground `tools`, `timeoutSeconds: 15`) and pins `agentMode=""` / `toolPermission="request-review"` / exact `mcp(t9/<tool>)` allow rules (or `deny: ["mcp(*)"]` when off) in the call home's `settings.json`. `_events` allowlists only the 9 `mcp_t9_<tool>` tools when research is active (aborting on any other tool step, including `agy`'s auto-attached `list_resources`/`read_resource`/`manage_task`, or any tool when research is off), counts unique tool-call `step_index`es against `max_turns - 1`, and buffers/strips pre-tool prose (which `agy` otherwise concatenates into `result.response`). ⚠️ `provider_name` is "Antigravity CLI", never "Gemini…": `generate_system_prompt` drops the JSON example for providers named Gemini (native structured output), which agy doesn't have. Docker: pinned release tarball fetched and SHA-256-checked on demand (`web/services/harnesses.py`), `docker/agy-wrapper.sh` sets HOME=`AGY_HOME` (`/data/agy`) so the sign-in persists. Tests: `tests/test_agy_provider.py` (fake CLI).
- **Opt-in web search** (`web_search=N`, 2026-12-16): `ClaudeProvider`, `ClaudeCodeProvider` and `CodexProvider` set `supports_web_search = True` and accept `web_search=N` on a non-streamed `chat_completion` — for research scripts (`backfill_original_urls.py`), **never translation**. API: the server tool `web_search_20260318` with `max_uses=N`, `pause_turn` resumed, `usage.web_searches` + `searches` (queries). Claude Code: `--tools`/`--allowedTools "WebSearch,WebFetch"`, `--max-turns 2N+2`, still `--strict-mcp-config` (its usage reports no search count). Codex: `web_search="live"` instead of `"disabled"`, `web_search` events counted into `usage.web_searches`/`searches`, more than 2N aborts the call. Without the argument every command and request is unchanged (`tests/test_provider_web_search.py`, `tests/test_codex_provider.py`).
- **Google Gemini**: Gemini 2.5 Flash, Gemini 2.5 Pro, Gemini 1.5 Pro/Flash (max_chars: 6000)
- **Custom**: Easy to add new providers via configuration

## Provider System Development
To add a new AI provider:
1. Create a new provider class inheriting from `ModelProvider` in `providers/`
2. Implement required methods: `chat_completion`, `get_response_content`, etc.
3. Add provider configuration to `providers/models.json`
4. Update `providers/factory.py` to include the new provider class

Example provider configuration:
```json
{
  "providers": {
    "newprovider": {
      "class": "NewProvider",
      "base_url": "https://api.newprovider.com/v1/",
      "api_key_env": "NEWPROVIDER_KEY",
      "default_model": "new-model-v1",
      "max_chars": 5000
    }
  }
}
```

## History: provider work (2025-05-30)

#### Per-Provider Configuration
- **Moved MAX_CHARS to per-provider basis**: Each provider now has optimized chunk sizes in `models.json`
- **Provider-specific max_chars**: OpenAI/DeepSeek (5000), Claude (8000), Gemini (6000)
- **Legacy fallback**: Global MAX_CHARS environment variable still supported as fallback

#### Gemini Provider Enhancements
- **Comprehensive safety settings**: All 5 core Gemini harm categories set to `BLOCK_NONE` to minimize content blocking
- **Removed token limits**: No max_tokens constraint, allowing full ~64k model capacity
- **Cleaned up JSON processing**: Removed problematic JSON cleanup/repair methods, relying on native structured output
- **Improved error handling**: Proper finish reason mapping for better debugging
- **Full streaming support**: Real-time token generation with progress indicators
- **Schema conflict resolution**: Gemini-specific logic to remove JSON schema templates when using structured output

#### Template System Improvements
- **Fixed critical entities bug**: `{{ENTITIES_JSON}}` replacement now works correctly for both custom and default system prompts
- **Gemini schema compatibility**: JSON schema template sections are automatically removed for Gemini providers to prevent conflicts with native structured output
- **Template preprocessing**: Improved system prompt generation with provider-specific optimizations

#### OpenAI Provider Bug Fixes
- **Parameter filtering**: Provider-specific config parameters (max_chars, default_model, models) no longer passed to OpenAI client constructor
- **Token parameter handling**: Removed hardcoded max_tokens to use model defaults, resolving compatibility with o3-mini and other reasoning models
- **API compatibility**: Fixed support for newer OpenAI models that use different parameter names

#### Gemini-Specific Notes
- **Safety Categories Covered**: HARASSMENT, HATE_SPEECH, SEXUALLY_EXPLICIT, DANGEROUS_CONTENT, CIVIC_INTEGRITY
- **Models Supported**: gemini-2.5-flash-preview-05-20, gemini-2.5-pro-preview-05-06, gemini-1.5-pro/flash variants
- **Structured Output**: Uses native Gemini response schemas for JSON generation
- **No Token Limits**: Removed artificial 8192 token constraint to use full model capacity

#### Performance Optimizations  
- **Provider chunking**: Each model uses optimal chunk sizes for its capabilities
- **Streaming improvements**: Better progress tracking and token counting
- **Error resilience**: Improved safety filter and token limit handling
- **API compatibility**: Better handling of model-specific parameter requirements

#### Testing Status
- **OpenAI o3-mini**: ✅ Working correctly with parameter fixes
- **Claude Sonnet**: ✅ Provider initialization and API calls working
- **Gemini**: ✅ All safety settings and schema handling working
- **Entity management**: ✅ Proper JSON replacement and consistency maintained

#### Code Refactoring (2025-05-30)
- **Database Management Refactor**: Renamed `EntityManager` class to `DatabaseManager` to better reflect its expanded responsibilities
- **File Reorganization**: Renamed `entities.py` to `database.py` for clearer module purpose
- **Database File**: Updated from `entities.db` to `database.db` for consistency
- **Scope Expansion**: Class now manages entities, books, chapters, and all database operations in a unified interface
- **Backward Compatibility**: Variable names like `entity_manager` remain unchanged for consistency
