# Public reader: terms panel, Library, domain move, publishing, error reports, geoblock

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## "Terms this chapter" — the per-chapter entity index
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

## Public Library page (`web/frontend/src/pages/Library.jsx`, reworked 2026-10-11)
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
- **Status shown to readers** (`public.public_status`): `books.status` describes the original,
  so a `completed` book is served as `ongoing` while new chapters are still in its queue
  (retranslations don't count), or while the last source TOC runs past our highest chapter by
  more than 10% and at least 25 entries (the margin is for notices and afterwords). Library, filter, book page and inlined shells all follow; the
  admin pages show the stored status.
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

## Book page Source panel (2026-12-16)

- The meta line's "Source: Chinese" (`Intl.DisplayNames` on `source_language`) is a
  dotted-underline toggle that opens a small panel under it
  (`components/library/BookSources.jsx`): **Original** = `books.original_url`,
  **Source text** = the confirmed `book_sources`, primary first. Candidates and rejected
  sources never reach the public payload; original works get neither. With nothing
  to list it stays plain text. Links are `nofollow noopener noreferrer`, new tab.
- Payload: `shape_public_book` → `original_url`, `original_site`, `sources: [{url, site}]`
  (API and the inlined `#book-data`). `update_book` purges the book's meta tag on
  `original_url`/source changes, so the edge copy follows.
- Backfill: `backfill_original_urls.py` — a model with web search (`--model provider:model`:
  default `anthropic:claude-sonnet-5-5`, or `claudecode:sonnet` / `codex:…` on the CLI logins,
  via the providers' opt-in `web_search`) proposes the publisher page, the scraper fetches it and the script checks the
  original title and pen name are on it (`verified` → `"apply": true`; `check`,
  `is_source`, `none` otherwise). Dry run writes `/tmp/t9_original_urls/proposals.json`;
  `--apply FILE` after review (never over an existing value without `--overwrite`).

## Reader domain move (reader.boondollars.com → www.boonnovels.org, 2026-12-06)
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

## Chapter publishing (drafts / scheduling)
Per-chapter visibility via `chapters.published_at` (migration 11): **NULL = draft, future = scheduled, past = live**. Visibility is evaluated at query time (`published_at <= now`), so scheduled chapters appear automatically — no cron. All pre-existing chapters were backfilled to their translation_date (everything stayed live).
- **Defaults**: translation-pipeline chapters publish immediately; original-work chapters are born drafts. The "Save as draft(s)" checkbox on the Dashboard and Queue pages overrides the pipeline default (`save_as_draft` run option → `save_chapter(publish=False)`). Re-saves/retranslations never change publish state.
- **Endpoints**: `PUT /api/books/{id}/chapters/{n}/publish` `{published_at: iso|null}` (now / schedule / null=unpublish — no boolean, the timestamp is the whole state); `POST /api/books/{id}/chapters/batch-publish` `{chapters, published_at?, interval_hours?, unpublish?}` — interval staggers ascending chapters for a drip release. Timestamps are naive server-local ISO (matches translation_date; tz-aware inputs converted).
- **Public gating**: `published_only=True` param on `list_chapters`/`get_chapter`/`get_chapters_bulk`/`search_book_chapters` (public.py passes it everywhere), RSS feeds gated in `list_recent_translated_chapters`, public Library uses `published_chapter_count`/`last_published_date` from list_books, comments on unpublished chapters 404, public EPUB generates published-only and regenerates when a scheduled chapter crosses its publish time (version basis = max(modified_date, latest_published_at)).
- **UI**: PublishMenu chip (Draft/Scheduled/Published + publish-now/schedule/unpublish) in both editors' headers (`web/frontend/src/components/PublishMenu.jsx` — note `localIso()`: never use `toISOString()`, UTC breaks the naive-local comparisons); draft/scheduled chips on Books chapter rows; batch **Publish** action on Books with `BatchPublishModal` (start time + stagger interval).

## Reader error reports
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

## Country geoblock (`web/services/geoblock.py`, added 2026-10-29)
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
