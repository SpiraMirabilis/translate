# Automated source scraping

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Automated source scraping (`scrape_sync.py`, `scrape_worker.py`, added 2026-10-26)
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
