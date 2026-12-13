# Ebook conversion worker: design brief

A brief for building a small, self-contained **EPUB → AZW3 conversion service** on the
home server that already hosts the scraper (2× Xeon E5-2676 v3, 24 cores / 48 threads,
64 GB RAM). T9, the translation system that will call it, runs on a 4-core, 8 GB cloud VM.

You are building the worker. The T9 side is described at the end so the contract makes
sense, but it will be built separately. If a copy of the T9 repo is beside this file, it
is there only as a reference for how conversion is done today; the worker must not import
from it or depend on it.

## Why this exists

T9 publishes each book as an EPUB and a Kindle AZW3. The AZW3 is made by running Calibre's
`ebook-convert` on the finished EPUB.

- `ebook-convert` is **single-threaded and CPU-bound** (elapsed time equals CPU time) and
  peaks around **1.6 GB of RAM** on the largest book.
- T9 converts **one book at a time**, from a cron job, with a hard 15-minute limit.
- The T9 VM has 4 slow shared cores; this server's cores are about 2x faster each, and
  there are 24 of them.

Measured on the largest book (2,836 chapters, 21 MB EPUB, 35 MB AZW3 out), 2026-12-13:

| Host | Calibre | Time |
|---|---|---|
| T9 VM | 9.11.0 | 26 min (timed out at 15 min on every attempt for three weeks) |
| T9 VM | 9.20.0 | 2 min 33 s |
| This server (`deva`) | 9.20.0 | 84 s |

**The Calibre version matters far more than the hardware**: 9.11.0 was about 10x slower
than 9.20.0 on the same machine. The upgrade alone fixed the timeout on the VM. What this
worker adds is **running many conversions at once** (a bulk rebuild of 30 books is serial
on the VM), roughly 2x per-book speed, and taking the CPU and memory load off a small VM
that also serves the public site.

## Scope

In scope: accept an EPUB, convert it to AZW3 with Calibre, hand the AZW3 back. Many jobs
in parallel.

Out of scope:

- **Building the EPUB.** That needs T9's database and cover images, takes seconds to a
  couple of minutes, and stays on the T9 VM.
- **Uploading to object storage.** T9 fetches the result and uploads it itself, so no
  bucket credentials live on this server.
- **Any knowledge of books, versions or chapters.** The worker sees opaque files and an
  opaque key.

Keep it a **separate service from the scraper**: its own process, port, token and job
store. The scraper runs one job at a time by design and conversion must never queue
behind, or block, a scrape. Sharing the host is fine; sharing the queue is not.

## How conversion is done today (reference)

In the T9 repo, `azw3.py::convert_epub_to_azw3` is the whole of it:

```
QT_QPA_PLATFORM=offscreen /opt/calibre/ebook-convert <in>.epub <out>.azw3
```

- No extra flags. The output format is inferred from the `.azw3` extension, so the
  output path must end in `.azw3` (including any temp name).
- `QT_QPA_PLATFORM=offscreen` keeps Calibre's bundled Qt headless.
- Calibre is the upstream isolated bundle in `/opt/calibre`, version **9.20.0** on both
  hosts as of 2026-12-13. Do not use anything older than 9.20.0 (see the table above).
  Report the version from the health endpoint so T9 can notice drift.
- Output is written to a temp file and renamed on success, so a timeout or crash never
  leaves a partial file where a finished one is expected. Do the same.

Other files worth a look if the repo is present: `prewarm_ebooks.py` (the cron job that
decides what to rebuild and currently calls the converter inline), `ebook_build.py`
(locking and version stamps), `scraper_client.py` (the existing client for this server's
scraper: bearer token, submit → poll → fetch result; mirror its feel).

## API

Bearer-token auth on every route except health (`Authorization: Bearer <token>`, token
from the service's own environment, not the scraper's). JSON errors as
`{"error": "..."}`.

### `POST /jobs`: submit a conversion

Request body is the raw EPUB (`Content-Type: application/epub+zip`), with metadata in
query parameters or headers:

| Field | Required | Meaning |
|---|---|---|
| `key` | yes | Opaque idempotency key chosen by the caller (T9 will send something like `124-<version>`). |
| `sha256` | yes | Hex digest of the uploaded bytes. Reject with 400 on mismatch. |
| `format` | no | Output format; only `azw3` for now. Leaves room for others. |
| `timeout_s` | no | Per-job limit, capped by the server's maximum. |

Responses:

- `202 {id, key, status: "queued", ...}` for a new job.
- `200 {…, deduped: true}` when a job with the same `key` **and** `sha256` is already
  queued, running or done and unexpired: return that job instead of starting another.
- Same `key` with a different `sha256` is a new job; cancel the older one if it has not
  finished (the caller has moved on to newer content).
- `413` over the size limit, `507`/`503` when the disk or queue is full.

### `GET /jobs/{id}`: status

```
{id, key, status, queued_at, started_at, finished_at,
 input_bytes, output_bytes, output_sha256, cpu_seconds, error}
```

`status` is one of `queued`, `running`, `done`, `failed`, `cancelled`. `error` carries a
short reason and the tail (last ~2,000 characters) of Calibre's stderr on failure;
`timeout` must be distinguishable from a non-zero exit.

### `GET /jobs/{id}/result`: the AZW3

Streams the file (`application/x-mobi8-ebook`) with `Content-Length` and an
`X-Content-SHA256` header. `409` if the job is not `done`, `410` if the result has
expired.

### `DELETE /jobs/{id}`: cancel or discard

Kills a running conversion (the whole process group), removes a queued one, and deletes
the files of a finished one. T9 calls this after it has fetched a result.

### `GET /jobs`: list

Recent jobs, newest first, optional `?status=`. For debugging and for T9 to reconcile
after a restart.

### `GET /health`

No auth. `{ok, calibre_version, slots, running, queued, disk_free_bytes}`.

## Behaviour

- **Concurrency.** A fixed pool of conversion slots, configurable, default **20**. The
  box has 24 physical cores and hyperthreads add little for this workload; 20 leaves room
  for the scraper and its browser. One `ebook-convert` subprocess per slot.
- **Ordering.** FIFO is fine. If it is cheap, start smaller inputs first when the queue
  is longer than the pool, so one giant book does not delay a batch of small ones.
- **Timeout.** Default 15 minutes per job, configurable, enforced by killing the process
  group. The largest book takes about a minute and a half here, so 15 minutes is ample
  headroom while still catching a hung conversion.
- **Priority.** Run conversions at low CPU priority (`nice`) so scraping stays responsive.
- **Isolation.** Each job gets its own working directory (input, temp output, final
  output). Run as an unprivileged service user. The EPUBs come from T9, but treat them as
  untrusted files anyway: never build a path from the `key` or any uploaded name.
- **Persistence.** Keep job records in something that survives a restart (SQLite is
  enough). On startup, mark jobs that were `running` as `queued` and run them again;
  their inputs are still on disk.
- **Retention.** Delete a finished job's files when T9 deletes the job, or after a TTL
  (24 hours) if it never does. Delete inputs of failed jobs after the same TTL so a
  failure can be reproduced.
- **Limits.** Input size cap of 200 MB (the largest EPUB today is 21 MB). Refuse new
  jobs when free disk drops below a floor.
- **Logging.** One line per state change with the key, sizes and CPU seconds; that is
  the data needed to tune the slot count and timeout.

## Deployment

- A systemd unit (or a container, matching how the scraper is run on this host) that
  restarts on failure.
- Listen only on the interface T9 already uses to reach the scraper, on a different
  port. Do not expose it to the public internet.
- Configuration by environment: token, port, slot count, default and maximum timeout,
  data directory, size cap, TTL.
- A tiny Python client module (`requests` only) with `submit`, `status`, `result`,
  `cancel`, `wait`, in the style of `scraper_client.py`, so T9 can copy it in verbatim.

## Acceptance checks

1. **Baseline.** Convert the largest book's EPUB once on this host and record wall time
   and peak memory. Expect about 84 seconds (measured by hand on this host) against
   2 min 33 s on the T9 VM.
2. **Parallel run.** Submit 20 different EPUBs at once; all finish, none slower than
   about 1.5× its solo time, memory stays well inside 64 GB.
3. **Same output.** An AZW3 from the worker opens on a Kindle or in Calibre's viewer and
   matches a locally converted one in size to within a few percent (same Calibre version).
4. **Dedup.** Submitting the same `key` + `sha256` twice yields one conversion.
5. **Cancel.** `DELETE` on a running job leaves no `ebook-convert` process and no files.
6. **Restart.** Restarting the service mid-run loses no jobs.
7. **Failure.** A corrupt EPUB ends as `failed` with Calibre's message in `error`, and
   the slot is freed.

## The T9 side (context only; built separately)

- A setting for the worker's URL and a token in `.env`. Empty URL means convert locally,
  exactly as today.
- The cron prewarmer becomes two-phase instead of blocking on each book: build the EPUB,
  upload it to the worker, record the job id, move on; on later ticks, poll, download
  finished AZW3 files, verify the SHA-256, stamp and upload them to object storage, then
  delete the job. Job ids are persisted so a new tick resumes polling and never
  resubmits.
- The `key` is the book id plus the content version the EPUB was built from. If the book
  has changed again by the time a result comes back, T9 decides whether to publish it or
  discard it; the worker does not care.
- If the worker is unreachable or a job fails, T9 falls back to local conversion, so
  Kindle files never depend on the home server being up.
- On-demand conversions in the web processes (a reader requesting a book that has no
  AZW3 at all, admin exports) stay local at first.
