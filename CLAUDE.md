# CLAUDE.md

Guidance for Claude Code in this repository. This file is the index: each topic below
is a summary plus its load-bearing warnings. **Before changing code in an area, read its
`docs/*.md` file** — the detail (endpoints, tables, migrations, edge cases, tests) lives there.

## Project

A Chinese/Korean/Japanese/Russian web-novel translation system (OpenAI, DeepSeek, Claude,
Gemini, Codex/Claude Code/Antigravity CLIs, …) with entity glossaries, a per-book queue,
EPUB/AZW3/HTML output, a public reader site (www.boonnovels.org), source scraping and
NovelUpdates posting. Also hosts original fiction written in the browser.

### Core modules
- `translator.py` (entry) · `cli.py` (argparse CLI, see CLIReadme.md) · `translation_engine.py`
- `database.py` → `DatabaseManager` (mixins in `db/*_repo.py`, migrations runner) · `db_backend.py`
- `config.py` (`TranslationConfig`) · `settings_store.py` (settings.json)
- `providers/` — `base.py` (`ModelProvider`), `factory.py`, one file per provider, `models.json`
- `ui.py` (shared UI base; entity/note/gender writes during translation) · `output_formatter.py`
- `web/` — FastAPI app factory, `api/`, `services/`; frontend in `web/frontend` (React/Vite)
- `mcp_server/` — MCP tools over the review/repair CLIs

### Web processes
Two uvicorn processes from one factory (`web/app_factory.py`, `create_app(public_only=...)`):
- **Admin** — `web/app.py`, `t9.service`, 127.0.0.1:8000, t9.boondollars.com. Everything.
- **Public reader** — `web/public_app.py`, `t9-public.service`, 127.0.0.1:8001,
  **www.boonnovels.org**. Only `/api/public/*`, `/api/health`, `/simple`, an
  `/api/auth/status` stub and the Library/Reader SPA routes; the vhost proxies wholesale.
- Restart **both** after backend changes to shared modules (use `restart_t9.py`, which
  holds the start queue, drains running translations and resumes them first). The
  frontend build only goes live after a restart.
- `settings_store` reloads settings.json on mtime change, so most settings reach both
  processes live. `deploy/t9_watchdog.py` restarts failing units and can reboot the VM.
- Comment automod and reply-notification email run in the **public** process (BackgroundTasks).
  Both processes share the DB and `web/frontend/dist`; ebook builds are cross-process safe
  (flock + `.ver` stamps).

### Database
⚠️ **Production is SQLite (`database.db`, `DB_BACKEND=sqlite`) since 2026-12-07.** The MySQL
database is a frozen rollback copy — never read it as live. Go through `db_backend`, never
raw `sqlite3`. `list_chapters()` rows carry `"chapter"`; `get_chapter()` returns `"content"`.

## Hard rules (cross-cutting)

- **Entity isolation**: the translation path uses `get_entities_snapshot(book_id)`. Never read
  `entity_manager.entities` (a one-book cache for the admin pages) from
  `translation_engine.py` or `ui.py`. Chapters within a book are sequential; books run concurrently.
- **Notes and genders**: `db/entities_repo.py::set_entity_note` / `set_entity_gender` are the
  only sanctioned writes to an existing value (versioned history). Never add a raw
  `note = ?` / `gender = ?` UPDATE — tests guard it.
- **The response contract is code-owned** (`prompt_contract.py`): `books.prompt_template` is a
  frozen per-book copy, so any rule the model must follow is injected by
  `generate_system_prompt`, not written into prompt files. `last_chapter` is stamped in code
  and must never be requested from the model again.
- **`chapter_number` is an integer identity** across ~15 columns, URLs and `n±1` math. No
  decimal/inserted numbers.
- **Timestamps** for publishing are naive server-local ISO. In the frontend use `localIso()`,
  never `toISOString()`.
- **Search/replace** (`replace_in_chapters`) rewrites chapter **titles** too and is
  **case-insensitive** (regex too, `re.IGNORECASE`); use `(?-i:...)` where case matters.
- **Edge cache**: a script that UPDATEs chapters without calling `invalidate_epub_cache` leaves
  stale pages at Cloudflare for up to a day — run `purge_cdn.py --book N`. After changing
  `geoblock_countries`, run `python3 cf_rules.py apply --yes`.
- **Never route a DB dump through `spaces.py`** — its bucket is public. Backups use
  `backup_spaces.py` (private bucket).
- **Dependency traps**: `mcp==1.12.4` with starlette/uvicorn pinned (newer pulls starlette 1.x
  into `~/.local` and breaks the web app); Jev uses plain `requests`, never `typesafe-sdk`.
  Prefer apt over pip.
- **Settings**: non-secret runtime settings in `settings.json` (`settings_store.SCHEMA`);
  secrets/infra in `.env` only. After adding a setting or changing a default, regenerate
  `settings.json.example` with `python3 settings_store.py --write-example` (a test checks).
  Per-deployment identity belongs in settings, never in code.
- **Tests**: pytest under `tests/`. The suite must never call live services — conftest drops
  `TYPESAFE_KEY`, Turnstile is stubbed, providers are fakes.

## Topic index

### Translation pipeline → `docs/translation-pipeline.md`
Queue (per-chapter instructions; numbering of items queued without a number;
`resequence_batch` for importers, never the scraper), entity notes and gender via the
`note_updates` response channel (≤5 per chapter, versioned, point-in-time `notes_as_of`,
retranslation rewinds notes and suppresses updates), the code-owned response contract,
inline footnote-candidate scanning (`scan_mode=translation`, auto-applies up to 4/ch as
`applied`; reject deletes the footnote), concurrent per-book jobs and the start queue
(`max_concurrent_translations`, 202 = queued), source-heading stripping into
`chapters.source_heading`, trad→simp (`t2s`, **never `tw2sp`**; 乾/著 guardrails in
`trad_simp.py`), language-keyed `units.json`, 529 retry, repetition guard (off by default; a
false positive looks like truncated JSON on every provider), JSON auto-repair (truncated
streams are never repaired).

### Reader → `docs/reader.md`
- "Terms this chapter": stored `chapter_entities` index. ⚠️ Membership is only as current as
  the glossary at save time — reindex with `backfill_chapter_entities.py -b N` after entity
  adds/renames. Notes are served as of chapter n-1 (no spoilers).
- Public Library: ⚠️ on the public host the Library is `/` (`/library` 404s); link via
  `lib/libraryHome.js`, never hard-code `/library`. Tags follow NovelUpdates names
  (`tag_vocab.json`). The shell inlines the payload (`#library-data`).
- Domain move reader.boondollars.com → www.boonnovels.org (old host = path-preserving 301;
  opt-in localStorage transfer).
- Chapter publishing: `published_at` NULL = draft, future = scheduled, past = live; public
  queries pass `published_only=True`.
- Reader error reports (+ admin Auto-fix that proposes edits, applied only by the admin).
- Country geoblock (public process only, plus a Cloudflare redirect at the edge).

### Search & Write editor → `docs/search-and-write-editor.md`
Chapter/book-wide search & replace with one-level undo; the TipTap Write editor for original
works. Storage stays Markdown line arrays and **every save runs `roundTrip()`**; tables,
underline and color use `⟦…⟧` sentinels mirrored in `chapterMarkdown.js`,
`output_formatter.py` and `bbcode.js`.

### Scraping → `docs/scraping.md`
`scrape_worker.py` (`t9-scraper.service`) keeps up to three independent jobs on the residential-IP scraper.
⚠️ The cursor is a **URL**, never a count; batches that go backwards are rejected and hold the
book; links are verified by content before anything is skipped; everything the source lists
is queued in source order (anomalies raise warnings, not holds). Auto-translate uses the
book's override model else `scrape_translation_model`, never the latest chapter's model.
Books have a source-URL **list** (`book_sources`; `books.source_url` mirrors the primary,
the cursor is primary-only). The gap checker (`gap_check.py`, `alt_sources.py`, `gap_repair.py`) finds
missing, placeholder and duplicate chapters, searches other sites and offers Replace, Fill and
Shift in the Gaps window — never automatic; a fill needs a source whose count and numbering fit.

### NovelUpdates → `docs/novelupdates.md`
`nu_sync.py`, its own one-job lane on the scraper, kill switch `nu_enabled`. ⚠️
`start_chapter` is the baseline: nothing below it is ever auto-posted. Backlog rate limits,
batch posting, holds that need a human, alerts. Scraper contract: `novelupdates-t9.md`.

### MCP server → `docs/mcp-server.md`
Launched only via `./claude-review` (no `.mcp.json`). Entity-DB writes are refused while the
book is translating (`force=true` overrides); bulk writes default to dry runs. stdio owns
fd 1 — never print to stdout from tool code. A read-only HTTP server
(`t9-mcp-readonly.service`, :8766) gives translation models scoped research tools.

### Jev classification → `docs/jev.md`
Decision-model client (`jev_client.py`) for chapter-conflict triage, gap/sequence/jump slides,
comment automod and the unit-converter false-positive filter. Optional OpenAI Decisions
backend. ⚠️ `confidence` is not the chosen option's probability.

### Providers → `docs/providers.md`
`providers/models.json` (aliases, per-provider `max_chars`), the supported provider list
including the Codex and Antigravity CLI providers (throwaway HOME, login copy/lock rules),
how to add a provider, and 2025 provider history.

### Configuration → `docs/configuration.md`
settings.json vs `.env`, provider keys, comment/email settings (SES/Postfix, email log and
bounce suppression), `SITE_BASE_URL`, `GTM_ID`.

### Infrastructure → `docs/infrastructure.md`
Ebook stale-while-rebuild (soft invalidation; public endpoints never rebuild while a copy
exists), object storage on Spaces or R2 (`OBJECT_STORE`, versioned media URLs, R2 purges),
Cloudflare edge cache (`web/cdn_cache.py`; opt-in per response, tag purges queued and sent by
the admin process; no Apache disk cache), sitemap (cron-built static files, URLs from
`SITE_BASE_URL`), `api_calls` 60-day pruning, `sync_databases.py` (`--direction` required),
SQLite/MySQL backups to the private bucket.

### Other runbooks (repo root)
CLIReadme.md · INSTALL.md · QUICKSTART-Docker.md · SQLiteCutover.md · NewBookWorkup.md ·
TranslationRepairTask.md · IdentifyingFootnotes.md · QueueNumberingRepair.md ·
EntityNoteBackfill.md · novelupdates-t9.md
