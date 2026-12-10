# NovelUpdates posting

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## NovelUpdates posting (`nu_sync.py`, added 2026-10-29)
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
