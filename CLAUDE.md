# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Chinese web novel translation tool that uses AI models (OpenAI/DeepSeek/Claude/Gemini) to translate chapters from Chinese to English. The system includes entity management, queue-based processing, multiple output formats, and book/chapter organization with a modular provider system for supporting multiple AI APIs.

## Architecture

### Core Components
- **translator.py**: Main application entry point and TranslationApp class
- **cli.py**: Command-line interface (CommandLineInterface class) with extensive argparse handling
- **translation_engine.py**: Core translation logic using modular provider system
- **database.py**: Database management with SQLite database (DatabaseManager class)
- **config.py**: Configuration management and provider factory integration (TranslationConfig class)
- **providers/**: Modular AI provider system
  - **base.py**: Abstract base class for all providers (ModelProvider)
  - **factory.py**: Provider factory for creating instances (ProviderFactory)
  - **openai_provider.py**: OpenAI and OpenAI-compatible APIs (OpenAIProvider)
  - **claude_provider.py**: Anthropic Claude API support (ClaudeProvider)
  - **gemini_provider.py**: Google Gemini API support (GeminiProvider)
  - **models.json**: Provider configuration and model definitions
- **logger.py**: Logging functionality
- **ui.py**: Abstract UI base class
- **output_formatter.py**: Handles text/HTML/markdown/EPUB output formatting
- **epub_processor.py**: EPUB file processing for input
- **directory_processor.py**: Batch processing of text files

### Web processes (split 2026-07-10)
The web GUI runs as **two separate uvicorn processes** built from one factory (`web/app_factory.py`, `create_app(public_only=...)`):
- **Admin app** — `web/app.py` → `t9.service` on **127.0.0.1:8000**, behind t9.boondollars.com. Full surface: auth, admin API, WebSocket, translation machinery, plus the public routers (the admin UI's Library/Reader pages use `/api/public/*` too).
- **Public reader app** — `web/public_app.py` → `t9-public.service` on **127.0.0.1:8001**, behind **www.boonnovels.org** (reader.boondollars.com until 2026-12-06 — see "Reader domain move"). ONLY `/api/public/*`, `/api/health`, `/simple`, an `/api/auth/status` stub, and the Library/Reader SPA routes (other paths 404). No admin routes/auth/docs exist in the process, so the reader vhost proxies wholesale (`ProxyPass / → :8001`) with **no path whitelist**, and heavy admin/translation work cannot slow public serving.

Cross-process notes:
- Both share MySQL (per-process pools) and `web/frontend/dist`. EPUB/AZW3 builds are already cross-process safe (`ebook_build.py` flock + `.ver` stamps).
- `settings_store` reloads `settings.json` on mtime change, so Settings-UI changes (cache toggles, `public_library`, site names, automod/email settings) reach the public process without a restart. The public app reads the `public_library` gate live per request.
- Comment automod and reply-notification email run inside the public process (BackgroundTasks); they only need `.env`.
- `deploy/t9_watchdog.py` polls both health endpoints, restarts the failing unit (`systemctl --user restart`), and escalates to VM reboot only after 2 restarts don't recover it. Cleanly stopped units are skipped.
- Restart commands: `systemctl --user restart t9.service` (admin), `systemctl --user restart t9-public.service` (public). Restart BOTH after backend code changes that touch shared modules.

### Data Flow
1. Input: clipboard, file, EPUB, or directory of files
2. Text preprocessing and entity extraction
3. Translation via modular provider system (OpenAI/DeepSeek/Claude/Gemini) with entity consistency
4. Output formatting (text/HTML/markdown/EPUB)
5. Storage in SQLite database for book/chapter management

### Provider System Architecture
The application uses a modular provider system for AI models:
- **Provider Factory**: Creates appropriate provider instances based on configuration
- **Provider Interface**: Standardized API for all providers (chat_completion, streaming, etc.)
- **Configuration**: JSON-based provider definitions with support for custom providers
- **Extensibility**: Easy to add new providers by implementing the ModelProvider interface

### Database Schema
Stored in `database.db` SQLite file:
- **entities**: category, untranslated, translation, book_id, etc.
- **books**: title, author, language, creation dates
- **chapters**: book_id, chapter_number, content, metadata

## Common Commands

### Running the Application
```bash
python translator.py [options]
```

### Basic Translation
```bash
# From clipboard
python translator.py --clipboard

# From file
python translator.py --file chapter.txt

# Manual input (prompts for text)
python translator.py
```

### Book Management
```bash
# Create book
python translator.py --create-book "Book Title" --book-author "Author Name"

# List books
python translator.py --list-books

# Export book to EPUB
python translator.py --export-book 1 --format epub
```

### Queue Management
```bash
# Add to queue
python translator.py --file chapter.txt --queue

# Process queue sequentially
python translator.py --resume

# List queue contents
python translator.py --list-queue
```

### Model Configuration
```bash
# List available providers and models
python translator.py --list-providers

# Use DeepSeek
python translator.py --model deepseek:deepseek-chat --file chapter.txt

# Use OpenAI GPT-4
python translator.py --model oai:gpt-4-turbo --file chapter.txt

# Use Claude
python translator.py --model claude:claude-3-5-sonnet-20241022 --file chapter.txt

# Use Gemini
python translator.py --model gemini:gemini-2.5-flash-preview-05-20 --file chapter.txt

# Specify API key directly
python translator.py --model claude:claude-3-5-sonnet --key sk-ant-api-key --file chapter.txt
```

## Key Features

### Database Management
- **Entity Management**: Tracks characters, places, organizations, abilities, titles, equipment
- **Book Management**: Create, update, delete books with metadata
- **Chapter Management**: Store and retrieve chapter content and translations
- Maintains translation consistency across chapters
- Interactive duplicate resolution
- SQLite storage with migration from legacy JSON

### Multi-format Output
- Text, HTML, Markdown, EPUB formats
- Book-level EPUB generation combining multiple chapters
- Configurable output formatting

### Search & Replace
- **Chapter-level**: Instant client-side search with match highlighting in both source and translated panes
- **Book-wide**: API-powered search across all chapters with cross-chapter navigation
- **Scopes**: Search translated text, source text, or both
- **Regex support**: Toggle regex mode for pattern-based search
- **Replace**: Single match or Replace All (translated text only — source is read-only)
- **Chapter titles are included.** `replace_in_chapters(..., include_titles=True)` rewrites `chapters.title` as well as `translated_content`, because the title is a separate column that terminology sweeps used to miss (book 69 kept "Pictographic Fist" in the ch74 title and "Cotton-Cloth Town" in the ch142 title long after the prose was fixed). Pass `include_titles=False` for prose only; the API request accepts the same field. The result dict reports `title_replacements` separately, and a chapter whose *title alone* matches still counts as affected.
- ⚠️ Plain (non-regex) matching is **case-insensitive**, so `"Terracotta warrior"` also matches the lowercase form and any plural containing it. Regex mode is case-insensitive too (`re.IGNORECASE`); where casing carries meaning, wrap the pattern as `(?-i:...)` or do a case-sensitive pass of your own.
- **Undo**: Book-wide Replace All stores a snapshot of content *and* title; one-level undo per book (in-memory, class-level `DatabaseManager._replace_undo` dict)
- **Global search modal**: Available from the Books page (`Ctrl+F`), searches across chapters and navigates into the Chapter Editor with search pre-loaded
- **API endpoints**: `POST /api/books/{id}/search`, `POST /api/books/{id}/replace`, `POST /api/books/{id}/undo-replace`
- **Frontend**: `useSearch` hook (`web/frontend/src/hooks/useSearch.js`), `SearchBar` component, `GlobalSearchModal` component

### Original works & the Write editor
The system also hosts **original fiction** written directly in the browser, alongside translations:
- **`books.is_original`** flag (migration 10) — set on the book create/edit form ("Original work" checkbox). Original books skip genre presets, store `source_language='en'`, and have empty `untranslated_content`.
- **WriteEditor** (`web/frontend/src/pages/WriteEditor.jsx`, route `/books/:id/chapters/:n/write`) — TipTap v3 WYSIWYG editor. The Edit button routes by `is_original`; `/edit` deep links redirect to `/write` for original books, so `/edit` stays the universal entry. **Translation books can opt in too** (secondary pen icon on the Books chapter row, or the URL directly) — their default stays the split-pane ChapterEditor, and the write editor shows a Languages icon linking back to `/edit`.
- **Storage stays Markdown line arrays** — `web/frontend/src/lib/writeMarkdown.js` converts lines ⇄ TipTap JSON. Parsing reuses chapterMarkdown's markdown-it instance (`parseMarkdownTokens`); serialization is hand-rolled with minimal escaping. **Every save runs `roundTrip()`** (serialize → reparse → canonical compare) and blocks on mismatch, so the editor can never silently rewrite content. Reader/EPUB/WordPress are untouched.
- **Tables are supported** in two storage forms. *Simple* tables (every cell = one paragraph, no breaks) stay GFM pipe tables — serializer reproduces both corpus styles byte-for-byte (`| --- |` padded for unaligned, `|:---|` compact for left-aligned chatgroup). *Rich* tables (XenForo-parity: multi-line cells, lists, blockquotes, multiple paragraphs) use whole-line sentinel markers with explicit terminators: `⟦TABLE⟧ ⟦TR⟧ ⟦TH:align⟧…⟦/TH⟧ ⟦TD⟧…⟦/TD⟧ ⟦/TR⟧ ⟦/TABLE⟧`, cell interiors = ordinary markdown lines. The serializer picks the form per table (`isSimpleCell` in writeMarkdown.js); grammar lives in chapterMarkdown.js (`parseTableRun`/`renderTable`) and is mirrored in output_formatter.py (`_parse_table_run`/`_render_table_html`, used by Reader parity, EPUB, HTML export, and WordPress via `render_lines_html`). bbcode.js maps sentinel tables 1:1 onto `[TABLE][TR][TD]` with block content in cells. In the editor, **Enter inside a cell inserts a hard break** (CellEnter extension; Enter in a list-in-cell still splits the item). Still blocked by the round-trip guard: merged cells, header cells outside row 0, headings/code/hr/nested tables/illustrations inside cells, literal `⟦…⟧` marker text. Malformed sentinel runs downgrade to literal text and open the editor read-only (`table:malformed`). Toolbar: insert-table + row/col controls when inside a table.
- **Empty-chapter creation**: `POST /api/books/{id}/chapters` `{title?, chapter_number?}` (defaults to max+1) — the "New Chapter" button on original books.
- **Server autosave**: 30s idle / 90s max while dirty; optimistic lock via `expected_translation_date` (409 on mismatch → conflict banner with reload/overwrite).
- **Revision snapshots**: `chapter_revisions` table (JSON line-array content, `kind` manual/auto, pruned to newest 50 manual + 20 auto per chapter; `db/revisions_repo.py`). Explicit save (Ctrl+S) records a `manual` revision; autosaves coalesce to one `auto` per 10 min. Endpoints under `/api/books/{id}/chapters/{n}/revisions` (`web/api/revisions.py`); restore snapshots current content first. History slide-over in the editor toolbar.
- **Writing features**: live word count, session counter, daily goal (localStorage), focus/typewriter mode (Ctrl+Shift+F, Esc exits), Reader-parity preview toggle, illustrations rendered inline as atom nodes (⟦IMG:id⟧ markers).
- **Underline & text color** (XenForo parity — no markdown form): inline `⟦⟧` sentinels in storage — `⟦U⟧…⟦/U⟧` and `⟦COLOR:#rrggbb⟧…⟦/COLOR⟧` (lowercase 6-digit hex canonical). Balanced pairs are swapped for `<u>`/`<span style="color:…">` AFTER sanitization (the ⟦FN⟧ pattern) by `replaceInlineSentinels` in chapterMarkdown.js / `_apply_inline_sentinels` in output_formatter.py; unmatched/misnested/invalid markers stay literal (and block saves via `sentinel:literal`). Markers inside code spans stay literal; a pair may span a whole code span; pairs never cross block boundaries. bbcode.js maps them to `[U]`/`[COLOR=#hex]`. Editor: StarterKit Underline (Ctrl+U) + TextStyle/Color (`@tiptap/extension-text-style`), color picker in MarkButtons; `FlexibleCode` overrides TipTap Code's `excludes:"_"` so code spans keep coexisting marks. Bare URLs containing marker brackets are rejected by `md.validateLink` (styled-but-unlinked) — linkify would otherwise swallow `⟦/U⟧` into the href.

### "Terms this chapter" — the per-chapter entity index
The reader (public and admin) can open the book's glossary narrowed to the chapter
in front of it: term, category, gender, and the note. Which entities a chapter
contains is **stored**, not computed per request — answering it live means testing
every entity of the book (6-8k rows for the big ones) against the chapter, which is
fine once per translation and not fine once per reader click in the public process.

- **`chapter_entities`** (migration 19): `(chapter_id, entity_id, occurrences)`, ~1.7M
  rows for the current corpus. Written by `save_chapter` on **every** save (a
  retranslation changes which terms are in the text), replaced wholesale per chapter.
  Entity records are written *before* `save_chapter` in `ui.py`, so terms first seen
  in a chapter are already indexable when it is stored.
- **Matching is the "exact" rule and nothing else**: NFC-normalised substring match of
  the entity's `untranslated` form against the chapter **source**. The prefix/suffix
  "similar" bucket `entities_inside_text` builds for the prompt is deliberately not
  indexed — it exists to hint naming style, and sharing two characters with something
  in the chapter is not being *in* the chapter. Matching uses `str.count`, not a
  compiled regex per key (450ms → 17ms on an 8k glossary; there is no pattern syntax
  to escape in the first place).
- ⚠️ **The index is only as current as the glossary was at save time.** An entity added
  or renamed at ch300 is missing from ch5's panel until the book is reindexed —
  `backfill_chapter_entities.py -b N` (or `--all [--missing-only]`). Everything *joined*
  (translation, category, gender, note) is live, so a corrected rendering reaches
  readers without any reindex; only membership is cached.
- **`entities.last_chapter` is derived from this index** (2026-10-07): the highest saved
  chapter whose source contains the term, re-derived for every entity a chapter gains or
  loses on save (`_refresh_last_chapters`), and book-wide at the end of a reindex. It used
  to move only when the model re-listed a known entity — 43k of the corpus's values were
  behind (book 112's protagonist read ch184 at ch193). An entity with no index rows keeps
  its old value; queued chapters don't count.
- **Notes are point-in-time, as of the chapter *before*.** `get_chapter_terms` resolves
  them through `notes_as_of(book_id, n-1)`: the panel and highlights are read mid-chapter,
  and `notes_as_of` is end-of-chapter, so ch12's own breakthrough would sit on its first
  page's hover. A note tracks a character's *present* state (age, realm, rank,
  allegiance), so serving the current note would let the glossary spoil the book. Two
  fallbacks to the end-of-chapter note, since nothing earlier exists: an entity the
  chapter introduced, and an older entity whose first note was written in it. A note the
  chapter rewrote comes back as `note_after`, which `ReaderTerms.jsx` reveals only when the
  reader clicks the "note updated" chip; highlights only ever use `note`. A rewrite the
  same chapter reverted is not flagged. `notes_as_of` narrows its
  revision scan by `entity_ids` when the list is short (≤500), which is what makes this
  a ~45ms endpoint instead of a ~140ms one.
- **Endpoints**: `GET /api/public/books/{id}/chapters/{n}/terms` (published-gated, 5-min
  cache, lives in the public process) and the ungated admin twin
  `GET /api/books/{id}/chapters/{n}/terms`. Both return `{terms, gendered_categories}` —
  the category list, not just each row's gender value, because "is this a character" is
  a question about the category and a character whose gender was never filled in has no
  field to infer it from. An unindexed chapter returns `[]`, never a 404.
- **Reader UI**: `ReaderTerms.jsx` (toolbar Languages icon, `?modal=terms`), grouped by
  the book's own category order, most-mentioned first, with a filter box past 12 terms.
  Two chips: **new** (`first_seen`, the chapter introduced the entity) and **note
  updated** (`note_changed` — `entities_with_note_change_at`, a chapter-stamped
  `entity_note_revisions` row with a non-null `previous_note`). Creations are excluded
  from the second so the two never double up, and that test does not lean on
  `origin_chapter`, which records when extraction ran. Undated revisions (hand edits,
  script sweeps) belong to the present and flag nothing — the same rule `notes_as_of`
  applies when it rewinds.
  In the admin reader a row opens `EntityFormModal` — by *opening* that modal, not by
  closing this one first: `useUrlModal.close()` is a `navigate(-1)` and would race the push.
- **Term highlights in the prose** (Reading Settings → Highlight Terms, default on
  since 2026-09-18; scope defaults to "Characters only"): terms **carrying a note** get a dotted underline
  and show the note on hover, pinned on click for touch. `lib/readerHighlights.js` walks
  the rendered DOM's text nodes rather than rewriting the HTML string (the chapter is
  injected with `dangerouslySetInnerHTML`), skipping links, code, and footnote markers.
  Matching is **case-sensitive and boundary-checked** — the glossary is full of
  renderings like "Master", "Yao" and "Gold" whose lowercase or embedded forms are
  ordinary English, and a false highlight in prose is worse than a missed one. The note
  popover is `FootnotePopover` with a `label` instead of `[n]`.

### Public Library page (`web/frontend/src/pages/Library.jsx`, reworked 2026-10-11)
The reader's front page. One payload (`GET /api/public/books?sort=`) feeds everything;
filtering and shelving are client-side in `web/frontend/src/lib/libraryFilter.js` (pure,
unit-tested) and the parts live in `components/library/` (`BookCard`, `BookShelf`,
`ContinueReadingCard`, `LibraryToolbar`, `theme.js` with the per-theme tokens).
- ⚠️ **On the public host the Library's URL is `/`** (2026-11-29). `/library` (and
  `/library/`) is a **404** there since the domain move (2026-12-06); from 2026-11-29
  until then it 301'd to `/`, and the old domain's vhost still sends
  `reader.boondollars.com/library?tag=x` to `https://www.boonnovels.org/?tag=x`. The
  canonical tag and the sitemap name `/`. Before 2026-11-29, `/` and `/library` served one
  page that both named `/library` canonical while Google preferred the root, and
  Search Console validation failed. Book/chapter/about pages stay under `/library/…`.
  The admin host keeps `/library` (its `/` is the dashboard). Frontend links go
  through `lib/libraryHome.js` (`libraryHome('?tag=…')`, flag set from
  `/api/auth/status.public_only`) — never hard-code `/library` for the landing page.
  Fictioneer listing params (`post_type`, `order`, `orderby`, `ago` — leftovers
  Google still recrawls from the WordPress era) on `/` 301 to the clean Library URL
  (`FeedRedirectMiddleware`). HEAD is answered like GET on every non-`/api/` path
  (`HeadAsGetMiddleware`); `/api/` keeps 405 so a probe can't log a view or build an ebook.
- **Default view is shelves**: Continue reading (from the `reader-progress` localStorage
  entry, both shapes), Recently updated (48 h), New this month (31 d), Editor's choice,
  then the full grid with the chosen sort. Any search/filter collapses to one result grid.
- **Filters are URL state**: `?q=…&tag=a,b&status=completed&lang=korean`. `tag` is
  comma-joined and AND-ed; the old single `?tag=` deep link still works. Status
  "ongoing" includes `ongoing-trial`. `/` focuses the search box.
- **Filter chips come from `tag_vocab.json`** (repo root) — canonical tags grouped by
  axis (`genre` always shown; premise/setting/romance/tone/theme behind "More"), imported
  at build time; a tag no public book carries is not offered. `aliases` fold legacy
  variants, `drop` lists tags retired on purpose. **Tags follow NovelUpdates** (2026-10-29):
  where NU has an equivalent, the canonical name *is* NU's, lowercased (`modern day`,
  `weak to strong`, `gender bender`, `overpowered protagonist`, `fanfiction`, …), and any NU
  genre/tag name (`logs/nu_vocabulary.json`) is a valid tag without a filter chip — so
  `build_series_draft` maps a book's tags straight onto the add-series form. Never alias
  or drop an NU name. House tags with no NU equivalent (`litrpg`, `no romance`,
  `sect life`, `system`, …) stay. **Re-tagging**: edit tags in the admin Books form, or
  `retag_books.py --out proposals.json [--book N]` (Sonnet reads the description, the
  BOOK-SPECIFIC NOTES and the current tags, may call local `chapter_summaries` /
  `read_chapter` tools, and answers NU genres + NU tags + kept house tags; resumable) →
  `apply_book_tags.py --file proposals.json [--apply]`, which folds aliases, accepts NU
  names and the proposal's `keep` list, and always carries an existing `editor's choice`
  over — curation is never the model's call.
- **Sorts**: `trending` (views in the last 30 days, `recent_book_views` in
  `db/logs_repo.py`; index-only via `idx_reader_log_viewed_book`, migration 23 — it was
  ~1 s without. Memoised 5 min per process in `public.py`, **stale-while-revalidate**: an
  expired memo is served and refreshed on a background thread), `popular` (all-time `view_count`), `updated` (**last published chapter**,
  not `modified_date` — a substitution sweep must not reshuffle the Library), `newly_added`,
  `title`. `list_books` now also returns `source_language`; it used to select only
  `language` (the target), which is why the language tag never rendered.
- Cards are three text rows: title, author, `Ch. N · 3h ago` (links to the latest chapter)
  plus a status chip; translation progress is a 2 px bar under the cover; the blurb and the
  tag chips live in a desktop-only hover pane. Coverless books get a hue from their id.
- **The shell carries the payload**: `_index_for_library` (`web/app_factory.py`) inlines
  the exact `public_book_list("trending")` result as `<script type="application/json"
  id="library-data">` (`<`/`>`/`&` \u-escaped), and `Library.jsx` seeds its query from it
  via `lib/inlineData.js` when the reader's sort is the default — first paint needs no API
  round trip. With `public_library` off the shell carries neither this nor the #ssr list
  (`_public_catalog_allowed`, the same gate as `/simple`).
- **Original title** (`books.source_title`, migration 29): the novel's title in its source
  language, edited on the Books form, shown under the title on the book page, and matched
  by the Library search box. `backfill_source_titles.py` fills it in bulk (source page via
  the scraper's `POST /page` → `og:novel:book_name` or Haiku; cover read by Haiku as the
  fallback), dry run → reviewed JSON → `--apply`. Chinese titles always go through t2s.
  It writes via `set_book_source_title`, which leaves `modified_date` alone (no ebook rebuild).
- **NovelUpdates title** (`books.nu_title`, migration 31): the title NovelUpdates lists the
  novel under, often not ours. Edited on the Books form. Public wherever it differs from our
  title (case-insensitive): every RSS item carries it as a second `<category>` (NU's bot
  auto-approves releases whose feed item names the series as NU knows it); the book page
  shows "Also known as …" (`nu_title` in `/api/public/books/{id}`); and the server-rendered
  book and chapter pages carry schema.org JSON-LD with `alternateName` = [NU title, original
  title] (`seo_html.alternate_names` / `_json_ld`, spliced into `<head>` via `page["head"]`)
  — hidden on chapter pages, visible on the book page.
- **Header links**: Recommend a Novel, Report an Error (hidden by `error_reports_enabled`)
  and About Us (`/library/about`, `pages/About.jsx` — team blurb, GitHub repo, the
  editor@/abuse@ contact addresses, and a "NUF username: …" line from the
  `nu_forum_username` setting, served by `/api/public/site_info` read live, hidden when
  blank — NovelUpdates verifies a group by that line, so it is per deployment, never code). With no book open, `ReportErrorModal` takes `books`
  and shows a type-to-filter novel picker, then fetches that book's chapters.

### Reader domain move (reader.boondollars.com → www.boonnovels.org, 2026-12-06)
The public reader is served at **https://www.boonnovels.org** (`boonnovels.conf`,
template `deploy/apache2-reader.conf`; `boonnovels.org` and plain HTTP 301 to it).
`SITE_BASE_URL` (.env **and** settings.json `site_base_url`) names it, so canonicals,
JSON-LD, the sitemap, RSS links, emails and NovelUpdates release links all follow.
- **The old host is a path-preserving 301** (`reader.conf`, template
  `deploy/apache2-reader-moved.conf`): every chapter/book/feed/unsubscribe deep link
  lands on the same path and query on the new host. Keep that vhost and its cert for
  years. `www.boondollars.com`, `boondollars.com` and `novels.boondollars.com` 301
  straight to the new host (no chains). Exceptions on the old host: `/library` → `/`,
  and `/transfer`, proxied to the public app.
- **Reader state doesn't move with the domain** — progress, reader prefs, Library sort
  and the commenter identity live in per-origin localStorage. `previous_site_url`
  (settings.json, Settings → Email Notifications) turns on the opt-in handoff: the Library offers
  `SiteTransferBanner` until it is done or dismissed (not only to readers with no progress — most
  returning readers arrive through an old chapter link and have progress before they see the Library)
  → `<previous>/transfer?n=<nonce>`
  (`web/services/site_transfer.py`, served only when Host = the previous host) reads the
  allowlisted keys and `location.replace`s to `SITE_BASE_URL/#t9-transfer=<nonce>.<b64>`;
  `lib/siteTransfer.js` merges it in `main.jsx` before render, never overwriting
  existing values. ⚠️ The nonce (minted by the banner, kept in the new origin's
  localStorage) is what stops a crafted `#t9-transfer=` link planting a commenter
  identity. `TRANSFER_KEYS` is mirrored in both files (a test checks). Tests:
  `tests/test_site_transfer.py`, `src/lib/siteTransfer.test.js`.

### Chapter publishing (drafts / scheduling)
Per-chapter visibility via `chapters.published_at` (migration 11): **NULL = draft, future = scheduled, past = live**. Visibility is evaluated at query time (`published_at <= now`), so scheduled chapters appear automatically — no cron. All pre-existing chapters were backfilled to their translation_date (everything stayed live).
- **Defaults**: translation-pipeline chapters publish immediately; original-work chapters are born drafts. The "Save as draft(s)" checkbox on the Dashboard and Queue pages overrides the pipeline default (`save_as_draft` run option → `save_chapter(publish=False)`). Re-saves/retranslations never change publish state.
- **Endpoints**: `PUT /api/books/{id}/chapters/{n}/publish` `{published_at: iso|null}` (now / schedule / null=unpublish — no boolean, the timestamp is the whole state); `POST /api/books/{id}/chapters/batch-publish` `{chapters, published_at?, interval_hours?, unpublish?}` — interval staggers ascending chapters for a drip release. Timestamps are naive server-local ISO (matches translation_date; tz-aware inputs converted).
- **Public gating**: `published_only=True` param on `list_chapters`/`get_chapter`/`get_chapters_bulk`/`search_book_chapters` (public.py passes it everywhere), RSS feeds gated in `list_recent_translated_chapters`, public Library uses `published_chapter_count`/`last_published_date` from list_books, comments on unpublished chapters 404, public EPUB generates published-only and regenerates when a scheduled chapter crosses its publish time (version basis = max(modified_date, latest_published_at)).
- **UI**: PublishMenu chip (Draft/Scheduled/Published + publish-now/schedule/unpublish) in both editors' headers (`web/frontend/src/components/PublishMenu.jsx` — note `localIso()`: never use `toISOString()`, UTC breaks the naive-local comparisons); draft/scheduled chips on Books chapter rows; batch **Publish** action on Books with `BatchPublishModal` (start time + stagger interval).

### Reader error reports
Readers report translation errors from the Reader toolbar (Flag icon) or the
public book page; the admin triages them at **/error-reports**. `error_reports`
(migration 21): `book_id`, `chapter_number` (**NULL = book-wide**), `report_type`,
`quote`, `problem`, `suggested_fix`, `reporter_email`, `status`
(new|reviewed|resolved|dismissed), `ip`/`user_agent` (the comments precedent, not
the recommendations one — an abusive reporter has to be identifiable).

- ⚠️ **The optional `quote` is the whole point.** A chapter number alone costs a
  full re-read to act on; a quoted string becomes a Chapter Editor deep link
  (`/books/{id}/chapters/{n}/edit?search=<quote>&searchScope=translated`, the same
  params `GlobalSearchModal` builds), so the admin lands on the reported wording.
  `SelectionReportButton.jsx` makes it nearly free: highlight prose in the reader
  and a "Report this" pill appears over the selection, pre-filling the field.
  Reporting with no selection works exactly as well — the pill is a shortcut into
  the same modal, not the way in. The pill binds to `bodyRef` (the prose subtree),
  **not** `contentRef` (the scroll container), and uses `onMouseDown` because a
  `click` would collapse the selection first.
- **`report_type`** — wrong_term | mistranslation | typo | formatting |
  missing_text | other. Enforced server-side (`REPORT_TYPES`) and mirrored in
  `ReportErrorModal.jsx` / `ErrorReports.jsx`; the "wrong name/term" class is the
  one that maps onto the entity-correction tooling.
- **Public POST** `/api/public/error-reports` (`web/api/error_reports_public.py`,
  both processes) uses the **comments** guard set, not the recommendations one:
  `origin_check` plus 3/10min and 10/hour per IP, then Turnstile. Private books and
  unpublished chapters 404 exactly as the rest of the public API does, so the
  endpoint is never an oracle for drafts. Gates run *before* the captcha
  round-trip; the rate limiter is in front of everything.
- **Kill switch**: `error_reports_enabled` (settings.json, Settings → Reader error
  reports). Read live per request, and `GET /api/public/error-reports/enabled`
  (via `hooks/useErrorReportsEnabled.js`, one shared query key) hides both entry
  points rather than offering a form the server will refuse.
- **Admin**: `web/api/error_reports_admin.py` (`/api/error-reports`, admin process
  only) + `pages/ErrorReports.jsx`, modelled on the Recommendations queue —
  status tabs, admin notes, delete, and a `reports` nav badge on `new`.
- The chapter picker in the modal is a local themed component, **not**
  `components/ComboBox.jsx` — that one is hard-styled dark/admin and commits free
  text, while this needs the reader's light/sepia themes and a chapter *number*.
  Both host pages pass the `chapters` array they already hold, so the modal fetches
  nothing.
- Covered by `tests/test_error_reports.py` (which stubs `turnstile.verify` — the
  suite must never make a live siteverify call).
- **Auto-fix** (`web/services/report_autofix.py`, added 2026-11-18): the admin queue's
  **Auto-fix** button sends the report, the whole chapter (numbered `S`/`T` lines), the
  chapter glossary (gender, point-in-time notes) and the book's footnote conventions to
  `error_report_fix_model` (default `claudecode:claude-opus-5-5`, Settings → Grammar &
  Polish). The model answers `fix | no_change | unclear | needs_other_tool` plus
  find/replace **edits** inside one numbered line (`\n` in `replace` splits a line; whole
  line → `""` deletes it), new **footnotes** (`{line, anchor, source_term, body}`, the
  火器 → "gunpowder weapons"[n] case), and **gender** corrections. **Nothing is written
  until the admin applies**: the validated proposal is stored on the report
  (`error_reports.autofix_status/autofix_result`, migration 36), previewed as word diffs,
  and applied in whole or in part (`POST /api/error-reports/{id}/autofix[/apply]`).
  Apply records the pre-fix text as a `manual` chapter revision, saves through
  `save_chapter`, places footnotes with `add_footnote` + `rerender_chapter_footnotes`,
  applies chosen genders via `set_entity_gender(author='human')`, and resolves the report
  with the explanation as its notes. A term **rename** is never applied here (book-wide
  `--substitute` job) — it comes back as `other_action` advice.
  - The model sees **clean prose** (`strip_footnotes`); markers are re-rendered from the
    table. An edit that would orphan an existing footnote (rewrites its anchor) is
    rejected. ⚠️ A chapter whose rendered footnotes are **not in the table** (pre-migration
    inline footnotes — 51 chapters existed on 2026-11-18, mostly books 42/54/56) is
    edited with markers in place, keeps its definition block verbatim, and gets no new
    footnotes; a chapter mixing tracked and untracked ones is refused (any save would
    drop the untracked) — run `backfill_footnotes.py --book-id N`.
  - The proposal is pinned to the chapter's `translation_date`; apply on a changed
    chapter is a 409 ("re-run").
  - **Research**: with a claudecode/codex model the read-only MCP server is attached
    (`research_kwargs`, same shape as `TranslationEngine._mcp_tools_kwargs`, scoped to the
    report's book up to its chapter, 10 turns; `mcp_tools_section` takes a `task` phrase).
    Switch: `error_report_fix_research` (default on). Server down → runs without tools.
  - Tests: `tests/test_report_autofix.py` (fake provider, no live model).

### Country geoblock (`web/services/geoblock.py`, added 2026-10-29)
Settings → `geoblock_countries` (comma-separated ISO codes, blank = off; normalised to
`CN,RU` on save, a bad code is a 400) and `geoblock_message` (blank = "This site isn't
available in your region."). Read live per request by `GeoblockMiddleware`, which exists
**only in the public process** — the admin site is never blocked.
- The message is **Markdown, one block per line** — a paragraph (`[text](mailto:…)`,
  `*em*`, `**strong**`, `![alt](src)`) or a `#`–`###` heading, which replaces the page's
  site-name `<h1>`; lists etc. flatten to a paragraph. Bare emails/URLs link themselves
  (`geoblock.render_message`: escape → python-markdown → bleach, http/https/mailto only →
  `linkify`). Not the Reader's pipeline — the block page ships no JS. The JSON `detail`
  keeps the text as typed.
- ⚠️ **Images the message shows are exempt from the block** (`message_image_paths`: the
  path of each `<img src>`, image extensions only, host not checked) — otherwise a blocked
  visitor's browser gets the 403 page for the image too. Stock image: `401.png` in
  `web/frontend/public/`.
- The country is Cloudflare's `CF-IPCountry` header. No header (direct to origin, tests,
  tooling) = never blocked; `T1` = Tor, `XX` = unknown, both blockable. Best effort only.
- A blocked visitor gets **403** everywhere: a self-contained HTML page (no SPA assets) or
  JSON `{detail, geoblocked: true}` under `/api/`, always `no-store`. Exempt:
  `/api/health` (watchdog), `/api/public/comments/unsubscribe`, and the message's images.
- ⚠️ Apache's `mod_cache_disk` serves `/api/public` from disk without asking us, so while
  any country is blocked those responses carry `Vary: CF-IPCountry` — a blocked country
  misses the cache instead of getting a stored chapter. Spaces CDN objects (covers, EPUBs)
  are outside this; a Cloudflare WAF country rule is the hard version.
- Tests: `tests/test_public_app.py::test_geoblock_*`.

### Automated source scraping (`scrape_sync.py`, `scrape_worker.py`, added 2026-10-26)
Raw chapters are scraped by a separate service on a residential IP (a home server —
data-center IPs get endless Cloudflare challenges; code in `~/scraper/`, client
`scraper_client.py`, copied verbatim from `~/scraper/client/`). The scraper runs **one
job at a time**, so t9 owns the lane:

- **Docker** (`compose.yaml`): `--profile scraper` adds the scraper itself
  (`ghcr.io/spiramirabilis/t9-scraper`, state in `data/scraper/`, noVNC on
  127.0.0.1:6080) and `t9-scraper-worker` (`scrape_worker.py`, `network_mode:
  service:t9`); `--profile scrape-worker` is the worker alone, for a scraper on
  another machine. The image sets `T9_DOCKER=1`, which makes the `scraper_url` default
  `http://scraper:8787` (else `http://127.0.0.1:8787`; `settings_store.DEFAULT_SCRAPER_URL`).
  Tests: `tests/test_docker_scraper.py`.
- **`t9-scraper.service`** (`deploy/`, user unit) runs `scrape_worker.py`: a loop that
  keeps **at most one** toc/chapters job on the scraper, persisting the scraper job id
  on submit (a restart resumes polling, never resubmits). It also runs the daily sweep
  at each of `scrape_sweep_hours` (05/13/21 server time = UTC) and translation auto-starts. Standalone, not a thread in the
  admin app, so admin restarts never interrupt a backfill. `--status` prints the lane;
  the admin UI reads its heartbeat from `logs/scrape_worker.json`.
- **Tables** (migration 26): `book_scrape` (per book: `mode` off|queue|auto, `auto_gap`,
  `number_offset`, the cursor, the last TOC read, hold/failure state, `run_options`) and
  `scrape_tasks` (the lane; kinds `toc`, `chapters`, `autostart` — the last never
  touches the scraper). Repo: `db/scrape_repo.py`.
- **Order** = priority then age: TOC checks (10) → catch-ups for auto books (20) →
  catch-ups for queue books (30) → backfills (40). Every chapters task is a chunk of
  ≤ `scrape_chunk_size` (50); finishing one queues the next behind anything more
  urgent. Backfills are also sent with the scraper's `priority: "low"`.
- ⚠️ **The cursor is a URL, never a count or TOC position** — the source URL of the
  last chapter ingested (`sourceUrls[0]` = the TOC entry's `url`); catch-ups scrape
  with `fromUrl` = the first entry after it. Sites insert/delete notice "chapters"
  mid-TOC. A cursor that vanishes from the TOC **holds** the book (relink).
  ⚠️ **Paginated single-document sites break `sourceUrls[0]` = TOC URL** (52shuku: TOC
  `book.html?chapter=N`, chapters on `book_N.html`, 1–2 starting per page).
  `align_to_toc` tags such a chapter with `tocUrl` = the next TOC entry (from the batch's
  `fromUrl`) carrying the same 第N章, and `entry_url()` is what the cursor, the chain, the
  backwards check and retry dedup use. Without it, book 166 (2026-11-13) dropped every
  3rd–4th chapter and stopped after its first chunk with a page-URL cursor.
  ⚠️ **A batch that ends before its own `fromUrl` is rejected whole and holds the book**
  (`batch_behind_request` / `reject_backwards_batch`): nothing queued, cursor unmoved, no
  follow-on chunk. The next chunk starts after the batch's last URL, so trusting such a
  batch loops forever — book 165 on 2026-11-11: the scraper's jpxs123 book-text path
  answered every `fromUrl` past ch1598 with the same ch1598–1644 run (678 chunks, 32k
  queue rows). A held book's TOC checks never start a catch-up.
  ⚠️ **A link is checked by content before anything is skipped** (`cursor_unverified`,
  migration 35): a manual or auto link marks the cursor unverified, and the next
  catch-up starts *at* the cursor entry. `ScrapeEngine.verify_cursor` never queues that
  chapter, but requires its text among ours (`chapter_text_held`: saved or queued,
  ±10 numbers, ≥60% of its long lines); otherwise it holds the book. A link says "our
  chN is entry X", and a repeated or skipped 第N章 upstream makes that wrong — book 166
  (2026-11-16) repeats 第231章, our renumbered second copy was ch232, and a relink at
  "第232章 = ch232" silently skipped the source's real 第232章. Clearing the hold =
  continue anyway (it clears the flag). A URL repeated within
  one batch **with the same text** is queued once (different text = two chapters
  that start on one page, both queued).
- **Changing a book's source URL** (`update_book`, any caller → `scrape_sync.on_source_url_changed`)
  drops the stored TOC, the link/cursor, holds and warnings, and withdraws open
  toc/chapters tasks (a job in flight is cancelled and its result discarded via
  `options.discard`). With mode queue/auto a forced TOC check of the new source is
  queued — it auto-links by title and catches up like Check Source Now. Unplaced
  entries and `number_offset` are kept. A URL differing only in scheme/`www.`/trailing
  slash is not a change (`url_key`).
- **Numbering**: 第N章 parsed from the title + `number_offset` (set by linking).
  (twkan prefixes every title with its *TOC position* — `342.第341章 …` — so the
  position and the author's number can differ; numbering follows 第N章.)
- **Unnumbered entries** in a numbered TOC (`341.十里坡案小结`) are never silently
  dropped (`ScrapeEngine.sort_unnumbered`): Jev (`chapter_triage.classify_chapter`,
  threshold `jev_conflict_confidence`) classifies the scraped text — a confident
  `filler` is skipped and logged ("skipped author's note(s): …"); `story`, unsure, or
  Jev unavailable → **parked** in `book_scrape.unplaced` (JSON, text kept;
  `unplaced_pending` counts them — migration 27), which blocks auto-translate and
  lights the nav badge. The Source modal offers per entry: **discard**; **append** to
  chapter N (default: the chapter it followed) — a queued chapter's content just
  grows, a saved chapter is re-queued with the extra appended and its stored source
  set to *exactly* the queued text, so the retranslation passes the conflict check
  silently; or **queue** as its own free chapter number. Resolved by
  `scrape_sync.resolve_unplaced` (`POST /api/books/{id}/scrape/unplaced/{item_id}`).
  Decided entries are kept without text (newest 50) so a retry never re-parks one.
  ⚠️ No decimal/inserted chapter numbers: `chapter_number` is an integer identity
  across ~15 columns, URLs, comments and `n±1` arithmetic (`notes_as_of(n-1)`, reader
  prev/next). If in-between ordering is ever needed, add a separate sort key + label.
  **Everything the source lists is queued, in source order** (2026-10-27): a repost
  (book 137 listed 第119/120章 twice), a volume restarting at 第1章 (book 17), a
  catch-up chapter whose number we already hold — each goes in under its own number,
  and collisions/renumbering are settled downstream (the translation-time conflict
  check, or by hand in the queue). Skipping them used to lose content silently. The
  sequence follows the source, so after a restart the cursor number counts on from 1.
  They raise **warnings, never a hold**: `book_scrape.warnings` (migration 28), shown in
  the Source modal (Dismiss = `clear_warnings`) and on the Scraping page, plus the task
  summary and a red activity line. Only a vanished cursor sets `hold_reason`.
  The one thing never queued twice is the *same* chapter: a URL this task already queued
  before a retry (`result_summary.added_urls`), and — in a **backfill** only — a held
  number whose stored source title matches (`title_key`, via `source_titles_at`; a held
  number with no title to compare is skipped with a warning). twkan's anti-scrape
  `secCanvasCount` lines are **not** an anomaly (the scraper recovers their text);
  they're only tallied as `canvas_lines` in the task summary.
- **Auto-translate** (mode `auto`, after a catch-up chain that added rows): no hold,
  book not already running, and newest queued − newest translated ≤ `auto_gap`
  (default `scrape_default_gap`, 10 — the backstop for a book stopped on purpose).
  Starts via `t9_client` → `POST /api/queue/process-next` with `no_review` (per-book
  toggle, default on), `auto_process`, and the model from
  `scrape_sync.auto_translate_model`: the book's override
  (`book_scrape.run_options.translation_model`, Source modal) else the global
  `scrape_translation_model` (default `claudecode:claude-opus-5-5`, Settings → Scraping).
  ⚠️ Deliberately **not** the model of the book's latest chapter (the original rule,
  dropped 2026-10-26): a book resumed after a break would inherit whatever weaker
  model was current when it stopped. Override per book only to pick a lesser model on purpose.
- **Job slots**: the worker no longer counts slots. An eligible book is handed to the
  admin's **start queue** at once (`process-next` with `source: "scrape"`): 200 =
  started, 202 = waiting for a slot (task finishes `done` with
  `result_summary.queued`). Scrape starts use the whole cap and wait first come, first
  served, behind priority starts only (`scrape_reserved_slots` is gone, 2026-10-28).
  Eligibility (`scrape_sync.autostart_eligibility`) is re-checked by the start queue
  when the start reaches a slot, so a book held or switched off while waiting is
  dropped (logged). Only an unreachable admin or a failed hand-off is retried by the
  worker, every `AUTOSTART_CHECK_SECONDS`.
- **Failures**: retry after 30 min / 2 h / 8 h (chapters jobs resume via `retry`;
  a failed job's partial result is ingested first), then the book's
  `consecutive_failures` climbs; at 3 the sweep skips it until a manual check.
  An HTTP error on submit (unsupported site) fails at once. A job **blocked** on a
  challenge holds the lane; the scraper itself pings (ntfy) with the noVNC link, the
  Scraping page shows it.
- **Blocked-job callback**: every job is submitted with `notify_url` =
  `scrape_notify_url` (this admin site's `POST /api/scraper-notify`),
  `notify_kind="json"` and `notify_secret` = `SCRAPER_NOTIFY_SECRET` (.env, re-read per
  call) — only when both are set. The scraper signs the notice: `X-Scraper-Signature:
  t=<unix>,v1=<HMAC-SHA256(secret, "<t>.<raw body>")>`. The endpoint sits outside
  session auth (`web/auth.py::_ALWAYS_PUBLIC_PREFIXES`), verifies with
  `scraper_client.verify_signature` against the **raw** body (5-min tolerance; no
  secret configured → every POST is 401), matches the task by `jobId`, marks it
  blocked, and writes a red `scrape_blocked` activity line ("Scrape (Book): blocked on
  a Cloudflare challenge …") broadcast over the WS. The noVNC link is the **scraper's
  own `vncUrl`** (signed in the notice; also in a blocked job's status) — it knows its
  address, `…/vnc.html?autoconnect=1&resize=scale`; `scraper_vnc_url` is only the
  fallback for a scraper that sends none (neither = no link). It's carried as an
  activity entity `{label, href}`, which `Dashboard.jsx::ActivityEntry` renders as an
  external `<a>`.
- **UI**: Books → Actions → **Source Scraping** (`SourceModal.jsx`: mode, gap, offset,
  TOC browser to link and backfill, recent tasks) and **Check Source Now** (the daily
  check, now — `reason="forced"`); `/scraping` page (lane, queue, all books, recent)
  with a `scrape` nav badge (blocked job + held/failing books); Settings → Scraping
  (`scraper_url`, `scrape_engine` blank|patchright|extension, hour, chunk, gap, kill
  switch `scrape_enabled`; `SCRAPER_TOKEN` in `.env`, re-read by the worker per call).
- **Rollout**: `scrape_rollout.py check [--wait]` queues a read-only TOC read per
  candidate book (supported site, not completed/dropped, `--skip` ids) — confident
  title matches link themselves, no mode changes; `report [--json plan.json]` suggests
  auto/queue/review per book; `apply plan.json [--yes]` links and sets modes.
- **Supported sites come from the scraper** (`GET /supported_sites`, a sorted array of
  domains), re-read daily by the worker into `logs/scraper_sites.json` (last good list
  kept on failure, retried hourly; Scraping page → Refresh = `POST
  /api/scrape/sites/refresh`). The sweep skips books on unlisted sites. A **newly
  listed** site onboards its unlinked, unfinished books with a read-only TOC check
  (`reason="onboard"`, priority 35 — after catch-ups, before backfills); title matches
  link themselves, modes stay off. The first read ever onboards nothing. The rollout
  script takes its default `--sites` from the same endpoint. Tests: `tests/test_scrape_sync.py` (fake
  scraper that asserts one-job-in-flight), `tests/test_scrape_api.py`.

### NovelUpdates posting (`nu_sync.py`, added 2026-10-29)
New published chapters are posted to NovelUpdates (NU) automatically. NU has no API: the
scraper (t9-scraper @ b4dd33b) drives a logged-in browser and exposes each step as a
`POST /nu/*` job — see `novelupdates-t9.md` for its contract. T9 owns the rest.

- **A separate lane**, not new kinds in the scrape lane (that one hard-codes toc/chapters,
  counts failures on `book_scrape`, and needs a book per task). `NuEngine` is ticked by the
  same `scrape_worker.py` loop, keeps **one NU job in flight**, persists the scraper job id
  (a restart resumes polling, never reposts), kill switch `nu_enabled` (default **off**).
  `submit_nu` posts via the client's `_req` — the client's `nu_*` helpers block.
- **Tables** (migration 32, `db/nu_repo.py`): `book_nu` (per book: `mode` off|auto,
  `state`, slug/url, **`start_chapter`**, candidates, series draft + dry run, first/last
  release, `hold_reason`), `nu_releases` (one row per chapter, `UNIQUE(book_id,
  chapter_number)`, moved by `renumber_chapter`), `nu_tasks` (the lane; `book_id` NULL for
  `sync`/`vocab`).
- **States**: untracked → searching → active (found, in our group) | linked (found, not
  ours) | needs_review (near misses: a human picks or declares it new) | new_series (draft →
  dry run → submit) → series_submitted → *release-search finds its id, first chapter posted
  by id* → first_release_sent → active (slug seen in a group sync; syncs start
  `nu_approval_wait_hours` after the first release, every `nu_group_sync_hours`).
  `linked` books post their first chapter ≥ start automatically. `mode` only gates posting.
- ⚠️ **`start_chapter` is the baseline**: nothing below it is ever auto-posted — >1,000
  releases were posted by hand before this existed, and the scraper's duplicate check only
  reads the first page of a series' release table. The UI prefills it
  (`nu_sync.suggested_start`) with **1** only where NU confirmed the series isn't ours
  (`NOT_OURS_STATES`: linked, new_series, series_submitted, first_release_sent — c1 opens
  it, the rest follow approval), else with the next chapter to be published. A book not
  looked up yet gets the safe default: enabled before its search, a 1 would re-post a
  hand-posted backlog once the search found it ours.
- **Posting**: the lowest *published* chapter ≥ start with no done row (`sent`/`exists`/
  `manual`), one task per book at a time (strict order; gaps skipped, never invented),
  `nu_release_spacing_seconds` apart (2 s here). A finished job re-plans at once, the worker
  polls an NU job every 3 s and sleeps only until the next task is due, so a backlog runs at
  the scraper's own pace (~20-30 s/release). Label `c<N>`, link
  `{SITE_BASE_URL}/library/read/{id}/{n}`, `date` only when published before today. No
  publish hook exists, so polling is how a scheduled chapter going live is noticed. Private
  books hold (`not_public`); no `SITE_BASE_URL` holds the lane.
- **Batches** (scraper ≥ 93e635c, `POST /nu/releases/batch`): an `active` series' due chapters
  go out as one `release_batch` task of up to `nu_batch_size` (50, the scraper's cap), oldest
  first, so books interleave on the lane batch by batch. A batch stops at the backlog budget
  (`_backlog_budget`) — order is never broken. First releases, dry runs, resends and a batch
  of one stay on the single endpoint. Result entries are applied one by one through
  `_release_failed` (the single path's classifier): a hold (check NU / refused / bad series /
  login) stops the series and leaves `not_attempted` chapters queued; a transient entry
  failure resends the rest as a new batch after 30 m / 2 h / 8 h, then holds `failing`. A
  job-level failure (nothing posted) retries the same list; the scraper's log answers
  `already_submitted` for anything that went out.
- **Backlog rate limit** (migration 33): NU auto-approves some releases and queues others for
  manual review. Observed 2026-10-29: B15 c1017–1022 (new chapters, top of B15's feed but
  beyond the site feed's 400) were auto-approved at once; B8 c689–723 (old chapters, ~390th
  in B8's feed) went to the manual queue. **NU's rule is not known**: Cloudflare analytics
  (feeds are `cf-cache-status: DYNAMIC`, never cached) showed *no* request from NU — no feed,
  no chapter page — around B15's approvals, and no NU fetcher could be identified in 8 weeks
  of logs. NU's own FAQ: it **polls each group's RSS feed every ~20 minutes** and
  auto-approves a release whose feed item names the series (category or title, as NU knows
  it — hence the `nu_title` `<category>` on every item) with correct numbering; anything
  else goes to the moderators. Until 2026-10-29 our WordPress-era feed URLs were broken
  (`novels.boondollars.com/feed/rss-chapters` → the Library page, `www…/feed` → a 404 on
  the reader), which may be why no poller shows up; they now 301 to the site feed (story
  feeds to their book's feed — `deploy/novels-redirects.conf`, and `/feed` on the reader
  in `FeedRedirectMiddleware`). Which feed URL NU holds for us is still to be confirmed with
  NU. The limit uses book-feed recency as a proxy for "old chapter". A chapter outside
  `nu_feed_window_book` (100; `nu_feed_window_site` > 0 additionally requires the site feed)
  is **backlog**: `nu_releases.backlog = 1`, capped at `nu_backlog_limit` (150) per book and
  `nu_backlog_limit_all` (0 = off) across books per rolling `nu_backlog_window_hours` (8);
  queued backlog tasks count toward the cap. A book at its cap just waits
  (`book_nu.rate_limited_until`, shown on the page/modal), no hold, no alert. In-feed
  (new) chapters are never limited. Membership uses `feed_keys()` — the feeds' own query.
- **Associated names** (scraper ≥ 67567c9, `POST /nu/associated-names`, merged — others'
  names kept): a `linked` series (someone else created it) gets a `names` task adding our
  English title and both scripts of the raw title (`names_to_add`) **before our first
  release** — so NU's bot can match our feed items and search finds either script. It never
  blocks posting: a names task that has failed once (or for good) lets the release go; a
  "didn't save as sent" alerts for a look at the series page. Any book with a slug can run it
  by hand (modal → *Add our names on NU*, `POST /api/books/{id}/nu/names`); active series
  don't get it automatically.
- **Holds stop one book until a human clears them**: `check_nu` (submit may have gone
  through — resolve the release as *On NU* or *Resend*, which sends `force`), `refused`,
  `bad_slug`, `failing` (transient errors after 30 m/2 h/8 h backoff), `approval_timeout`
  (`nu_approval_timeout_hours`). A scraper login/config error holds the **whole lane**
  (`logs/nu_hold.json`, cleared on the NovelUpdates page).
- **Alerts** (`nu_alerts.py`, once per hold): red `nu_error` activity line, email to
  `nu_alert_email` (blank = `EMAIL_FROM`, `email_log.kind = nu_alert`), ntfy to
  `nu_ntfy_url` (token `NU_NTFY_TOKEN` in `.env`). Never raises.
- **Search** uses `source_title` in both scripts (`trad_simp.to_traditional`, s2t — NU's
  search doesn't convert). No original title → `needs_review`. **Find all on NU** = one
  group sync + a search for every public book not yet looked up; read-only.
- **`backfill_nu_titles.py`** fills `books.nu_title` in bulk with the same search (group
  sync first, waits out the lane's own job): dry run → reviewed JSON → `--apply`, which
  also records the series for books the lane hasn't looked up (`--no-link` = titles only).
  Near misses list candidates and propose nothing. Writes via `set_book_nu_title`
  (no `modified_date` bump).
- **New series**: `build_series_draft` maps book tags onto NU's genre/tag names
  case-insensitively (vocabulary cached in `logs/nu_vocabulary.json`, refreshed weekly),
  lists the rest as `unmatchedTags`; **submit is refused unless this exact draft dry-ran**
  (`draft_fingerprint`). A submitted series has no public page until approved, so the lane
  looks it up by its submitted title on the add-release form (`release_search` task,
  `POST /nu/release-search`, scraper ≥ 19746ff; retried `RELEASE_SEARCH_TRIES` × 5 min,
  ambiguous → `candidates` for a human pick, still missing → alert) and stores the id in
  `book_nu.nu_series_id`. The first chapter then posts by `seriesId` + `seriesTitle`
  (`pending_title`): automatically on Auto, or the **Post c1 now** button
  (`post_first_release`, any mode). A pending id the Series box doesn't offer holds the
  book (`bad_slug`). "I posted c1 by hand" stays as the fallback.
- **`GET /api/public/nu-tags.json`** (both processes, public-library gated) serves NU's
  genres and tags from that cache (`nu_sync.public_vocab_json`: `{source, fetched_at,
  genres, tags}`, `{"id", "name"}` entries sorted by name, one per line), 404 before the
  first fetch, ETag + 5-min cache.
- **UI**: `/novelupdates` page (nav badge `nu`), Books → Actions → NovelUpdates
  (`NovelUpdatesModal.jsx`), Settings → NovelUpdates. API `web/api/nu_api.py` (admin only).
- Tests: `tests/test_nu_sync.py` (fake scraper asserting one NU job in flight),
  `tests/test_nu_api.py`.

### Queue Processing
- Batch processing of multiple files/chapters
- Resume functionality for interrupted translations
- Metadata preservation for book/chapter association
- **Per-chapter instructions** (`queue.chapter_instructions`, migration 37, added
  2026-11-19): free text attached to one queued chapter from the Queue page (notebook
  icon on the row → inline editor with presets; `PUT /api/queue/{id}/instructions`,
  blank clears, ≤4000 chars). `generate_system_prompt(chapter_instructions=…)` appends
  it **last**, after the RETRANSLATION NOTE, as `INSTRUCTIONS FOR THIS CHAPTER` — it
  overrides the general guidelines but never the response format. Reaches every chunk
  and both two-pass passes, on the web runner (`queue_api._setup_job`) and CLI
  `--resume`. The point is a chapter models refuse: it is released back to the queue on
  failure with its instructions intact, the editor adds e.g. "leave that passage in the
  original language", and re-runs it. Editable while processing (applies next attempt).
  Deliberately **not** `retranslation_reason`: a row carrying one is treated as a
  retranslation, which turns off sequence inference and the conflict sequence slide.
  Tests: `tests/test_queue_chapter_instructions.py`.
- **Chapter number of an item queued without one** (2026-11-18) = its place in the run
  it was queued in, never max + 1 (a rescrape of an earlier stretch must continue
  *that* stretch). Batch importers (EPUB, FB2, directory, batch upload): an
  unparseable title/filename takes the previous chapter's number + 1
  (`queue_sequence.next_in_sequence`); only a batch's first item falls back to its
  position (`start_chapter` for batch upload).
  **A parsed number is questioned too** (`queue_sequence.resequence_batch`, same four
  importers, run in reading order before any sort and before the on_conflict check):
  in 50, 51, "40", 53 the "40" is queued as 52 when it has neighbours on both sides
  leaving exactly that one slot, the slot is free (book and batch), "40" collides
  with a saved/queued chapter or another batch item, it isn't a retranslation, and
  its text is not a repost of what it collides with (`is_repost` — ≥ half the lines
  shared, the same predicate the translation-time sequence slide uses; unreadable
  existing text = no renumber). The row's metadata keeps `renumbered_from`, and one
  activity line lists the moves. ⚠️ Never applied to the scraper — it queues the
  source's own numbers on purpose and its backfill dedup is keyed on them.
  Single items (`add_to_queue`, e.g. paste/single upload): previous item of the same book + 1 if it was queued within
  `QUEUE_SEQUENCE_WINDOW_SECONDS` (10, `db/queue_repo.py`) and neither side carries a
  `retranslation_reason`; otherwise NULL, settled at save time (the model's
  `chapter`, else 1, and the pre-translation conflict check is skipped for NULL).
  Tests: `tests/test_queue_sequence_number.py`.

### Entity notes and gender (model-updatable, versioned)
An entity's `note` is standing guidance injected into every prompt that mentions the entity (`entities_inside_text` attaches it). The model may **write a note on any new entity** — as many per chapter as it judges useful — and may **update a note on an entity it already knows** whenever a fact in it has moved on: an age after a time skip, a cultivation realm after a breakthrough, a rank/sect/office after a promotion or defection, a shifted allegiance. A stale note is worse than none, because every later chapter is translated against it.

The **same channel corrects an entity's `gender`** (2026-09-15), for the categories the book tracks gender on. It is mostly for mistakes: source-language pronouns are frequently absent, so an early chapter's guess can be wrong, nothing in the prose shows it the way a wrong name would, and every later chapter is translated against it.

- **Channel**: a top-level `note_updates` object in the response JSON, a sibling of `entities`, keyed by the untranslated entity text: `{"陈元": {"note": "complete replacement", "gender": "female", "reason": "why"}}`. Both fields are optional and independent — an entry may carry either or both; one carrying neither is dropped. Kept separate from `entities[...]["note"]`/`["gender"]` because the model re-emits known entities routinely; the precedence rule still stands (now in `ui.py::_write_entity_note` / `_write_entity_gender` rather than a SQL COALESCE), so a value volunteered on the entity channel can never clobber a recorded one — it may only fill a blank.
- **Rules are injected from code**, not the prompt corpus — `generate_system_prompt` appends the ENTITY NOTES section and `_build_response_template` adds the `note_updates` example. Per-book templates are frozen copies, so a prompt-file-only feature would reach only books created afterwards. `providers/gemini_provider.py::_create_response_schema` carries the channel too (structured output would otherwise make it unusable).
- **Guards** (`TranslationEngine.validate_note_updates`): the key must already be an entity of this book (the channel cannot create entities), no-ops and empty notes are dropped, notes cap at 500 chars, at most **5 updates per chapter** (`NOTE_UPDATE_MAX_PER_CHAPTER`, counted per *entity*, not per field; sized for a time-skip chapter that ages several characters at once; new-entity notes are uncapped), and a note losing >50% of its length is flagged `shrink` for the audit UI. A **gender** is additionally dropped unless its category is in the book's `gendered_categories` and its value is one of `male`/`female`/`neutral`; the note half of the same entry still applies when the gender half is refused. None of this blocks a bad rewrite — versioning does.
- **Two application paths**: with entity review on, updates ride the `entity_review_needed` handshake as their own section (old note vs proposed, editable, with a gender picker on entries that propose one, reject per row; an edited note or a changed gender is attributed to `human`). Clearing the picker declines the gender half and keeps the note. With `no_review`, validated updates apply immediately and are audited afterwards. Skip Review applies none.
- **Everything is versioned**: `entity_note_revisions` (migration 18) stores previous_note/new_note/author(`model`|`human`|`script`)/chapter/reason/shrink; `entity_gender_revisions` (migration 20) is its twin for gender, minus `shrink`. Endpoints: `GET /api/entities/note-revisions?book_id=&entity_id=`, `POST /api/entities/note-revisions/{id}/revert` (the revert is itself recorded), and the same two under `gender-revisions`. UI: one "Recent note & gender changes" panel on the Entities page, both feeds merged on one timeline.
- ⚠️ **`db/entities_repo.py::set_entity_gender` is the only sanctioned write to a gender that already exists.** `add_entity` (on a row that already exists), `update_entity` and `update_entity_by_id` divert a `gender` argument to it (`gender_author`/`gender_chapter`/`gender_reason`), and `ui.py::_write_entity_gender` handles the entities-channel writes during translation. An entity's *first* gender, written inline by the INSERT that creates the row, records no revision — the feed is for changes somebody might want to disagree with. `tests/test_entity_gender_updates.py` guards ui.py against a direct `gender = ?` UPDATE.
- **Gender is deliberately NOT point-in-time.** There is no `genders_as_of` and no rewind on retranslation: the current gender is the only truth. A character who genuinely changes gender in the story (book 85's ch59 transformation) is handled by correcting the record and recording what they were before, and why, **in the note** — which *is* chapter-versioned and does rewind.
- ⚠️ **`db/entities_repo.py::set_entity_note` is the only sanctioned note write** and nothing may bypass it, or the history stops being reconstructable. `add_entity`, `update_entity` and `update_entity_by_id` divert a `note` argument to it (with `note_author`/`note_chapter`/`note_reason`), `ui.py::_write_entity_note` handles the entities-channel writes during translation (creation included — that used to be a raw INSERT with the note inline), and `substitute_in_entity_notes` records as `script`. Never add a `note = ?` UPDATE anywhere else; `tests/test_entity_note_precedence.py` guards ui.py against exactly that.
- **Creation is a revision too** (`previous_note IS NULL`), which is what makes point-in-time reconstruction possible: `notes_as_of(book_id, chapter, entity_ids=None)` → `{entity_id: note_or_None}`, the glossary as it read at the **end** of that chapter. It rewinds to the `previous_note` of the earliest revision made after that chapter; revisions with no chapter (hand edits, script sweeps) belong to the present and are not rewound; `entities.origin_chapter` acts as a floor so an entity that didn't exist yet reports no note. Legacy caveat: notes written before migration 18 have no creation row, so their earliest recorded state is the first revision's `previous_note` (book 90's pre-ch243 note history is genuinely unrecoverable).
- **Retranslation gets the notes of its own time**: `TranslationEngine.apply_historic_notes` rewinds the run's entity snapshot to `notes_as_of(book_id, chapter)` before the prompt is built, so retranslating ch34 doesn't feed it ch300 facts. Gated by one indexed check (`has_note_revisions_after`), so a new head chapter is a no-op. Entity *translations* are never rewound — renderings must stay consistent book-wide. A run whose notes were rewound also has its `note_updates` **suppressed**: its view of the notes is stale, so an update from it would regress the live note and would land out of chapter order in the history the rewind depends on.
- **`get_entities.py` reads the glossary at a point in time**: `--origin-chapter 1-20` shows notes as they read at ch20 (`--as-of-chapter N` to set it explicitly, `--current-notes` to opt out), and the chapter filter matches entities whose *note changed* in the range as well as those introduced in it — tagged `note updated chN` in the output, `--origin-only` for the old behaviour. Without this, reviewing ch240-260 missed every long-lived entity whose guidance moved during it.
- **Kill switch**: `entity_note_updates` in settings.json (default on, Settings → Entity Notes) — one switch for both halves of the channel.
- Two-pass books do this in pass 1 (`extract_entities(..., return_note_updates=True)`), applied before pass 2 builds its prompt so pass 2 sees the corrected note.

### The response contract is code-owned (`prompt_contract.py`)
The JSON shape the translation model must return is **not** in the prompt corpus. It is assembled by `prompt_contract.response_contract_section()` and appended by `generate_system_prompt` as a `RESPONSE FORMAT:` section, exactly the way ENTITY NOTES is — and for the same reason: `books.prompt_template` is a **frozen copy** taken at book creation, so anything stated only in prompt text runs stale forever. When `note_updates` shipped, 44 of the 67 stored prompts never learned about it.

- **Code-owned**: the `++++ Response Template` block, "Output must be valid JSON…", the entity-key rule, the `"exact"`/`"similar"` explanation, the per-entity field list, and the entity-`note` bullets. **Stays editable**: CRITICAL RULES, TRANSLATION GUIDELINES, `{{ENTITY_CATEGORIES}}`, what-counts-as-an-entity, and BOOK-SPECIFIC NOTES.
- ⚠️ **`last_chapter` is stamped in code, never requested** (2026-09-17). The contract used to require it on every entity ("always set to the current chapter number") and the glossary block restated it on every entry it showed — a field the model could only copy back from what it had been told, billed both ways, and wrong whenever it echoed the worked example's number instead. It is now written from the chapter the run settled on (`translate_chapter` after its chunk loop, `extract_entities` for two-pass, `ui.py` before the entity save, `import_translation`), and a value a model volunteers anyway is overwritten. Dropping it from the PRE-TRANSLATED ENTITIES block took ~11-19% off that block (measured: books 90/98/79). Never re-add it to the prompt — `tests/test_last_chapter_stamping.py` guards both halves.
- **`strip_legacy_contract(prompt)`** removes the pre-extraction wording at assembly time, on every prompt, idempotently — so a book restored from an old backup or hand-edited back still assembles correctly. It **never touches anything below the BOOK-SPECIFIC NOTES header**; two books repeat contract wording inside their notes and `legacy_in_notes()` reports them rather than editing a human's text.
- **`backfill_prompt_contract.py --all [--dry-run]`** cleaned all 67 stored prompts (2026-08-23). Re-runnable; reports any book whose wording didn't match a *core* pattern (`CORE_PATTERN_NAMES`) — the optional ones are absent from most books by design.
- **The section is mode-aware**: `translate_only` drops every entity rule, `entity_only` drops the prose fields, and Gemini gets the prose without the `++++` example (its `responseSchema` supersedes it). Gender is rendered from the book's own `gendered_categories`, not the corpus's hardcoded "For characters only".
- ⚠️ **Entity categories moved to `genres.json`** (`genre_categories(genre, prompt_text=None)`). They used to be reverse-engineered from the `++++` block in the genre prompt at book creation, which stopped working once that block left the corpus. The genre list is only a **starting default** — `set_book_categories` writes it once at creation and `books.categories` governs from then on. Prompt parsing is kept as a fallback for a hand-written prompt file that still carries a template block.
- `GENRE_EXAMPLES` (keyed by `books.source_language`, not a genre column — there isn't one) holds each genre's example title/summary/content **and entity examples**; the latter matter because a book with an empty glossary would otherwise show the model `"示例characters": "Example Character"`.

### Footnote candidates during translation (`scan_mode`)
The footnote-candidate scanner can run **inside the translation pass** instead of as a second model call. Same rules, same anchoring filter, same review queue — only the delivery changes. Per book, via the Footnote Candidate Scanner module's **`scan_mode`** setting:
- **`translation`** (default since 2026-09-08) — the translator returns a top-level `footnote_candidates` array, a sibling of `entities`. The on-ingest worker short-circuits, so no chapter is scanned twice.
- **`ingest`** — the historical behaviour, now the opt-out: `event_new_chapter_saved` enqueues a separate scan on the module's own model (`deepseek:deepseek-v4-pro`). Pick it for a book that wants the scan on a cheaper model than its translator, or off the translation prompt entirely.

Global kill switch: **`footnote_inline_scan`** in settings.json (default on, Settings → Footnote Candidates). A book with **no `scan_mode` row** now resolves to `translation`, so the switch flipped for every such book at once when the default changed — an existing book that had explicitly saved `ingest` keeps it.

⚠️ The `model` field is deliberately **not** hidden behind `show_if` in inline mode: `BookModulesModal.handleSave` strips hidden fields, so hiding it would delete a book's chosen scan model on the switch to inline and silently fall back to the default on the way back.

- **The rules live in `prompts/footnote_scan_prompt.txt`**, next to the genre prompts — a file, not a Python literal, so revising them is an edit to prose. `footnote_scan_core.stock_scan_rules()` re-reads it on mtime change (no restart needed; the module's "Load built-in prompt" button serves the current text because `settings_schema` is a property). `SCAN_RULES` remains as the import-time snapshot. A missing/empty file raises `ScanPromptError` from the prompt builders rather than at import — a scan with no rules would come back confident junk, but a broken install must not take the module registry, and with it the web app, down.
- **The scan prompt is split the same way as the translation contract**: the file is the editable half (the module textarea's `default_text`), and `OUTPUT_STANDALONE` / `OUTPUT_INLINE` are appended from code. `SYSTEM_PROMPT = SCAN_RULES + "\n\n" + OUTPUT_STANDALONE` is byte-identical to what it always was, so `--print-prompt` and the CLI are unchanged. `scan_rules()` strips an output paragraph left in a prompt customised before the split — both the stock wording and the Markdown `# OUTPUT` form book 79 rewrote it into.
- **What the inline prompt injects is only the exclusion list.** The translator already holds the source, the glossary (PRE-TRANSLATED ENTITIES) and the book's conventions; only "ALREADY FOOTNOTED in this book" is missing. Built **once per chapter** by `inline_scan_section()` and passed to `generate_system_prompt` as `footnote_section` — that method runs again for every chunk, and the lookup is two queries.
- **Two-pass books collect in pass 1** (`extract_entities`, `mode='entity_only'`), which is unchunked and so sees the whole chapter; pass 2 is `translate_only` and carries no channel for them. `extract_entities(return_note_updates=True)` now returns a **3-tuple**.
- **Chunks concatenate, not merge** (`combine_json_chunks`) — candidates are per occurrence, not per key.
- **First-mention dedupe is enforced in code, not just asked of the model.** `persist_inline_candidates` filters three times: anchorable in this chapter's source, first mention within the chapter, and — via `prior_mention_keys()` — not a term the book already settled at an *earlier* chapter (a real footnote, or a candidate of any status, rejections included). The ALREADY FOOTNOTED prompt block only *asks*; the bulk CLI backstops it with a `dedup_candidates` sweep at the end of a run, and the inline path has no run to sweep. Reading order decides: a later chapter's find never suppresses an earlier one, and a chapter never suppresses itself on retranslation.
- **Yield falls with chapter number in some books, not all** (measured 2026-08-23): book 8 collapses to 0.00/chapter by ch800, book 35 decays late, book 90 drops to 1.38 in its tail — but book 79 stays flat near 2.4 over 900 chapters and book 15 *rises*. Settings that keep importing new real-world referents don't exhaust. **Judge a chapter's yield against its own book's local rate, never the book-wide mean.**
- **Persisted after `save_chapter`** (`ui.py::_store_footnote_candidates`), because the chapter number is only settled there — it can be model-detected. Failures are logged and swallowed.
- ⚠️ **`record_footnote_scan(..., preserve_reviewed=True)`** keeps accepted/rejected rows and replaces only pending ones, dropping an incoming duplicate of a decided term. Inline scanning re-runs on **every retranslation**, so without it a keep/reject decision would not survive one. `footnote_scan.py --force` passes it too — it had the same footgun.
- **Auto-apply (2026-10-11)**: in translation mode the candidates that survive persisting are **placed as real footnotes** right after the save (`footnote_scan_core.apply_inline_candidates`, called from `ui.py::_store_footnote_candidates`). `OUTPUT_INLINE` tells the model that `term_en` is **not a guess** here but the exact words its translation used. Placement = case-sensitive first match, skipping line 0 only when it reads as a heading (`footnotes.is_heading_line`: a Markdown `#` line, or one naming a chapter in the book's source/target language; most stored chapters have no heading line, so line 0 is usually prose and takes markers; a term also in a skipped heading is stored as `occurrence` 2), capped per chapter in reading order. Skipped (row stays `pending`): term missing from the prose, term already a footnote anchor anywhere in the book, or the same body already in the book (the `add_footnote` upsert would otherwise overwrite a hand-placed note). Placed rows get status **`applied`** and `footnote_candidates.footnote_id` (migration 24, no FK — a footnote deleted by hand reads as `missing`). Per-book module settings `auto_apply` (default on) and `auto_apply_max` (default 4), deliberately not `show_if`-hidden. Placed footnotes record `source_term` = the zh term.
  - Two-pass books collect in pass 1, which doesn't translate — `term_en` there is still a prediction, so more of their rows fall back to pending.
  - On a retranslation, an `applied`/`accepted` row whose footnote orphaned is re-anchored from the fresh candidate for the same term. It is fed the translator's **unfiltered** list, because `persist_inline_candidates` drops terms the book already footnoted (the placed one included).
  - `record_footnote_scan` never drops a row with a `footnote_id`, even without `preserve_reviewed`.
- **Curation of placed rows** goes through `footnote_scan_core.decide_candidates` / `edit_candidate` / `place_candidate` — shared by the web review (`PUT`/batch, `POST /api/footnote-candidates/{id}/place`), the MCP tools (`t9_decide_footnote_candidates`, `t9_place_footnote_candidate`) and the `--review` TUI. Keep → footnote stays; **reject → footnote deleted and the chapter re-rendered** (via `delete_footnote.rerender_side`, since `rerender_chapter_footnotes` skips a chapter with no rows left and would strand the last marker); unmark → back to `applied`, never plain `pending`; editing the body rewrites the footnote, editing the term re-anchors it (422 if the term isn't in that chapter). `applied` is filterable but never a client-settable decision. The export skips placed rows. Covered by `tests/test_footnote_auto_apply.py`.
- **Cost**: the scan rules ride along in *every chunk* of the translation prompt and are billed at the translation model's rate, in exchange for not re-sending the chapter, the glossary and the book's notes. Measured on book 90 ch200: +7.8k chars, 6.4% of that prompt. Roll out one book at a time.

### Concurrent translations (one job per book)
The web GUI runs **several books at once**. Chapters *within* a book stay
sequential — the entity glossary is built incrementally, so two chapters of one
book in flight would corrupt it — but different books share nothing.

- **`web/services/job_manager.py`** holds three objects: `JobHub` (process-wide —
  WebSocket registry, replay buffer, activity log), `Job` (one per book — status,
  the entity-review / JSON-fix / chapter-conflict handshakes, cancel flag,
  auto-process counters) and `JobRegistry` (`{book_id: Job}` plus the cap,
  modelled on `modules/task_runner.ModuleTaskRunner`). `Job` delegates every hub
  method and keeps the pre-split member names, so `web_interface.py` and `ui.py`
  are unchanged.
- **Every WS message is stamped** with `book_id`/`job_id` by `Job.send_message_sync`,
  which is how the frontend routes events. An explicit `book_id` already in the
  payload wins (`chapter_conflict_needed` names the *incoming* chapter's book).
  The replay buffer collapses terminal events per `(type, book_id)`, so one
  book's completion can't evict another's.
- **Cap**: `max_concurrent_translations` (settings.json, default 3), read live at
  job start — changing it in Settings needs no restart. Over-cap or same-book
  starts return 409. `MYSQL_POOL_SIZE=20` in `.env` covers the extra workers.
- **Per-run state**: each job builds its own `TranslationConfig` clone,
  `TranslationEngine` and `WebInterface` via `make_web_interface()` in
  `web/app_factory.py`. Per-request model overrides used to be written onto the
  shared config and undone in a `finally` — non-reentrant, and `max_chars`
  (chunking) is re-derived from the model mid-run.
- ⚠️ **Entity isolation is the load-bearing part.** `DatabaseManager.entities` is
  one cache holding one book at a time. The translation path must use
  `get_entities_snapshot(book_id)` (`db/entities_repo.py`), which returns a fresh
  dict without touching that cache; the cache remains for the admin
  Entities/Dictionary pages. Never reintroduce `entity_manager.entities` reads
  into `translation_engine.py` or `ui.py`.
- **Start queue** (`web/services/start_queue.py`, `translation_requests` table,
  migration 30, added 2026-10-28): every start (Dashboard Translate, Queue page
  Process Next / Start Auto-process / Process All, MCP `t9_resume_translation`,
  `start_auto_process.py`, the scrape worker) goes through `StartQueue.submit`. A free
  slot with nothing ahead starts it in the same call (200, as before); otherwise
  **202** `{status: "queued", request_id, position}` and it starts when a job ends.
  Order = priority, then age; the **Priority** checkbox (`priority: true`, not
  persisted in the UI) jumps the line and takes the next free slot. A waiting start for
  a busy book is passed over, not blocking. A row exists only while it waits, and a
  restart keeps it (`StartQueue.start()` in the admin lifespan, plus a 30 s recheck).
  One waiting queue run per book: a repeat updates its options in place. A starter 409
  keeps a start waiting; any other refusal (404 empty queue) drops it, logged. Per-book
  `cancel` / `stop-auto` also drop that book's waiting starts. `queue: false` restores
  start-now-or-409. Starters are the old endpoint bodies, `translation.start_now` and
  `queue_api.start_now`. `GET /api/translate/jobs` carries `pending` (no pasted text);
  `DELETE /api/translate/pending/{id}` and `PUT …/{id}/priority` edit it; the WS
  `translation_queue_changed` (never replayed) refetches it. `JobList` renders the
  waiting list. Tests: `tests/test_multibook_translation_http.py`.
- **Endpoints**: `GET /api/translate/jobs` (per-book list the UI hydrates from),
  `POST /api/queue/process-all` (one worker per queued book, up to the cap).
  Control endpoints (`cancel`, `submit-review`, `skip-review`,
  `submit-json-fix`, `resolve-chapter-conflict`, `stop-auto`) take `book_id`;
  omitted means "the only job parked on this prompt" (or all, for cancel/stop).
  `GET /api/translate/status` keeps top-level `status`/`is_running`/`auto_process`
  as **aggregates** because `translation_status.py` reads them, and adds a
  per-book `jobs` map.
- `process-next` with no `book_id` picks the earliest-queued book that isn't
  already running (`get_next_queued_book_ids()`), and the auto-process loop stays
  pinned to that book.
- **Frontend**: `lib/jobs.js` (pure reducer) + `hooks/useJobs.jsx` (one shared
  context — Dashboard and Queue no longer keep separate copies),
  `components/jobs/` (one card per running book, reusing `TranslationProgress`),
  and `PromptHost` mounted in `Layout` so a book needing a decision reaches the
  user on any page. Debug prompt dumps are per book: `prompt-book<N>.tmp`.

### MCP server (`mcp_server/`, added 2026-09-29)
The review / entity-repair / footnote CLIs are also exposed as an MCP server, so Claude
Code (or any MCP client) calls typed tools instead of shelling out, and the safety rules
are enforced by the server rather than remembered by the agent.

- **Launch**: only in sessions that ask for it — `./claude-review` (repo root; symlink it
  into `~/.local/bin`) runs `claude --mcp-config mcp-review.json`, which starts the server
  over stdio (`python3 -m mcp_server`). There is deliberately **no `.mcp.json`**: Claude Code
  offers that to every session in the repo. `TranslationRepairTask.md` and
  `IdentifyingFootnotes.md` each open with a "With the t9 MCP tools" section (tool ↔ script
  map, what the server enforces) and keep the CLI route as the fallback.
  `--transport streamable-http --port N` for HTTP (loopback only unless `--allow-remote`
  — there is no auth). `--read-only` registers only the getters (every tool annotated
  `readOnlyHint`), for handing to a model mid-translation.
- **Install**: `mcp==1.12.4`, `pip install --user --break-system-packages` with a
  constraint pinning `starlette==0.31.1` / `uvicorn==0.27.1` (see requirements.txt).
  ⚠️ Newer `mcp` pulls starlette 1.x into `~/.local`, which shadows the apt copy the web
  app runs on. No apt package exists.
- **Direct library access**: the tools import the scripts' functions (the logic was pulled
  out of each CLI's `main()` so CLI and MCP share one implementation) and use one
  `DatabaseManager(strict_writes=True)`, built lazily on the first call. Only job status and
  queue control go over HTTP to the admin server (`t9_client` cookie, never `/api/auth/login`).
- ⚠️ **stdio owns fd 1.** `__main__` duplicates it for the transport and points fd 1 at
  stderr before importing repo code, because `db_backend` and the legacy-queue check
  `print()`. Never write to the real stdout from tool code.
- **The guard** (`mcp_server/guard.py::ensure_book_idle`): entity-DB writes
  (`t9_correct_entity`, `t9_bulk_correct_entities`, `t9_change_entity_category`,
  `t9_delete_entities`, `t9_set_entity_note`, `t9_set_entity_gender`,
  `t9_backfill_origin_chapter` apply) are refused while **that book** has a live admin job
  or `processing` queue rows (a CLI `translator.py --resume`), or when the admin server can't
  be reached. `force=true` overrides. Prose, footnote, candidate and reindex tools are never
  guarded. Dry runs are never guarded.
- **Pause/resume**: `t9_pause_translation` = stop-auto for one book, then poll until the
  in-flight chapter is saved (returns early with `needs_human` if it parks on a GUI prompt);
  it returns the run's `run_options` as a `resume_hint` for `t9_resume_translation`. This
  relies on `/api/translate/status` carrying per-job `run_options` + `auto_remaining`
  (`Job.run_options`, set in `queue_api.process_next`).
- **Defaults are dry runs** on every bulk write (`dry_run=true` / `apply=false`).
- ⚠️ `t9_replace_in_chapters` undo is the class-level one-level snapshot, so it lives in the
  MCP server's process — the web GUI cannot undo an MCP replace, and vice versa.
- **Tool ↔ script map**: `t9_list_entities` get_entities · `t9_search_entities`
  search_entities · `t9_entity_context` get_entity_context · `t9_note_revisions`
  note_revisions · `t9_grep_book` grep_book · `t9_correct_entity` /
  `t9_bulk_correct_entities` correct_entity_translation / bulk_correct_entities ·
  `t9_change_entity_category` change_entity_category · `t9_delete_entities` delete_entity ·
  `t9_backfill_origin_chapter` backfill_origin_chapter · `t9_add_footnotes` add_footnotes ·
  `t9_delete_footnotes` delete_footnote · `t9_get_chapter_summaries` get_chapter_summaries · `t9_list_footnotes` / `t9_reanchor_footnote`
  list_footnotes · `t9_footnote_candidate_report` / `t9_prune_footnote_candidates` /
  `t9_export_footnote_candidates` / `t9_scan_footnotes` footnote_scan ·
  `t9_translation_status` / `t9_pause_translation` / `t9_resume_translation`
  translation_status / stop_auto_process / start_auto_process. The rest sit directly on repo
  methods (books, chapters, notes_as_of, search/replace/undo, candidate list/decide, reindex).
- Covered by `tests/test_mcp_server.py` (a `FakeAdmin`; no HTTP, no model calls) plus
  `tests/test_{entity,read,footnote}_script_libs.py` for the extracted functions.
- **Translation lookups (claudecode, codex, and agy providers)**: `t9-mcp-readonly.service` runs the
  read-only server always-on at `127.0.0.1:8766/mcp` (stateless streamable HTTP, DB warmed at
  start, `MYSQL_POOL_SIZE=5`; unit in `deploy/`, deliberately not in the watchdog). A book
  gets the tools when its **"Research tools"** module (`claude_code_tools`) is
  on — *Auto* follows the global `claude_code_mcp_tools` setting (default **off**), *On* /
  *Off* per book override it. `TranslationEngine._mcp_tools_kwargs` passes
  `mcp_tools={url, book_id, book_title, chapter_number, max_turns}` only to providers with
  `supports_mcp_tools` (OpenAI-compatible providers forward unknown kwargs to the API). The
  provider then attaches the server (`--mcp-config` http + `X-T9-*` headers,
  `--allowedTools mcp__t9`, `--max-turns`), appends a RESEARCH TOOLS section naming the book
  and chapter (the frozen per-book prompt only carries the chapter number), and in stream
  mode holds each assistant message's text until it is known to be the answer, so a lookup
  turn's "let me check…" never reaches the JSON. The section *encourages* lookups (full
  glossary search for terms the matched glossary lacks, earlier renderings of recurring
  phrases, callbacks) — the first, cautious wording drew zero lookups on book 106. Server down → the call goes out without
  tools (0.5s health probe, cached 30s). `/health` must report `read_only=true` and
  `research_scope_version=1`; a reachable incompatible service raises an actionable
  translation error rather than silently dropping research. Restart older services. Shared provider helpers
  live in `research_tools.py` (no MCP SDK dependency). Codex supplies only `t9` via
  explicit `-c mcp_servers=...` overrides, with nine allowed research tools, optional
  initialization, and short tool timeouts; `--ignore-user-config` and sandbox/tool
  restrictions stay in place. T9 is a direct tool namespace for code-mode models.
  Its JSON event reader enforces the lookup budget and
  allows five seconds for normal CLI shutdown (including credential persistence)
  before reaping. Errors and canceled streams terminate the process group immediately.
  Standard Docker Compose starts this same server in T9's network namespace on
  loopback; no MCP port is published and the URL is unchanged. Research use remains
  disabled by default through the existing global/per-book settings.
  The Docker image pins the integration-tested Codex CLI 0.170.0 (research path re-checked
  2026-11-18 in the built image: strict `features.code_mode` parsing, direct `mcp__t9` tools,
  no agent tools). 0.162.1 answered `model_not_found` for the GPT-6.2 models.
- **Research scope** (`mcp_server/research_scope.py`): read-only HTTP requests require
  `X-T9-Caller: translation` plus positive `X-T9-Book` / `X-T9-Chapter` headers. A
  `ContextVar` holds the scope for one tool dispatch, reset in `finally`; no process-wide
  book/chapter state. The server verifies the book and a stored/queued boundary
  chapter, checks tool arguments, rejects
  future single-chapter requests, and intersects broad queries (including queued grep)
  with the boundary. Glossary reads use existing SQL query helpers with an origin
  boundary, retain current renderings/gender/category, and rewind only notes via
  `notes_as_of`, preserving legacy notes and undated corrections. Global entries
  follow existing glossary semantics; unknown origins do not satisfy the boundary.
  `t9_search_chapters` bounds its SQL read; `t9_get_book` remains book-scoped.
  Existing stdio/full-server review access is unchanged. Headers rely on the existing
  trusted-local deployment; they are not authentication. Tests use synthetic SQLite
  data: `tests/test_mcp_research_scope.py`, `tests/test_research_tools.py`, and the
  Codex/Claude research provider tests. `benchmark_research_scope.py` exercises the
  existing glossary helpers and asserts zero chapter-prose reads, without application
  configuration. See README.md for the synthetic comparison and production baseline.
- **Usage log**: `logs/mcp_usage.log`, one JSON line per tool call, both servers (tool,
  args, book, ms, ok/error, result size). Docker explicitly sets MCP_USAGE_LOG to
  `/data/logs/mcp_usage.log` on the persistent data mount; root stays read-only.
  Translation lines carry caller/book/chapter from
  the `X-T9-*` headers. `python3 -m mcp_server.usage [--days N]` reports calls by caller and
  tool, and translation lookups per book and per chapter that used them. (A per-connection
  `connect` line existed briefly on 2026-09-29 to prove the model was using the tools at
  all; it was dropped once it had — mostly `t9_search_entities` and `t9_grep_book` —
  and the summary skips the leftover lines.)
  `MCP_USAGE_LOG` overrides the path (`off` disables); tests point it at tmp.

### Jev classification (TypeSafe System One, added 2026-09-29)
Jev is a decision model, not a chat model: each request is a `state` plus typed
questions, and each answer is a `choice` with `confidence` + per-option
`probabilities` (or a `score`, or a yes/no `noul` probability, which carries **no**
confidence). $0.042/M input tokens, output free, ~0.2s. Use it for classification
inside the app, never translation.

- **`jev_client.py`** — `system_one(state, questions)` → answers map, `choice(state,
  instructions, criteria)` → `{choice, confidence, probabilities}`. Retries 429/529
  (honours `retry-after`, capped 10s), raises `JevError` otherwise. Deliberately
  **not** a `ModelProvider` / not in `models.json` (the factory, provider-card `/test`
  and model pickers all assume chat). Plain `requests`, deliberately **not**
  `typesafe-sdk`: its httpcore2 dependency needs `h11>=0.16` and would shadow the apt
  h11 0.14 uvicorn runs on — the starlette/mcp trap again.
- **OpenAI Decisions backend** (2026-10-10): set `jev_model` to `openai:decisions`
  (or `openai:<model>`) and every Jev caller — triage, unit filter, automod, the
  Settings Test button — goes to OpenAI's `POST /v1/decisions` (`gpt-6-luna`,
  $0.10/M input, output free) on `OPENAI_KEY` instead. `jev_client` translates the
  shapes both ways (questions/answers are arrays there, `criteria` → `choices`,
  dict `state` → JSON-string `input`, `probabilities` array → map), so callers are
  unchanged; only `choice` questions are translated. A `refusal` answer has no
  `choice`, which `choice()` rejects and the batch callers count as unsure.
  Automod also accepts `openai:decisions` (or `jev:openai:decisions`) directly.
  User-facing messages name the backend via `jev_client.label()` — "Probability
  model (Jev)" / "Probability model (OpenAI Decisions)"; automod reasons use the
  short tag `jev:` / `decisions:`. ⚠️ The thresholds were calibrated on Jev;
  recalibrate before trusting `auto` triage on the OpenAI backend.
- **Config**: `TYPESAFE_KEY` in `.env` (Settings → Jev Classification writes it via
  `persist_env`); `jev_model` (`jev-latest`), `jev_chapter_conflict`
  (`off`|`suggest`|`auto`, default `auto`), `jev_conflict_confidence` (0.9) in
  settings.json, read live by `chapter_triage`.
- **Chapter-conflict triage** (`chapter_triage.py`, hooked into
  `WebInterface.check_chapter_conflict` before the prompt): each side is classified
  `story` vs `filler` (solely an author's note, leave notice, vote plea, promo, …; a
  chapter with story *plus* a note is `story`).
  - existing filler + incoming story, both ≥ threshold → **overwrite** (`proceed`)
  - existing story + incoming filler, both ≥ threshold → **skip** the queue item (`cancel`)
  - anything else, `suggest` mode, or a Jev error → the conflict panel as before, with
    a Jev badge on each pane and a "Jev suggests …" line (payload field `jev`).
  - Auto-resolutions write an activity-log line and a `chapter_conflict_auto_resolved`
    WS event (the jobs reducer ignores it). Every verdict is logged
    (`Jev triage book N chM: …`) for threshold calibration. Not run on a re-prompt
    after a bad renumber, and the CLI path (which never prompts) is unchanged.
  - **Gap slide** (2026-11-17, not Jev — runs right after it, `_gap_slide_target`):
    chN conflicts, N+1 is neither saved nor queued, and the book's next queued item
    (by position, after the one in flight) is N+2 → the incoming item is renumbered
    to N+1 with no prompt (activity line + `chapter_conflict_auto_resolved`,
    `decision: "slide"`). Never slides a pasted chapter, a wider gap, or an incoming
    side Jev confidently called filler; a Jev decision wins. Kill switch
    `chapter_conflict_gap_slide` (default on, Settings → Translation Safeguards).
    Tests: `tests/test_chapter_conflict_gap_slide.py`.
  - **Sequence slide** (2026-11-18, same switch, runs after the gap slide): a queue item
    with **no `retranslation_reason`** (retranslations always carry one — the queue writes
    a generic reason when none is typed) that collides with chN while this run just saved
    chA, and A+1 is neither saved nor queued → renumbered to A+1, no prompt. Book 117: the
    run saved 297, the next item claimed "290" (it was 298) and was appended onto 290.
    Never on a run's first item, a confident Jev filler, or an incoming text sharing ≥ half
    its lines with chN (a revised repost of that chapter). The run remembers its last save
    in `WebInterface._last_saved_chapter` (set in `ui.py` after `save_chapter`).
  - **Append target**: when the item is out of sequence (anchor = the run's last save,
    else the book's max chapter; not N or N-1), the conflict payload carries
    `append_target` (+ title) and `next_number`, and the panel offers **Translate as
    ch{A+1}** and **Append to ch{A}** ahead of the plain append-to-N. `merge` takes an
    optional `new_chapter_number` = the chapter to append to. Tests:
    `tests/test_chapter_conflict_targets.py`.
  - Calibration 2026-09-29 on 22 stored author's-note chapters and 11 story chapters:
    21/22 notes `filler` ≥0.98 (the 22nd, a short "got a site message" note, 0.55 →
    modal), every story chapter `story` 1.00.
- **Comment automod** (`web/services/automod.py`): set `COMMENT_AUTOMOD_MODEL` to
  `jev` (or `jev:<model>`) to classify with Jev instead of an LLM — every other spec
  keeps the chat path, for deployments without a TypeSafe account. A two-way choice
  `genuine`/`spam` (the SYSTEM_PROMPT rules as criteria; manipulation attempts are
  spam); below `comment_automod_jev_confidence` (0.9) the verdict is `unsure` and the
  comment stays pending. Reason field reads `jev: spam (0.97)`. Runs in the **public**
  process, which only sees a key set from Settings after a restart.
  ⚠️ `confidence` is **not** the chosen option's probability — "Testing comment
  **system**" came back `genuine` at confidence 0.02. Threshold on `confidence`.
  Calibration 2026-09-29: 49 human-approved comments → 43 genuine, 6 unsure (all
  site-test/admin posts), 0 spam; 8 synthetic spam → 7 spam at ≥0.99, 1 unsure (0.89).
- **Unit-converter false-positive filter** (`unit_converter.py`, added 2026-10-03):
  `jev_unit_filter` (default on) + `jev_unit_confidence` (0.9), Settings → Jev
  Classification. Its own setting, **not** a `cleaning_model` spec: the per-run
  cleaning model also drives entity cleaning and partial-translation repair, which
  Jev can't do. Each match is one `unit`/`not_unit` choice question carrying its
  `>>> <<<` sentence; a chapter is one request (`JEV_UNIT_BATCH` 40, ~0.3s). A
  confident `not_unit` is skipped, a confident `unit` converted; the *unsure* ones go
  to the run's cleaning model if it has one, else they're converted (the no-filter
  default). A Jev failure hands every match to the cleaning model. Jev runs even when
  the run has no cleaning model, so books translated without one are filtered now too.
  `convert_units(..., use_jev=None)` follows the setting; `run_unit_convert_book.py
  --no-jev` turns it off (`--no-cleaning-model --no-jev` = pure regex).
- Tests: `tests/test_jev_client.py`, `tests/test_chapter_triage.py`,
  `tests/test_automod_jev.py`, `tests/test_unit_converter_jev.py`. conftest's
  autouse `no_live_jev` drops `TYPESAFE_KEY`, so the suite never calls the live API.

### Configuration

**Two-tier storage:**
- **`settings.json`** (project root, gitignored) — runtime-mutable, non-secret app settings (models, site branding, toggles, WP url/username, etc.). Managed via `settings_store.py`. The Settings UI writes here. Schema and defaults are in `settings_store.SCHEMA`. On startup, values are mirrored into `os.environ` so existing `os.getenv()` callers keep working without per-call refactoring.
- **`.env`** — true secrets and infrastructure (API keys, `WP_APP_PASSWORD`, `ADMIN_PASSWORD`, `SECRET_KEY`, `MYSQL_*`, `DB_BACKEND`, `CF_*`, `IPINFO_API_KEY`). The Settings UI's provider-key fields and the WordPress app-password field still write here via `_persist_env()`.

First-run migration: if `settings.json` doesn't exist, `settings_store.load()` seeds it from current `os.environ` values, so upgrading an existing deployment is a no-op.

**`settings.json.example`** (tracked) lists every SCHEMA key at its default, each under the `#` comment above its SCHEMA entry plus its env var — generated by `python3 settings_store.py --write-example`; `tests/test_settings_example.py` fails when it drifts, so regenerate after adding a setting or changing a default/comment. The loader tolerates **whole-line `//` comments** (`strip_comments`; trailing ones aren't stripped — they could be part of a URL), but `update()` rewrites the file without them. Per-deployment identity (`nu_forum_username`, site names, alert addresses) belongs in settings.json, never in code.

Environment variables in `.env`:
- `OPENAI_KEY`: OpenAI API key
- `DEEPSEEK_KEY`: DeepSeek API key  
- `ANTHROPIC_KEY`: Anthropic Claude API key
- `GOOGLE_AI_KEY`: Google Gemini API key
- `XAI_KEY`: xAI (Grok) API key
- `META_KEY`: Meta Model API key (Muse Spark)
- `MOONSHOT_KEY`: Moonshot AI (Kimi) API key
- `TRANSLATION_MODEL`: Default model (format: provider:model)
- `ADVICE_MODEL`: Model for entity advice
- `MAX_CHARS`: Legacy fallback for chunk size (now per-provider via models.json)
- `DEBUG`: Enable debug logging

Comment-system env vars (chapter comments feature):
- `CF_TURNSTILE_SITE_KEY` / `CF_TURNSTILE_SECRET_KEY`: Cloudflare Turnstile (already used by recommendations form)
- `CF_API_EMAIL` / `CF_API_KEY`: Cloudflare Global API credentials for IP-ban edge enforcement. **Copy from `~/scripts/.env::CF_EMAIL` and `~/scripts/.env::CF_GLOBAL`** (one-time). Without these, comment IP bans still take effect in our DB but won't be pushed to the Cloudflare edge.
- `COMMENT_AUTOMOD_ENABLED`: `1` to enable async AI auto-moderation of new comments (default `0`)
- `COMMENT_AUTOMOD_MODEL`: Model spec for auto-mod (default `claude:claude-haiku-4-5`; `jev` / `jev:<model>` uses the Jev classifier — see "Jev classification")

Reply-notification emails have two pluggable backends (`web/services/email_sender.py`), selected by `EMAIL_BACKEND` (`ses` default | `postfix`). SES is the API path via boto3 `send_raw_email`; Postfix is the local-MTA fallback on `localhost:25` (kept for instant, code-free rollback). SES falls back to Postfix automatically when its credentials are absent.
- `EMAIL_BACKEND` (settings.json / `EMAIL_BACKEND` env): `ses` or `postfix`. Editable in Settings UI.
- `EMAIL_FROM`: Sender address for reply notifications (e.g. `editor@boondollars.com`). For SES it must be a verified SES identity (domain or address); for Postfix a domain it's authorized to send from. If unset, notifications are sent from `noreply@localhost` and won't deliver — explicitly set this before turning the feature live.
- `SITE_BASE_URL`: Public base URL of the reader site (e.g. `https://www.boonnovels.org`), used to build absolute links to chapters and the unsubscribe endpoint in outgoing emails. Must be set or email links will be relative and break in many mail clients.
- **Outbound email log + bounce suppression** (migration 25, 2026-10-21): every app email goes through `email_sender.send_logged`, which stamps a fresh Message-ID and writes an `email_log` row (`kind` rec_confirm | rec_accepted | rec_dismissed | rec_message | comment_reply; `status` sent | failed | suppressed | bounced). Unsubscribe tokens are stateless, so before this the only record of a send was Postfix's rotating `mail.log`. Postfix returns bounces to `EMAIL_FROM` = `/var/mail/editor`, where `deploy/t9_mail_monitor.py` parses each DSN and POSTs it to `/api/mail/ingest-bounce`. That endpoint marks the row bounced and, on a 5.x.x status, adds the address to `email_suppressions` (reason `bounce`). ⚠️ **A bounce acts only if it quotes a Message-ID we logged for that exact recipient**: anyone can mail a fake DSN to editor@, but nobody can guess a minted Message-ID. A 4.x.x give-up is recorded but not suppressed. The Recommendations page lists each request's emails and shows a "bounced" badge. Postfix-only: SES rewrites Message-IDs and reports bounces via SNS. Covered by `tests/test_email_log.py`.
- `GTM_ID`: Google Tag Manager container ID (`GTM-XXXXXXX`) for the public reader. `web/analytics.py` reads it per request and splices the snippet into public-process pages only; unset or not GTM-shaped → no snippet. Not in settings SCHEMA (a deploy constant, like `SITE_BASE_URL`'s infra siblings).
- **Amazon SES secrets/infra (`.env` only, not in settings SCHEMA — same convention as the Spaces `BUCKET_*` vars):** `SES_REGION` (default `us-east-2`), `SES_ACCESS_KEY_ID`, `SES_SECRET_ACCESS_KEY` (IAM user with `ses:SendRawEmail`). The sending identity must be verified in that region and the account out of the SES sandbox to reach arbitrary recipients.

### Unit converter tables (`units.json`, language-keyed since 2026-10-05)
`units.json` is `{"common": {...}, "zh": {...}, "ja": {...}, "ko": {...}}`, picked by
`books.source_language` (the `unit_converter` module passes it; `run_unit_convert_book.py`
reads it per book). One romanisation can mean different things — Japanese ri 3.93 km,
Korean ri 393 m, Chinese li 500 m — and each language's collision-prone names stay out of
the other languages' patterns.
- `common` (tsubo, pyeong) merges into every table; the language's own entry wins a clash.
  A language with **no table (ru, en) is a no-op**; a missing language means zh. A legacy
  flat file still reads as zh.
- Korean `li` is the Chinese 500 m li (murim usage, book 36); the Korean 리 is `ri`. The
  earthly-branch clock and qualified-ke handling run only for a table carrying ke+shichen.
- **`"strict": true`** marks a unit that is also an English word (ping, sheng, dan, kin,
  ken, …): it needs a real count (no bare article/vague/fraction), takes no plural `s`, and
  is skipped before a hyphen ("two ping-pong balls"). Rejected matches never reach Jev.
  Left out entirely because the plural is an English word: bu (bus), doe (does), sun,
  hop; and currency, not measures: fen, jiao, hao, ryō, nyang.
- Scales: kg → t ≥1000, m² → ha ≥10,000, L → m³ ≥1000 and → mL <1.
- `units.json` is re-read on mtime change (a broken edit keeps the previous table and
  logs); the Settings editor validates with `parse_units` before saving.
- Covered by `tests/test_unit_converter_languages.py`.

### Source chapter headings (`source_heading.py`, added 2026-12-04)
Raws open with their own heading (`# 第284章 化雨决`, often printed two or three times),
which most translations don't reproduce, so the stored source ran 2+ lines ahead of
the translation. **`save_chapter` now moves that heading into `chapters.source_heading`**
(migration 39) when the translation has none of its own, and drops it from
`untranslated_content` together with any repeat copies and import metadata lines
(`# Book ID: 1`). The 2026-12-04 sweep (`strip_source_headings.py`, undo log in
`logs/source_headings/`) did the same for 41,413 stored chapters.
- **The heading test is strict on purpose** (`is_source_heading`): a whole line of
  ≤60 chars that is either a Markdown heading or starts with the chapter word. No
  `卷`, `节` needs a separator, and a heading fused with text (`第N章 …【…】`) is
  never deleted. It is stricter than `footnotes.is_heading_line`, which only places markers.
- **Kept when the translation mirrors it**: a first translated line mentioning
  "Chapter", a `#` line, or the chapter title. Source and translation then stay line-for-line.
- ⚠️ **Three places depend on the column**: `add_to_queue` puts the heading back in
  front of a chapter's own stored source when it is queued again (batch requeue,
  entity auto-retranslate, scrape append), so the model still sees the title;
  `source_titles_at` (the scraper's backfill dedup) reads it; and the chapter-conflict
  check ignores leading headings both for "same source" and when locating an append's new tail.
- Tests: `tests/test_source_heading.py`.

### Traditional → Simplified Chinese preprocessing
Optional pre-translation step that converts traditional Chinese characters to simplified using OpenCC (`t2s` config, in `trad_simp.py`). Useful when a mirror serves a mainland novel in traditional glyphs (張羽 instead of 张羽), which breaks entity matching and prompt consistency.

**Do not use `tw2sp` here.** These raws are mainland novels mechanically rendered into traditional characters — the vocabulary underneath is already mainland, so there are no Taiwan phrases (軟體/螢幕/解析度) to undo, and `tw2sp`'s phrase layer corrupts correct text: 什么→什幺, 抬→擡, 核心→内核, 智慧→智能, 程序→进程, 建立→创建, and 位元婴→比特婴 (matching 位元 as the computing term "bit" across a word boundary).

`t2s` alone cannot resolve two morpheme splits, so `trad_simp.py` adds guardrails:
- **乾** as *gān* ("dry") → 干 (乾净→干净), but as the *qián* trigram it stays 乾 in simplified. OpenCC protects the phrase 乾坤 but not proper nouns, so `PROTECTED_TERMS` shields names like the dynasty 大乾.
- **著** as the aspect particle → 着 (看著→看着), but as *zhù* ("notable/author") it stays 著. `t2s` leaves every 著 alone, so the converter rewrites them and spares `ZHU_WORDS` (著名, 著作, 显著, 土著, …).

Covered by `tests/test_trad_simp.py`.

- **Global default**: `TRAD_TO_SIMP=1` env var (default `0`). Toggle in Settings page → "Convert traditional Chinese to simplified".
- **Per-book override**: `books.trad_to_simp` column is tri-state — `NULL` inherits the global default, `0` forces off, `1` forces on. Set on the book edit form.
- **Where conversion runs**: inside `database.py::save_chapter` and `database.py::add_to_queue`. The stored source is rewritten before persistence; reading is unaffected. Idempotent — already-simplified text passes through unchanged.
- **Retrofitting existing chapters**: `python3 bulk_convert_trad_to_simp.py --book-id N [--dry-run]` rewrites stored `untranslated_content` for chapters saved before the toggle was flipped on.
- **Dependency**: `OpenCC` (pip) + `libopencc1.1`/`libopencc-data` (apt). Imported lazily — never loaded unless the feature is actually triggered.

### Ebook artifacts: stale-while-rebuild (EPUB/AZW3)
A content change **marks** a book's public EPUB/AZW3 stale; it does not delete them
(changed 2026-10-08). An AZW3 conversion takes minutes on a big book, longer than
Cloudflare holds a request, so deleting on every save made a translating book's
Kindle file effectively undownloadable.

- **Staleness = version mismatch, no flag column.** `DatabaseManager.ebook_version_basis()`
  = newest of `modified_date`, `books.ebook_invalidated_at` (migration 22) and the latest
  passed publish time. It keys the Spaces objects and the local `.ver` stamps; an
  artifact whose stamp differs is stale. `ebook_invalidated_at` exists for edits that
  don't bump `modified_date` (footnote re-render, replace-all, substitutions, modules) —
  and so the Library's "recently updated" sort isn't reshuffled by rebuild-only sweeps.
- **`invalidate_epub_cache(book_id)`** is soft (stamps `ebook_invalidated_at`).
  **`purge=True`** also deletes local + Spaces files — used only for changes that
  *remove* content a stale copy must not keep serving: `delete_chapter`, `delete_book`,
  a live chapter unpublished or rescheduled into the future (`_withdraws_live`), and the
  admin Invalidate button (`POST /api/books/{id}/invalidate-epub-cache`).
- **Public endpoints never rebuild while any copy exists** (`_servable_ebook` in
  `web/api/public.py`): current CDN key → the CDN key of the version the local stamp
  records → the local file. Building in the request happens only when no copy exists at
  all. `/azw3/status` reports `cached` (any copy servable) and `stale`.
- **With Spaces on, Spaces holds the only copy** (2026-11-04). `ebook_build.offload`
  uploads a build, confirms it (HEAD size == local size), prunes the other versions and
  deletes the local file, **keeping the `.ver` stamp** — which then records the version
  the CDN serves (`served_version` reads the stamp even with no file; rung 2 of the
  ladder). An unconfirmed upload keeps the file as the serving copy, and prewarm retries.
  Builds hold the per-book EPUB lock through the AZW3 conversion (lock order EPUB → AZW3)
  so the source EPUB can't be offloaded mid-convert; an on-demand build re-checks the CDN
  inside the lock, so a race loser redirects instead of rebuilding. Every prewarm tick
  first runs `drop_offloaded_copies`: any `{id}.epub|azw3` still on disk whose stamped
  version is in Spaces at the same size is deleted. Admin `{id}-full.*` exports (drafts
  included) are local-only and never offloaded. Spaces off: unchanged, epub_cache/ serves.
- **`prewarm_ebooks.py`** rebuilds stale/missing artifacts. A book modified within
  `--quiet-minutes` (15) is deferred **unless** the copy being served is older than
  `--max-stale-minutes` (30) or missing — so a book translating all day refreshes about
  every half hour. AZW3 builds are now stamped too (`.azw3.ver`); legacy unstamped ones
  rebuild once.

### Object storage providers: Spaces or R2 (`OBJECT_STORE`, added 2026-12-06)
Public media (covers + derivatives, illustrations, offloaded EPUB/AZW3) goes to one
S3-compatible bucket: **DigitalOcean Spaces** (`OBJECT_STORE=spaces`, the default) or
**Cloudflare R2** (`r2`). `SPACES_ENABLED` stays the master switch for either.
- **Provider-blind callers**: `config.object_store_settings()` fills the same
  `spaces_*` attributes from `BUCKET_*`/`SPACES_*` or `R2_*`, and `spaces.py` keeps its
  name and API, so nothing above it branches. Keys are identical on both
  (`t9/covers/…`, `t9/epub/<id>/<id>-<ver>.epub`), so switching = `copy_object_store.py
  --from spaces --to r2` + config + restart. An unknown `OBJECT_STORE` disables storage
  (local serving) rather than crashing every process.
- **Differences handled in `spaces.py`**: Spaces gets `ACL=public-read` per object; R2
  has no object ACLs (public = the bucket's custom domain), region `auto`, path-style.
  Every upload sets `Cache-Control` (a year + `immutable` for versioned ebook keys;
  covers/illustrations: on R2 a day in browsers + a year at the edge,
  `max-age=86400, s-maxage=31536000` — safe because every overwrite purges; on Spaces,
  which is never purged, an hour) and ebooks get a `Content-Disposition` naming the book
  (`ebook_build.download_name`, shared with the local `FileResponse`). The header is
  stored per object: `set_cache_headers.py [--dry-run]` rewrites existing objects'
  metadata in place after the policy changes (ran 2026-12-08).
- **Media URLs are versioned** (2026-12-08): every cover/illustration URL we emit
  (payloads, inline page data, SSR/og:image — all via `media_urls.cdn_url` /
  `illustration_map` → `spaces.url_for_relpath(versioned=True)`) carries
  `?v=<media_version>` = a hash of the local file's mtime + size. A replaced cover is a
  new URL, so no browser or edge copy of the old one can be served for it. The bucket
  key is unchanged (R2/Spaces ignore the query), so the bare URL keeps working for links
  we don't control (NovelUpdates, BBCode, the CDN 302 from `/cover` routes). `upload()`
  purges the bare URL *and* the new `?v=` URL (a payload can name it before the upload
  lands). ⚠️ A cover replacement must regenerate its derivatives —
  `cover_images.generate_all` always rebuilds (book 180/193 served the first upload's
  medium/thumb for days because it used to skip existing files).
- ⚠️ **R2 is served through our Cloudflare zone, so its cache must be purged.**
  `purge_urls` runs after every overwrite of a mutable key and every delete/prune
  (withdrawn ebooks must not live on in a year-long cache) — needs `R2_ZONE_ID` +
  `CF_API_EMAIL`/`CF_API_KEY`, best effort, never raises. A no-op on Spaces.
- Tests: `tests/test_object_store.py` (stubbed boto3/httpx).

### Cloudflare edge cache for reader pages and `/api/public` (`web/cdn_cache.py`, added 2026-12-09)
Until 2026-12-09 Cloudflare cached only by file extension; every chapter, book page and
Library request reached the origin (`cf-cache-status: DYNAMIC`). Reader HTML and JSON are
now edge-cacheable, **switched by `cdn_edge_cache`** (settings.json, default off, read live;
`disable_content_cache` also forces it off). Zone boonnovels.org is on the **Free** plan.
- **The origin decides, per response.** The zone's Cache Rule (`cf_rules.py`, ref
  `t9_reader_cache`: `/`, `/api/public/*`, `/library/*`, `/feed*` on the reader host) only
  makes paths eligible, with Edge TTL "use cache-control header if present, bypass if not".
  The edge TTL comes from **`Cloudflare-CDN-Cache-Control`**. Cloudflare reads it ahead of
  `Cache-Control` and strips it, so browsers keep `max-age=60` + ETag. **`Cache-Tag`** names
  what a purge can hit (also stripped).
- ⚠️ **Opt-in by default.** In the public process `CacheHeaderMiddleware` stamps
  `Cloudflare-CDN-Cache-Control: no-store` on any eligible response that set no policy
  (`cdn_cache.default_no_store`). The EPUB/AZW3 redirects (they log a view per GET),
  comments (per-reader), 404s, 301s and `/chapters/batch?nums=` never reach the edge. A new
  endpoint must call `_cache(response, max_age, edge_ttl, tags)` to opt in.
- **TTL by age** (`ttl_for_age`): newer of `translation_date` / `published_at`:
  <1 h → 2 min, <1 d → 15 min, <1 wk → 2 h, older → **`cdn_edge_ceiling_seconds`**
  (86400; raise it once purges have proven themselves). The book's newest published chapter
  always counts as new (its page gains a "next" link). Book meta (book JSON, chapter list,
  book page) ages by `books.modified_date`. Fixed TTLs: Library list and `/` 60 s, feeds
  5 min, terms ≤1 h, site_info/nu-tags 5 min, About 1 h. Every edge value carries
  `stale-while-revalidate=86400, stale-if-error=604800` and never `must-revalidate`/`s-maxage`,
  which switch stale serving off at Cloudflare. That keeps reader pages up through the ~20 s
  of 503s after a public restart. A 304 copies the 200's edge headers
  (`copy_edge_headers`); without them the no-store default would evict the edge entry on
  revalidation.
- **Tags:** `b{id}` (everything for a book), `b{id}-c{n}` (chapter JSON, chapter page,
  terms), `b{id}-meta` (book JSON, chapter list, book page, book feed), `lib` (Library list,
  `/`, site feed), `html` (every SPA shell; purge it after a frontend deploy).
- **Purges are queued, then sent by one process** (`cdn_purge_queue`, migration 41,
  `db/cdn_repo.py`). Anything may enqueue: scripts, the MCP server, the scrape worker, both
  apps. Only the admin process sends (`web/services/cdn_purge.py`, a thread started in the
  lifespan): every 15 s, one request of ≤100 distinct tags, which fits the Free plan's
  5 tag purges a minute. A 429 or any failure holds the queue for 60 s. Rows are deleted
  only after a 2xx. With no credentials (`CF_API_EMAIL`/`CF_API_KEY`, zone `CF_ZONE_ID` else
  `R2_ZONE_ID`) the queue is discarded so it can't grow. The same thread enqueues scheduled
  chapters whose publish time just passed, which no write announces.
- **Hooks:**
  - `save_chapter` queues `c{n}`, `c{n-1}` and `meta`, not the whole book: it calls
    `invalidate_epub_cache(..., cdn=None)`, and so does the footnote re-render (`c{n}` only).
  - Every other `invalidate_epub_cache` caller (replace-all, substitutions, modules,
    renumber, publish changes, delete, fix scripts) queues `b{id}` + `lib` through its
    default `cdn="book"`.
  - `update_book` queues `b{id}` + `lib` for any public field, `is_public` above all.
  - ⚠️ A script that UPDATEs chapters without calling `invalidate_epub_cache` is stale at
    the edge for up to the ceiling. Run `purge_cdn.py --book N` afterwards
    (`--chapter B:N`, `--tag html`, `--host`; queued unless `--now`).
- **Views:** book views are a POST beacon (`/api/public/books/{id}/view`, BookDetail on
  mount), like chapter views, because the book GET is edge-cached and usually inlined. The
  Reader prefetches the next chapters through their **own URLs** rather than `batch?nums=`,
  so a prefetch warms the same edge entry a direct visit uses. A landing with inlined
  `#chapter-data` prefetches its `next` without waiting for the chapter list.
- ⚠️ **The geoblock moves to the edge.** Cloudflare ignores `Vary: CF-IPCountry` for
  HTML/JSON, so once pages are edge-cached `GeoblockMiddleware` alone would let a blocked
  country receive a page stored for someone else. The Single Redirect `t9_geoblock`
  (`cf_rules.py`, built from `geoblock_countries`) sends those countries to **`/blocked`**
  (the same message page, `no-store`) before the cache. It exempts health, unsubscribe,
  `/blocked` and images. The middleware stays as the backstop. **After changing
  `geoblock_countries`, run `python3 cf_rules.py apply --yes`.** `cf_rules.py check` exits 1
  on drift.
- **`cf_rules.py show|check|apply [--yes]`** keeps the zone's geoblock redirect, the reader
  Cache Rule and Smart Tiered Cache in code. It finds its rules by `ref`, leaves the
  existing "Assets" cache rule alone, and `apply` without `--yes` is a dry run.
- **Apache has no cache in front of the app** (removed 2026-12-09, with the `cache`/`cache_disk`
  modules and htcacheclean disabled). A purge refetch that hit Apache's still-fresh copy
  would re-seed the edge with stale text for the full TTL. Don't add a disk cache back.
- **Live since 2026-12-09**: geoblock redirect, reader Cache Rule, Smart Tiered Cache, and
  `cdn_edge_cache` on, at the 1-day ceiling. After a week of purges landing, raise the
  ceiling to 7 days.
- Tests: `tests/test_cdn_cache.py` (stubbed sender, no Cloudflare calls).

### Sitemap (`sitemap.py`)
A Google-compliant XML sitemap of the public reader, rebuilt by cron and served
as a **static file** — generating one walks every published chapter of every
public book (~38k URLs, ~20s, 5 MB), so no crawler may trigger a build.

- **Cron**: `10 4,16 * * * cd /home/mdm/t9 && /usr/bin/python3 sitemap.py` — twice
  daily into `SITEMAP_DIR` (default `sitemaps/`, gitignored). `write_files()`
  writes each file via temp + `os.replace` (a crawler mid-rebuild sees old or new
  bytes, never half a document) and deletes `sitemap*.xml` files the build did not
  produce, so a catalog shrinking back under `MAX_URLS_PER_FILE` leaves no orphaned
  parts being served.
- **Public route**: `/sitemap.xml` (+ `/sitemap-core.xml`, `/sitemap-chapters-N.xml`)
  in `web/app_factory.py` reads the directory and nothing else; it 404s when the
  public library is off. `robots.txt` gains a `Sitemap:` line only when the file
  actually exists — a Sitemap line pointing at a 404 is a standing Search Console error.
- **Admin API** (`web/api/sitemap.py`, session auth, admin process only —
  registered under `if not public_only`): `GET /api/sitemap/status` (counts +
  what's on disk), `POST /api/sitemap/publish` (rebuild now, always uncached),
  `GET /api/sitemap.xml` / `.zip` (download). Settings → Sitemap drives all three.
- **URLs come from `SITE_BASE_URL`**, never from the request — generation happens
  on the *admin* host, and a request-derived base would stamp every URL with
  t9.boondollars.com. With no base configured the endpoints 400 and no canonical
  tags are emitted.
- **Visibility mirrors the public API**: `is_public` books with at least one
  published chapter, `published_only=True` chapters. Drafts, future-scheduled
  chapters, and empty 0-chapter stub books are omitted; `<lastmod>` tracks the
  newer of `translation_date` and `published_at` across both chapter and core files.
- **Permanent `<sitemapindex>`**: `sitemap.xml` is always a `<sitemapindex>` over
  `sitemap-core.xml` (`/`, `/library/about`, book pages) and `book_id`-ordered
  `sitemap-chapters-1.xml`… parts (≤ `MAX_URLS_PER_FILE` = 45,000 per file, whole
  books kept together when under the limit, each child carrying its real newest
  `<lastmod>`). Submit only `sitemap.xml` in Search Console.
- ⚠️ **Canonical reader URLs**: `/library/read/{id}/{n}` (chapters), `/library/book/{id}`
  (books), `/library/about`, and `/` (the Library). Legacy `/read/{id}/{n}`,
  chapterless `/read/{id}` & `/library/read/{id}`, leading-zero IDs, trailing
  slashes, and `/index.html` all 301-redirect to the canonical URL on the public
  host; RSS feeds emit canonical `/library/*` links directly. `app_factory` splices
  an absolute `<link rel="canonical">`, JSON-LD, `#ssr` content, `#site-data`, and
  route data (`#library-data` / `#book-data` / `#chapter-data`) into served HTML.
  `#ssr` is **hidden while the SPA boots** (2026-12-08): its first-child script marks
  `<html data-ssr-hide>` in module-capable browsers, so readers don't see a bare book
  list flash before React mounts; the mark lifts after `seo_html.SSR_REVEAL_MS` (4 s) if
  `#ssr` is still there. No JS / no module support / non-rendering crawlers see it as
  before. Checked on deva with `~/t9shots/run.sh normal|nojs|blocked`.
- **Crawl hygiene** (2026-12-04): generated pages carry a weak `ETag` and answer
  `If-None-Match` with a 304 (`_conditional` in `app_factory`; the 304 keeps the 200's
  `Cache-Control`); every `/api/` JSON response is `X-Robots-Tag: noindex` (still
  fetchable for rendering — never Disallow `/api/public` in robots.txt; feeds and images
  are not tagged); pages carry Open Graph/Twitter tags (`seo_html._social_tags`) and
  chapter JSON-LD carries `datePublished`/`dateModified`.

### API-call log retention (`prune_api_calls.py`, 60 days)
`api_calls` holds the full prompt and response of every model call — the largest
table by far (4.6 GB on 2026-10-27; ~1.5 GB/month at the current rate). It is a
debugging record only (the API Calls page, replaying responses through the JSON /
repetition checks); nothing derives from it, and backups already carry it as
schema only. Rows older than **60 days** are deleted daily:
`50 3 * * * cd /home/mdm/t9 && /usr/bin/python3 prune_api_calls.py >> logs/prune_api_calls.log 2>&1`.
- `DatabaseManager.prune_api_calls(days)` (`db/logs_repo.py`) walks the primary key
  from the oldest row and stops at the first row inside the window — `created_at` is
  unindexed, and id order is time order. Batches of 200, each its own commit, so it
  never holds a multi-GB transaction against a table translators insert into.
- `--days N`, `--dry-run`, `--optimize`. Deleting does not shrink the InnoDB file;
  freed pages are reused, so the daily prune holds it at steady state. `--optimize`
  (`OPTIMIZE TABLE`) hands space back to the db host's disk — needed once after the
  first prune, not daily.
- A session straddling the cutoff loses its older chunks; the API Calls page copes.

### Moving between MySQL and SQLite (`sync_databases.py`, rewritten 2026-12-06)
⚠️ **Production runs on SQLite since 2026-12-07** (`/home/mdm/t9/database.db`,
`DB_BACKEND=sqlite`; runbook `SQLiteCutover.md`). The MySQL database on the db host is
the frozen pre-cutover copy, kept for rollback — it is stale, don't read it as live.
The nightly cron is `backup_sqlite.py` now; `backup_mysql.sh` is no longer scheduled.
Both backends stay supported; `DB_BACKEND` picks one and `SQLITE_PATH` (.env) names
the SQLite file (default `database.db` in the code dir — `db_backend.sqlite_path`).
`sync_databases.py --direction m2s|s2m` (**required**; it used to default to `s2m`,
which overwrote MySQL with whatever the stale local database.db held):
- Reads the source in **one consistent snapshot** and **streams** each table (the old
  `fetchall()` of `chapters` took ~4 GB and nearly OOM'd the VM). All tables incl.
  `api_calls`; only `schema_migrations` is skipped. `--init-schema` builds a fresh
  SQLite file with the app's own migrations; `character_fix_cache` (created lazily
  by its module) is created on the destination when missing.
- Re-spells MySQL DATETIME columns (only `chapters.is_proofread`) ⇄ the ISO `Z` text
  SQLite mode writes, and **carries ID counters** (AUTO_INCREMENT ⇄ `sqlite_sequence`),
  so ids of deleted rows are never reissued (`wp_publish_state` had a 1,089 gap).
- **Verifies** every table inside the same source snapshot: row count + an
  order-independent sha256 of each row's normalised values; nonzero exit on any
  mismatch. `--verify-only` re-checks without writing. SQLite targets also get
  `foreign_key_check` (reported) and `quick_check`.
- ⚠️ mysql-connector reads MariaDB's `5.5.5-` handshake as server 5.5.5 and refuses
  `start_transaction(readonly=…)` — the snapshot is opened with raw SQL.
- Migration 40 adds two **SQLite-only** covering indexes (`chapters(book_id,
  chapter_number, published_at)`, `reader_log(book_id, viewed_at)`): small columns
  after big TEXT ones live in overflow pages, so the Library's queries were 231/414 ms
  without them, 5/24 ms with. No-op on MySQL.
- **`backup_sqlite.py`** is the SQLite twin of `backup_mysql.sh`: online backup API
  (one read transaction, writers keep going) → `api_calls` emptied (schema kept) →
  VACUUM → `integrity_check` → gzip → private bucket under `sqlite/`
  (`backup_spaces.py --kind sqlite list|fetch|prune`, retention per kind) → local
  prune only after a verified upload. `backup_sqlite.py restore latest --to new.db`
  never writes over an existing file without `--force`.
- Benchmark (2026-12-06, full copy, same repo methods): SQLite 2–4× faster on reads
  (book page 208→51 ms, Library 376→128, terms 55→20, startup 9.3→2.5 s); the cost is
  one writer at a time across every process (busy_timeout 30 s).

### Database backups
Daily `mysqldump` of the `t9` database to a **private bucket** (DigitalOcean Space or
Cloudflare R2 — see below), run from
this VM (the MySQL grant is host-restricted — `t9@localhost` on the db host is denied,
so dumps cannot run db-side). Cron: `30 3 * * * /home/mdm/t9/backup_mysql.sh`.

- **`backup_mysql.sh`** — dumps → `backups/<db>-<ts>.sql.gz` (atomic `.partial` + `mv`),
  uploads, prunes the bucket, then keeps only the newest dump locally.
  **`SCHEMA_ONLY_TABLES` (currently `api_calls`) is dumped as structure only** —
  two mysqldump passes into one gzip stream: everything else with data, then a
  `--no-data` pass for those tables. `api_calls` is a build-time log of every
  prompt/response (~68% of the database, ~3 GB) that we would not restore; it is
  still CREATEd so a restore comes up with a complete schema, just an empty table.
  The dump went 1.05 GB → 369 MB on 2026-09-12. Concatenated gzip members
  decompress as one file, and mysqldump's header disables FOREIGN_KEY_CHECKS, so
  the split ordering restores cleanly through the unchanged `restore_mysql.sh`.
- **`backup_spaces.py`** — the storage layer (`list` / `upload` / `fetch` / `prune`).
  Standalone boto3: it deliberately imports **no** app modules, so a backup still runs
  on a day when `config`/`settings_store` won't import.
- **`restore_mysql.sh`** — `--list`, `--fetch latest`, `--restore latest --yes-really`.
  `--fetch` verifies the sha256 recorded on the object at upload time.

⚠️ **Never route a dump through `spaces.py`.** That module serves covers/illustrations/
EPUBs from a public bucket (`ACL="public-read"` on Spaces; on R2 the whole bucket is
public through its custom domain) — a dump sent through it is world-readable on the
CDN. `backup_spaces.py` writes to a separate private bucket with no CDN or domain.

**Spaces or R2.** `backup_spaces.py` picks the provider from `BACKUP_BUCKET_ENDPOINT`:
an `*.r2.cloudflarestorage.com` host is R2 (region `auto`, path-style, no ACL — R2
buckets are private by default), anything else is Spaces (`ACL="private"`). An R2
backup bucket **requires** its own `BACKUP_BUCKET_ACCESS_ID`/`SECRET`; the fallback to
`BUCKET_*` is Spaces-only, because on R2 those would be the public media bucket's key.
Retention stays in code (not R2 lifecycle rules) so it is identical on both.

**Retention.** 14 newest dumps, plus the earliest dump of each of the last 6 calendar
months (~7 GB at ~370 MB/dump; it was ~20 GB before `api_calls` data left the dump).
The month is derived from the timestamp in the key,
not the object's `LastModified`. **Fail-safe ordering is load-bearing**: the local prune
runs only after a verified upload (the helper HEADs the object and compares byte counts),
so a failed upload keeps every local copy and exits nonzero. A failed *bucket* prune is
only a warning — it must never skip the local prune, or the VM fills up.

**Config lives in `.env` only** — `BACKUP_BUCKET`, `BACKUP_BUCKET_REGION`,
`BACKUP_BUCKET_ENDPOINT`, and optionally `BACKUP_BUCKET_ACCESS_ID`/`BACKUP_BUCKET_SECRET`
(falling back to `BUCKET_ACCESS_ID`/`BUCKET_SECRET`). Per `settings_store.py`, these must
**not** go in `SCHEMA`: SCHEMA keys are mirrored from `settings.json` into `os.environ`
and would clobber `.env`.

**History.** Until 2026-09-06 backups were scp'd to the db host (7 days there, newest-only
on the VM). That put 9 GB of backups on the 24 GB disk of the one machine whose loss they
exist to survive. The db host now holds none.

### Provider Configuration
The provider system is configured via `providers/models.json`:
- **providers**: Map of provider configurations with API settings and per-provider max_chars
- **aliases**: Short names for providers (e.g., "oai" → "openai", "gemini" → "google")
- **max_chars**: Per-provider chunk sizes optimized for each model's capabilities
- **Extensible**: Add custom providers by editing the JSON file

### 529 "Overloaded" retry
When a provider returns a transient 529 "Overloaded" (the Claude Code CLI prints `API Error: 529 Overloaded`; the Anthropic SDK raises with status 529), the translation engine no longer treats it as a JSON-parse failure. Instead it waits a configurable interval and retries — looping until the service recovers, **without** consuming the per-chunk retry budget (which is reserved for genuine parse/connection errors).
- **Setting**: `overload_retry_wait_seconds` (settings.json, default `300`), mirrored to env `OVERLOAD_RETRY_WAIT_SECONDS`.
- **Detection**: `providers.base.looks_overloaded()` + `OverloadedError`; providers raise `OverloadedError`, and the engine also sniffs response text / exception strings as a safety net. Applies to streaming, non-streaming, and entity-extraction calls.

### Repetition guard (off by default)
The streamed-output repetition detector (`TranslationEngine._detect_repetition`,
called from the stream loop) aborts a chunk that looks like a token-repetition
loop. It was built for a DeepSeek generation that looped on a phrase until it hit
the output cap. **It is off by default since 2026-09-17** —
`repetition_guard` in settings.json (Settings → Translation Safeguards), env
`REPETITION_GUARD`.
- ⚠️ **A false positive presents as an output-token problem and is not one.** The
  guard `break`s out of the stream mid-JSON, so the user sees a malformed
  response truncated at an arbitrary point. Because the abort is client-side it
  reproduces on **every** provider, which makes it look like a model limit. Book
  99 failed ch45/48/49/53 this way across `claude-opus-5` and `kimi-k3` — 18 of
  18 non-empty failures — because those raws close a chapter with the author's
  afterword behind a **17-dash horizontal rule** that the translator faithfully
  reproduced.
- **It can only abort, never repair.** On detection the chunk is retried with the
  same prompt; after `MAX_STREAM_RETRIES` it raises. So a true loop fails the
  chapter either way and the guard's only real benefit is cutting a runaway
  stream off early to save tokens.
- **Layout is exempt, and the bar is high.** `REPETITION_FORMAT_CHARS`
  (dashes, `…`, box drawing U+2500–U+25A0, …) is never a loop at any length;
  everything else needs `REPETITION_MIN_RUN` (40) consecutive characters. 10 was
  below ordinary prose here — accepted translations carry 30-wide ellipsis scene
  breaks and screams like `Kyaaa…ack` (30 a's) and `Bzzz…z` (20 z's), book 42
  especially. The scan is `finditer`, not `search`, so a rule early in the
  200-char tail can't mask a real loop behind it.
- **Diagnosing the next one**: `api_calls` stores every prompt and response (the last 60 days — see "API-call log retention").
  `success=0` with a **non-empty** `response_text` means the guard fired (or the
  response was empty) — not that the provider failed. Replay the stored text
  through `_detect_repetition` to confirm.
- **Sources carrying a 10+ single-char run** (the landmine set, as of
  2026-09-17): book 27 — 340 of 977 chapters, book 83 — 23, book 36 — 11,
  book 99 — 4, book 79 — 2.
- Covered by `tests/test_repetition_guard.py`.

### JSON auto-repair (on by default)
A chunk response that is not valid JSON used to park the job on the JSON Fix modal for
`json_fix_timeout_seconds` (300s) and only then retry — and a parse failure never
consumed one of the two automatic retries. `TranslationEngine._recover_unparseable_chunk`
(both the streaming and non-streaming paths) now decides first, using `json_recovery.py`:
- **Truncated stream** (a bracket or string still open at EOF, `classify()`): **never
  repaired**, retried at once, no modal. Closing the brackets would parse — and save two
  thirds of a chapter as if it were whole (the median truncated response was 63% the
  length of its successful retry). This does not depend on the switch below.
- **Complete but malformed** (an unescaped `"` inside a line is the usual cause, a stray
  `"` before `]` the next): `try_repair()` runs the vendored `json_repair`
  (`vendor/json_repair/`, MIT, 0.63.4 — no apt package exists) and accepts the result
  only if it is lossless: every word/CJK character survives (`normalize()` equality),
  the `content` line count equals the raw array's `","` separator count, no line is JSON
  residue, and every top-level key is an identifier. The text gate alone is not enough —
  json_repair answers a stray quote by turning `],"entities":{` into two more "lines",
  and an inner quote around a comma by splitting the line; every character survives both.
- Anything else retries immediately; the modal (or, on the CLI, `json_fail_debug.txt`
  and a raise) is reached only on the last attempt.
- Measured on api_calls 2026-08-01 → 09-22 (11,891 chunks, 116 unparseable = 1%):
  44 truncated, 40 repaired faithfully, 39 rejected, 0 lossy accepted. The failures were
  logged `success=1` — the api_calls row is written before the parse — so the way to
  find them is to replay `json.loads` over stored responses, not to filter on `success`.
- **Kill switch**: `json_auto_repair` (settings.json, Settings → Translation Safeguards),
  env `JSON_AUTO_REPAIR`. Log lines: `JSON repaired`, `truncated JSON`, `JSON repair
  rejected`; progress phases `json_repaired` / `json_truncated` / `json_repair_rejected`.
- Covered by `tests/test_json_recovery.py`.

### Supported Providers
- **OpenAI**: GPT-4, GPT-3.5-turbo, etc. (max_chars: 5000)
- **DeepSeek**: deepseek-chat (via OpenAI-compatible API) (max_chars: 5000)
- **Anthropic Claude**: Claude 3.5 Sonnet, Claude 3 Opus, Claude 3 Haiku (max_chars: 8000)
- **xAI**: grok-4.5 (default), grok-4.3, grok-4.20 variants — OpenAI-compatible chat-completions API at api.x.ai, reuses OpenAIProvider (max_chars: 8000, alias `grok`, key: `XAI_KEY`)
- **Meta**: muse-spark-1.1 — OpenAI-compatible Meta Model API at api.meta.ai, reuses OpenAIProvider (max_chars: 12000, alias `muse`, key: `META_KEY`; 1M context / 131k max output)
- **Moonshot**: kimi-k3 (default) — OpenAI-compatible API at api.moonshot.ai, reuses OpenAIProvider (max_chars: 8000, alias `kimi`, key: `MOONSHOT_KEY`)
- **Codex CLI** (`codex`, alias `cx`): `providers/codex_provider.py` shells out to `codex exec --json --ephemeral` on the user's ChatGPT login — the counterpart of `claudecode`. System prompt goes in via `-c model_instructions_file=` (replaces Codex's coding-agent base prompt); runs in an empty temp dir, read-only sandbox, `--ignore-user-config`. Agent features are disabled with `-c features.X=false`, **never `--disable X`** — an unknown name is a hard error for `--disable` but only a warning for `-c`, so a Codex release that renames a feature can't break translation. Usage limits ("…or try again at 3:45 PM", every plan's wording) raise `SessionLimitError`; workspace out-of-credits / spend cap too (no reset time → fallback interval); capacity/5xx → `OverloadedError`. No token deltas in `exec --json`: streaming yields the whole answer at turn end. Optional scoped research uses the existing read-only MCP server; see README.md for configuration and historical-data limits. Tests: `tests/test_codex_provider.py` (fake CLI).
- **Antigravity CLI** (`agy`, alias `ag`): `providers/agy_provider.py` shells out to Google's `agy` (Gemini 4 Neon/Hydrogen/Argon, Gemini 3.8 Flash, on the user's Antigravity sign-in). agy is an agent harness (~9.6k tokens of its own instructions plus browser/shell/file tools by default), so each call writes a throwaway workspace holding `.agents/agents/t9-translate.md` with `excludeDefaultComponents: true` and `tools: []` and the translation system prompt as the agent body — only our prompt reaches the model (~430 input tokens on a trivial call). ⚠️ agy stores every call (conversation ~1 MB, search index, first-message previews in `jetbox_summaries_proto.pb`, `cache/last_conversations.json`, a ~20 KB log) with no off switch, and restores a deleted summary row on a later run — so each call gets a **throwaway HOME** (`<tmp>/t9-agy-*/home`) holding a private **copy** of the sign-in (`_LOGIN_FILES`/`_LOGIN_DIRS`: the scope file, the oauth token, settings.json, installation_id, `.gemini/config`) and the whole call dir is removed after. ⚠️ Copies, never symlinks: agy 1.5.12 refreshes the token with an in-place `os.WriteFile`, which through a link truncates the real token. `_publish_login` writes a changed token/scope back only if valid (non-empty, still JSON), under a `flock` on `.t9-login.lock` shared by all T9 processes (tried for 2 s, then the refresh is simply not kept — a translation never blocks on it), and only if the real file still equals the call's snapshot (a newer login wins); the sign-in is also *copied* under a shared hold of that lock (busy for 2 s → `OverloadedError`, so a call never copies a half-written token). The lock is opened `O_NOFOLLOW`, must be a regular file, and run as root only a lock the call just created is chowned (plus the staged token) to the sign-in owner. The Docker wrapper holds the same lock for any direct run (`agy` sign-in, `agy models`) on an fd agy itself inherits, so it lasts exactly as long as agy; a call never saves over a sign-in made meanwhile; outside Docker that guarantee covers T9's own writers only. The call timeout only SIGKILLs the process group; the reader reports "timed out after Ns". Real home = `AGY_HOME` else `$HOME` (scope file via `XDG_CONFIG_HOME` outside Docker); the Docker wrapper honours `AGY_CALL_HOME` and, run as root, chowns a root-made `t9-agy-*` call dir inside `AGY_CALL_TMP` (Python's temp dir) to the sign-in owner, and exits with an error rather than starting agy on a dir it can't read. A keyring sign-in (desktop) is unaffected. Account limits → `SessionLimitError` only with an account noun *and* exhaustion wording ("reached your weekly quota") or an unambiguous pay-as-you-go phrase (spend cap reached, prepaid balance, out of credits); rate limit/429/per-minute quota/"resets in 30 seconds"/5xx/capacity → `OverloadedError`; a limit that lifts within seconds or minutes ("weekly limit … resets in 30 seconds") is `OverloadedError` too; disk quota, "billing is disabled", PERMISSION_DENIED and bare "unavailable" are plain failures (they would otherwise park the queue forever). Plain failures are `ClassifiedProviderError` (`providers/base.py`), which the engine never re-sniffs with `looks_session_limited`/`looks_overloaded`. The engine now closes every provider stream it abandons (`finally` around the stream loop in `translate_chapter`; `StreamingResponse.close()` in `providers/base.py` forwards to the wrapped generator, which is where Claude Code reaps its CLI) — before this, a repetition-guard break or a mid-stream cancel left the CLI process running beside its retry; `tests/test_engine_stream_close.py`. Runs `--agent t9-translate --sandbox --disable-slash-commands`; the user prompt goes in on stdin as one stream-json message (`{"event":"user","message":{"content":…}}`) because prompts exceed the 128 KB argv limit; real text deltas stream back. Effort is part of the model id. Optional scoped research (`supports_mcp_tools = True`): `_copy_login` excludes personal `~/.gemini/config` customizations (`mcp_config.json`, `config.json`, `plugins*`, `hooks.json`, `skills*`, `rules*`, `agents`, `GEMINI.md`, `AGENTS.md`), and `_write_call_configs` writes a clean per-call `mcp_config.json` (empty when off, or only the scoped `t9` server with `X-T9-*` headers, `enabledTools`, eager foreground `tools`, `timeoutSeconds: 15`) and pins `agentMode=""` / `toolPermission="request-review"` / exact `mcp(t9/<tool>)` allow rules (or `deny: ["mcp(*)"]` when off) in the call home's `settings.json`. `_events` allowlists only the 9 `mcp_t9_<tool>` tools when research is active (aborting on any other tool step, including `agy`'s auto-attached `list_resources`/`read_resource`/`manage_task`, or any tool when research is off), counts unique tool-call `step_index`es against `max_turns - 1`, and buffers/strips pre-tool prose (which `agy` otherwise concatenates into `result.response`). ⚠️ `provider_name` is "Antigravity CLI", never "Gemini…": `generate_system_prompt` drops the JSON example for providers named Gemini (native structured output), which agy doesn't have. Docker: pinned release tarball fetched and SHA-256-checked at build (`docker/fetch_agy.py`, `AGY_VERSION` / `AGY_SHA256_*` build args), `docker/agy-wrapper.sh` sets HOME=`AGY_HOME` (`/data/agy`) so the sign-in persists. Tests: `tests/test_agy_provider.py` (fake CLI).
- **Google Gemini**: Gemini 2.5 Flash, Gemini 2.5 Pro, Gemini 1.5 Pro/Flash (max_chars: 6000)
- **Custom**: Easy to add new providers via configuration

## Development Notes

### Dependencies
Install with: `pip install -r requirements.txt`
Key packages: openai, anthropic, google-genai, ebooklib, beautifulsoup4, questionary, rich, pyperclip

### Provider System Development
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

### Database Migration
The system automatically migrates from legacy JSON entity storage to SQLite on first run.
Database file: `database.db` (migrated from `entities.db`)

### Error Handling
Extensive error handling for API failures, file I/O, and database operations. Check logs in debug mode for troubleshooting.

### Testing
No formal test framework currently. Manual testing via CLI commands recommended.

## Recent Improvements (2025-05-30)

### Per-Provider Configuration
- **Moved MAX_CHARS to per-provider basis**: Each provider now has optimized chunk sizes in `models.json`
- **Provider-specific max_chars**: OpenAI/DeepSeek (5000), Claude (8000), Gemini (6000)
- **Legacy fallback**: Global MAX_CHARS environment variable still supported as fallback

### Gemini Provider Enhancements
- **Comprehensive safety settings**: All 5 core Gemini harm categories set to `BLOCK_NONE` to minimize content blocking
- **Removed token limits**: No max_tokens constraint, allowing full ~64k model capacity
- **Cleaned up JSON processing**: Removed problematic JSON cleanup/repair methods, relying on native structured output
- **Improved error handling**: Proper finish reason mapping for better debugging
- **Full streaming support**: Real-time token generation with progress indicators
- **Schema conflict resolution**: Gemini-specific logic to remove JSON schema templates when using structured output

### Template System Improvements
- **Fixed critical entities bug**: `{{ENTITIES_JSON}}` replacement now works correctly for both custom and default system prompts
- **Gemini schema compatibility**: JSON schema template sections are automatically removed for Gemini providers to prevent conflicts with native structured output
- **Template preprocessing**: Improved system prompt generation with provider-specific optimizations

### OpenAI Provider Bug Fixes
- **Parameter filtering**: Provider-specific config parameters (max_chars, default_model, models) no longer passed to OpenAI client constructor
- **Token parameter handling**: Removed hardcoded max_tokens to use model defaults, resolving compatibility with o3-mini and other reasoning models
- **API compatibility**: Fixed support for newer OpenAI models that use different parameter names

### Gemini-Specific Notes
- **Safety Categories Covered**: HARASSMENT, HATE_SPEECH, SEXUALLY_EXPLICIT, DANGEROUS_CONTENT, CIVIC_INTEGRITY
- **Models Supported**: gemini-2.5-flash-preview-05-20, gemini-2.5-pro-preview-05-06, gemini-1.5-pro/flash variants
- **Structured Output**: Uses native Gemini response schemas for JSON generation
- **No Token Limits**: Removed artificial 8192 token constraint to use full model capacity

### Performance Optimizations  
- **Provider chunking**: Each model uses optimal chunk sizes for its capabilities
- **Streaming improvements**: Better progress tracking and token counting
- **Error resilience**: Improved safety filter and token limit handling
- **API compatibility**: Better handling of model-specific parameter requirements

### Testing Status
- **OpenAI o3-mini**: ✅ Working correctly with parameter fixes
- **Claude Sonnet**: ✅ Provider initialization and API calls working
- **Gemini**: ✅ All safety settings and schema handling working
- **Entity management**: ✅ Proper JSON replacement and consistency maintained

### Code Refactoring (2025-05-30)
- **Database Management Refactor**: Renamed `EntityManager` class to `DatabaseManager` to better reflect its expanded responsibilities
- **File Reorganization**: Renamed `entities.py` to `database.py` for clearer module purpose
- **Database File**: Updated from `entities.db` to `database.db` for consistency
- **Scope Expansion**: Class now manages entities, books, chapters, and all database operations in a unified interface
- **Backward Compatibility**: Variable names like `entity_manager` remain unchanged for consistency
