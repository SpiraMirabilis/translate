# Infrastructure: ebooks, object storage, CDN edge cache, sitemap, log retention, MySQL⇄SQLite, backups

Moved out of CLAUDE.md (2026-12-09); CLAUDE.md keeps a summary and the load-bearing warnings.

## Ebook artifacts: stale-while-rebuild (EPUB/AZW3)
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

## Object storage providers: Spaces or R2 (`OBJECT_STORE`, added 2026-12-06)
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

## Cloudflare edge cache for reader pages and `/api/public` (`web/cdn_cache.py`, added 2026-12-09)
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

## Sitemap (`sitemap.py`)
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

## API-call log retention (`prune_api_calls.py`, 60 days)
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

## Moving between MySQL and SQLite (`sync_databases.py`, rewritten 2026-12-06)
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

## Database backups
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
