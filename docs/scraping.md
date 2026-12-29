# Automated source scraping

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Automated source scraping (`scrape_sync.py`, `scrape_worker.py`, added 2026-10-26)
Raw chapters are scraped by a separate service on a residential IP (a home server —
data-center IPs get endless Cloudflare challenges; code in `~/scraper/`, client
`scraper_client.py`, copied verbatim from `~/scraper/client/`). The worker can keep **three jobs** in flight.
It polls all active jobs, then scans due tasks by priority and age, skipping busy
sites and books. A title search reserves every adapter. The provider
enforces its own site locks, including aliases. Keep `SITE_ALIASES`
in sync with its multi-domain adapters. Extension jobs use only lane 1,
which also handles NovelUpdates.

- **Docker** (`compose.yaml`): `--profile scraper` adds the scraper itself
  (`ghcr.io/spiramirabilis/t9-scraper`, state in `data/scraper/`, noVNC on
  127.0.0.1:6080) and `t9-scraper-worker` (`scrape_worker.py`, `network_mode:
  service:t9`); `--profile scrape-worker` is the worker alone, for a scraper on
  another machine. The image sets `T9_DOCKER=1`, which makes the `scraper_url` default
  `http://scraper:8787` (else `http://127.0.0.1:8787`; `settings_store.DEFAULT_SCRAPER_URL`).
  Tests: `tests/test_docker_scraper.py`.
- **`t9-scraper.service`** (`deploy/`, user unit) runs `scrape_worker.py`: a loop that
  persists each scraper job id on submit (a restart resumes polling, never resubmits). It also runs the daily sweep
  at each of `scrape_sweep_hours` (05/13/21 server time = UTC) and translation auto-starts. A
  sweep queues **one book every `scrape_toc_spacing_seconds`** (150, across all sites;
  0 = all at once), longest-unswept first, and may run past midnight or into the next slot. Standalone, not a thread in the
  admin app, so admin restarts never interrupt a backfill. `--status` prints all active jobs;
  the admin UI reads its heartbeat from `logs/scrape_worker.json`.
- **Tables** (migration 26): `book_scrape` (per book: `mode` off|queue|auto, `auto_gap`,
  `number_offset`, the cursor, the last TOC read, hold/failure state, `run_options`) and
  `scrape_tasks` (the lane; kinds `toc`, `chapters`, `autostart` — the last never
  touches the scraper — plus the gap checker's `search`, `alt_toc`, `alt_chapters`,
  below). Repo: `db/scrape_repo.py`.
- **Order** = priority then age: TOC checks (10) → catch-ups for auto books (20) →
  catch-ups for queue books (30) → backfills (40) → gap-checker jobs (45). Every chapters task is a chunk of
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
  challenge holds its lane and reserved sites; the scraper itself pings (ntfy) with the noVNC link, the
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
  /api/scrape/sites/refresh`). The sweep skips books on unlisted sites, and books whose status is
  `completed` whatever their mode (since 2026-12-23; the mode is kept, so setting the book
  back to ongoing resumes the checks, and manual checks and running catch-ups still work). A **newly
  listed** site onboards its unlinked, unfinished books with a read-only TOC check
  (`reason="onboard"`, priority 35 — after catch-ups, before backfills); title matches
  link themselves, modes stay off. The first read ever onboards nothing. The rollout
  script takes its default `--sites` from the same endpoint. Tests: `tests/test_scrape_sync.py` (fake
  scraper that asserts one-job-in-flight), `tests/test_scrape_api.py`.

## Source URL lists (`book_sources`, migration 47, 2026-12-14)

- A book has an ordered list of source URLs. `book_sources` rows: `position` 0 = the
  **primary** (the one scraping follows), >0 = confirmed alternates, NULL = `candidate`
  or `rejected` (found by search, kept so a later search doesn't offer them again).
  `books.source_url` stays as a **mirror of the primary** (it has ~23 readers); write
  the list with `update_book(book_id, source_urls=[...])` — the first entry becomes
  `source_url`, the primary-changed reset (`on_source_url_changed`) still fires.
  `update_book(source_url=...)` alone replaces the primary and keeps the alternates.
  `get_book()` returns `source_urls`. Repo: `db/sources_repo.py`.
- ⚠️ `book_scrape` (cursor, link, `number_offset`) is **primary-only**. Alternates hold
  only their TOC and match score, never a cursor.
- Module auto-enable (`modules/base.py`) matches **any** source URL, so an alternate's
  cleaner (novel543 etc.) applies to text fetched from it.
- UI: Edit Book's "Source URLs" is a chip input (`SourceUrlsInput.jsx`): paste or type
  URLs (several at once), × removes, ☆ makes a chip primary. API: `source_urls` on
  `POST/PUT /api/books`. `create_book.py --source-url` may be repeated.
- **`books.original_url`** (migration 54, 2026-12-16): where the novel was first
  published (Qidian, Fanqie, Munpia…). Shown to readers, **never scraped**, so it is
  kept out of the confirmed list: `update_book` raises `ValueError` (the API answers 400)
  when an update would make it equal (by `url_key`) to any confirmed source, by either
  route. A book whose only source *is* the publisher (B53, author.today) leaves it blank.

## Gap checker (`gap_check.py`, `alt_sources.py`, 2026-12-14)

Finds missing chapters, **placeholders** — an author's leave notice (book 136
ch1106: 请假一天, never replaced on uukanshu) or a site's error page saved as the
chapter — and **duplicates** (book 136 ch1160 held ch1159's text), and finds the real
text on another site. **Nothing is replaced on its own**:
the admin clicks Replace.

- **Detectors** (`gap_check.py`, read-only; CLI `python3 gap_check.py -b N | --linked
  | --all [--json] [--store]`):
  `number_gap` (numbers missing from 1..max over chapters ∪ queue), `toc_gap` (primary
  TOC entries before the cursor we don't hold, aligned by title with an LIS),
  `toc_cursor_missing`, `tiny` (below `max(gap_tiny_min_chars, gap_tiny_ratio ×
  median)`; verdict `fetch_error` > `expected` (notice title) > `suspect` (Jev
  filler / notice summary) > `short` (Jev story) > `unknown`) and `alt_gap` (a story
  chapter a confirmed alternate lists between two shared chapters that the primary
  lacks; `free` says whether its number is unused — otherwise it needs renumbering,
  QueueNumberingRepair.md, never automatic), `duplicate` (ch n's source is ≥ 60%
  the same as **any earlier chapter's** in the book, by shared 8-character runs over the
  larger set; different chapters of one book share a few percent, garbled or part-repeated
  copies 60–90%). `candidate_pairs` indexes ten-character samples over the whole book, so
  only likely pairs are compared: 4–8 s for the largest books. The later chapter is
  flagged, `detail.of` names the one it copies (n−1 or n−2 if either matches, else the
  closest match). When 4+ chapters share one text (`DUP_STUB_GROUP`; book 177 had another
  novel's ending under seven titles) the first is flagged too, with `detail.shared_by`; a
  first chapter is never offered for removal. Texts under `gap_tiny_min_chars` are left to
  `tiny`. Until 2026-12-26 only n−1 and n−2 were compared, at 90%, which missed books 89
  (four chapters off), 145 and 149 (the book listed twice). A repeated stat sheet can be a
  false alarm (book 39 ch130): Dismiss it), and `source_mismatch` (the translator's summary
  opens with a warning that the source is wrong — another novel, a repeat, scrambled;
  `source_flag` reads the models' own wordings and skips other bracketed review notes; left
  out when a `duplicate` or a placeholder already explains the chapter).
- **The translator's warning alerts at once**: `gap_check.note_translated` runs when `ui.py`
  saves a translation, **even with `gap_check_enabled` off**: a new `source_mismatch` finding,
  a red activity line, an email and an ntfy push (the NovelUpdates alert address and URL),
  once per finding. A clean retranslation resolves it. The chapter is still saved and
  published. The 2026-12-14 sweep found 29 in 16 books.
- **Findings** are stored in `gap_findings` (UNIQUE book, chapter, kind): `open` →
  `ready` (real text found, in `detail.alt`) → `fixed`; `dismissed` sticks across
  audits; a finding no longer detected → `resolved`. Non-suspect tiny chapters are
  kept as `info` so Jev's verdict is reused while the length is unchanged.
- **Worker** (when `gap_check_enabled`): `ScrapeEngine.gap_step` audits one linked book
  per tick whose `book_scrape.gap_audited_at` is older than `gap_audit_days`; every
  ingested chunk is audited at once. A book's first audit searches for other sources.
- **Finding text** (`alt_sources.plan_fetches`): a placeholder younger than 7 days is
  first re-read from the **primary** once `gap_recheck_hours` have passed (authors
  usually fix it in place); then from a confirmed alternate (its TOC entry by title,
  else by number); with no alternate, a title search. Fetched text must pass
  `check_replacement`: ≥ the tiny threshold, ≥ `gap_alt_min_ratio` × ours, not a
  notice, and not ch n±1's text (an off-by-one alignment). Failures are listed under
  `detail.rejected_alts` and the next source is tried. Fetched text is tidied
  (`tidy_lines`: a first line that is only the chapter title, markup leftovers like
  twkan's trailing `>`); the book's ingest modules (trad→simp, twkan ad stripper) run
  at Replace. An error page (`fetch_error`) or a duplicate is re-read from the primary
  at once. A duplicate skips the length ratio (it is full length); the copy coming back
  is refused because ch n itself still holds it. A fetched chapter whose title differs
  from our stored Chinese heading is refused (`title_mismatch`; notice headings and
  English titles aren't compared) — that catches an entry two or more off, which the
  n±1 text check can't (book 177's map was three off).
- **Which side of a duplicate is the copy** (`alt_sources.triage_duplicate`, run by
  `plan_fetches` and stored as `detail.triage`, redone whenever the set of sources
  with a TOC changes). Titles first — `title_at`: the stored heading / queued title,
  else the primary TOC entry ch n maps to:
  - **same title** (book 199: 第336章 and 第337章 both 懸念編織 on every site — the
    chapter posted twice). Each source is asked what it lists between the repeat and
    our next chapter's entry (looking back ≤30 entries). A different chapter there →
    `action: "fetch"` (that entry, title check skipped) → Replace ch n. Nothing on
    any source, **with at least one alternate among them** (the primary made the
    repeat, so it can't vouch alone) → `action: "remove"`: the finding goes `ready`
    with `detail.resolution = "remove"`, and **Remove the repeat** (its own click with a
    confirm; never part of Replace all — `remove_repeat`) drops the queued item or
    deletes the saved chapter and records its number as a *dismissed* `number_gap`
    (a skipped number). No next chapter (the repeat is the last) → undecided.
  - **different titles**: first the **title words** (`title_owner`): the two-character
    terms of each title (simplified; terms only one title has; particles like 的/一个
    dropped) looked up in the shared text. One title with a hit and the other none
    owns the text (`triage.owner`). Book 15: the text shared by 第1045章 獻上忠誠，古神？
    and 第1046章 有效期矩陣成型，法旨 mentions 古神 and none of 1046's words → ch1046
    is the copy. Owner "n" sets `detail.target = of` straight away. Without a verdict
    the alternates decide: an *alternate* (never the primary — serving the shared text
    under ch n's title is how the copy happened) returning the shared text for ch n's
    own title flips it (`target = of`, `flip_site`, `tried` restarts, the old list →
    `tried_for_n`) — **undone** (`copy_on_both`) as soon as an alternate also serves
    the shared text under ch `of`'s title: mirrors (ixdzs8, sto9 copy twkan) carry the
    copy on both titles, which proves nothing. Replace rewrites the target (ch `of`;
    `_replace_reason` names ch n as what it copied).
  - **The primary again, daily** (`plan_fetches` step 3, `PRIMARY_RECHECK_DAYS` 30):
    once no source is left to try, a placeholder or duplicate goes back to the primary
    every `gap_recheck_hours` while the finding is under a month old — twkan fixes
    duplicates itself, after a while. `ScrapeEngine.recheck_step` (hourly, from
    `gap_step` when no audit is due) runs `plan_fetches` for `books_to_recheck`.
  The range analysis (`gap_repair`) skips a TOC entry repeating the title just
  before it, so a removed repeat isn't offered back as a missing chapter.
- **Which TOC entry is ch n** (`primary_entry_for`), in order: a unique title match on
  the stored heading, read from its 第N章 (some sites prefix the book's title); the
  number map walked back from the cursor; the single entry between ch n−1 and n+1 (an
  unnumbered 番外); a short title whose number agrees; the single entry the site
  numbers n (none when numbering restarts per volume).
- **Search** = the scraper's `POST /search` (`names` = `books.source_title`, `author` =
  the CJK part of `books.author`). Exact hits become `candidate` sources; their TOC is
  read (`alt_toc`) and aligned with the primary's (LIS over normalized titles), scored over the stretch
  both TOCs cover — a mirror that stopped updating is judged on what it has, and
  scaled down below 30 matched titles: ≥ 0.8 in order, unless the site shows a different author → confirmed (joins `source_urls`); < 0.3 →
  rejected (`detail.rejected_by = "score"`, re-scored on the next read; an admin
  reject sticks); otherwise it stays a candidate for the admin. An exact title is not proof
  of the same book. Searches per book are limited to one per `gap_search_retry_days`
  (the UI's "Find other sources" forces one). Gap jobs never count against the book's
  scrape failures (`_fail(count_book=False)`).
- ⚠️ **Auto-translate waits** on a queued chapter with an open/ready `tiny` finding of
  verdict `fetch_error`/`suspect`, or a `duplicate` finding (`queued_placeholders` in
  `autostart_eligibility`) — otherwise the notice or copy is what gets translated and published.
- **Replace** (`alt_sources.replace_chapter`): a queued chapter has its queued text
  swapped (source ingest cleaners applied); a translated one is re-queued at the front
  with the new text as its stored source and translated at once with the auto-translate
  model (refused while the book is translating — so several Replaces on one book need
  the first to finish — or **Replace all**). The model's retranslation note says what the old source was
  (`_replace_reason`: a placeholder, or a copy of ch `of`).
- **UI**: **Scraping → Gaps** (`/scraping/gaps`, `pages/Gaps.jsx`; the nav shows the
  sub-link while you're in the Scraping section — `children` on a `Layout.jsx` nav
  entry) lists every book's findings, grouped by book (books with text found first),
  status chips (needs a look / text found / still looking / closed, filtered server-side)
  and kind chips (filtered client-side, with counts), Replace/Dismiss per finding and
  **Replace all N found** per book. A book's title (or **Fix gaps…**) opens the **Gaps
  window** (`GapsModal.jsx`; also Source Scraping → "Open gaps…", which no longer
  embeds the findings): Missing chapters (below), Placeholders & duplicates (Replace,
  Replace all), Only on another source (alt_gap: **Fetch from <site>** → checked like a
  placeholder's text → **Add as ch N** at its free number; a taken number points to
  QueueNumberingRepair.md; one inside a missing range defers to that range), and the
  Sources section (`GapsPanel.jsx::SourcesSection`: Confirm/Reject/Re-check, add by URL,
  Find other sources). `GapsPanel.jsx` now only holds these shared pieces. The `/scraping` badge and book rows count books
  with ready findings or open placeholder/duplicate ones; the Gaps badge counts those
  findings. API: `GET /api/gaps?statuses=&kinds=`, `GET /api/gaps/count`,
  `GET /api/books/{id}/gaps`, `POST …/gaps/audit`, `POST …/gaps/{fid}`
  (replace|dismiss|reopen), `POST …/gaps/replace-all` (`alt_sources.replace_ready`:
  highest chapter first, then one auto-translate-model job for the re-queued ones;
  while the book translates only queued chapters are swapped), `POST …/sources` (add),
  `POST …/sources/{sid}` (confirm|reject|forget|recheck), `POST …/sources/search`.
- **Missing ranges** (`gap_repair.py`, `GET /api/books/{id}/gaps/ranges`): a run
  a..b of numbers held neither saved nor queued. For each source with a TOC (primary
  first, then confirmed alternates) our ch a-1 and b+1 are located — primary via
  `primary_entry_for`, alternates by the stored heading's `match_key` — and the story
  entries between them counted (notes such as 请假 aside). It **fits** only when the
  count equals the free numbers **and** the source's own numbers run one by one inside
  the run (`_numbering_skew`; B28's wfxs/biquge matched on count only because each
  dropped 第482章 and listed a 请假 — a fill would have put everything after it one off).
  The border isn't judged: sites jump or mistype numbers there (B174 第246→267章,
  B134 第1100章 for 1110) and position is still right. A neighbour with no stored
  heading whose number-map entry is a few off goes by the site's own number instead
  (`_undrifted`; B212 repeats 第890章 and skips 951, so the map ran one off below that
  and Fill offered 第255章 for the missing 254); never in a book with a number offset,
  which may hold for only part of it. Every source with nothing
  between our neighbours → `kind: "hole"` (a skipped number; Dismiss accepts it).
  One entry too many everywhere, with a free number h just below and ch h+1..a-1
  reading one behind their numbers (B28: a 请假条 took ch244, ch245–250 hold
  第244–249章) → a **shift** suggestion. `POST …/gaps/shift {first,last}`
  (`shift_run`) renumbers only the currently suggested run, never while translating,
  then re-audits; it changes those chapters' reader URLs, so the UI confirms first.
  `POST …/gaps/fill {first,last,source_id}` (`fill_range`) queues `alt_chapters` tasks
  with `options.fill` (one fill per book at a time; chunks of `scrape_chunk_size` TOC
  positions, `max_chapters` = the span). `on_fill` queues each fetched page at **its
  mapped number** (never numbered from titles), refusing a number taken meanwhile, a
  page whose title disagrees with its TOC entry (`title_mismatch`), <50 chars, an
  error page, or the text of a chapter we already have (`_already_held`: compared with
  ours around the mapped number and around the page's own 第N章); then queues the next chunk, and after the last re-audits and, in auto
  mode, asks for an autostart.
- Settings (Settings → Scraping → Gap checker): `gap_check_enabled` (off by default), `gap_tiny_min_chars` 300,
  `gap_tiny_ratio` 0.3, `gap_alt_min_ratio` 3, `gap_recheck_hours` 24,
  `gap_audit_days` 7, `gap_search_retry_days` 7.
- Tests: `tests/test_gap_check.py` (detectors), `tests/test_alt_sources.py` (two-site
  fake scraper: search → confirm → fetch → Replace), `tests/test_book_sources.py`,
  `tests/test_gap_repair.py` (the B28 shift → chunked fill, refusals, alt_gap add);
  frontend `GapsModal.test.jsx`.
