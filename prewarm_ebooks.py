#!/usr/bin/env python3
"""
Prewarm public EPUB + AZW3 artifacts so downloads never wait on generation.

Honors SPACES_ENABLED: with Spaces on, artifacts are prewarmed into the
versioned CDN keys (the public endpoint then redirects to the CDN) and the
local build is deleted once its upload is confirmed — only the `.ver` stamp
stays in epub_cache/, recording which version the CDN serves. With it off,
they're prewarmed into the local epub_cache/ directory (the endpoint serves
those files directly).

Designed to run from cron every 5 minutes. On each tick it:
  1. Takes an exclusive lock so a still-running previous instance blocks this one
     (flock is released automatically if the previous process died).
  2. Bails out early when the machine is under load (translation jobs etc.) so it
     never competes with foreground work.
  3. (Spaces on) deletes any public EPUB/AZW3 still in epub_cache/ that Spaces
     already holds at the same version and size — older builds, or a copy kept
     because its upload failed and was since redone.
  4. Walks every public book with published chapters and, for each:
       - skips the book when both the EPUB and AZW3 are current — checked
         against the versioned Spaces keys, or (Spaces off) against the .ver
         stamps in epub_cache/. A content change moves the book's version basis
         (DatabaseManager.ebook_version_basis) but leaves the old files in place,
         so "not current" means stale-but-servable as often as missing;
       - holds off on a book modified in the last 15 minutes (likely
         mid-translation/edit — don't rebuild on every chapter save) UNLESS the
         copy readers are being served is more than 30 minutes old or missing.
         A book that translates all day therefore refreshes about every half
         hour instead of never;
       - otherwise generates the published-only EPUB and converts it to AZW3,
         uploading to Spaces (confirm, prune stale versions, delete the local
         file) or leaving them on local disk.

The artifacts are byte-for-byte what web/api/public.py serves, so a prewarmed
book makes the public /epub and /azw3 endpoints return immediately.

A tick with nothing to prewarm prints nothing at all, so the cron log only ever
shows real activity (builds, failures). Pass --verbose to log every tick.

Usage:
    python3 prewarm_ebooks.py [--dry-run] [--force] [--book-id N] [--verbose]
                              [--max-load F] [--max-minutes M] [--quiet-minutes Q]
                              [--max-stale-minutes S]

Cron (every 5 min), logging to a file:
    */5 * * * * cd /home/mdm/t9 && /usr/bin/python3 prewarm_ebooks.py >> /home/mdm/t9/logs/prewarm_ebooks.log 2>&1
"""
import argparse
import datetime
import fcntl
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import TranslationConfig
from logger import Logger
from database import DatabaseManager
import spaces
import azw3
import ebook_build
from output_formatter import OutputFormatter

# Lock lives under the project dir, not /tmp — a world-writable predictable
# path lets any local user grab the flock (silently disabling prewarm) or
# plant a symlink.
LOCK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         ".prewarm_ebooks.lock")

# Load ceiling: skip the run when the 1-minute load average exceeds
# cpu_count * MAX_LOAD_PER_CPU. Re-checked before each book so a mid-run spike
# (e.g. a translation job starting) yields the machine promptly.
MAX_LOAD_PER_CPU = 0.7

# Don't build a book that changed within this many minutes — its content version
# is probably still moving as chapters are added/edited...
QUIET_MINUTES = 15

# ...unless the copy being served is older than this. Readers get a stale ebook
# while a book changes, never an unbounded one: an actively translating book is
# never quiet for QUIET_MINUTES, so without a ceiling it would never rebuild.
MAX_STALE_MINUTES = 30

# Soft wall-clock budget for one run. We stop cleanly before the next cron tick
# so work stays incremental and load re-checks stay meaningful; the next tick
# picks up where this one left off.
MAX_RUN_MINUTES = 60.0


# Logging. Cron fires every 5 minutes and most ticks have nothing to build, so a
# quiet run must stay completely silent — the log file should only ever show real
# activity. "Context" lines (mode banner, deferral notices, the closing summary)
# are therefore held back, timestamped at the moment they occur, and printed only
# once the run does actual work. Manual runs (--verbose / --dry-run / --book-id)
# print everything immediately.
_verbose = False
_had_activity = False
_deferred = []


def _fmt(msg):
    return f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"


def _log(msg):
    print(_fmt(msg), flush=True)


def _context(msg):
    """A line worth printing only if this run turns out to have done something."""
    if _verbose or _had_activity:
        _log(msg)
    else:
        _deferred.append(_fmt(msg))  # keep the timestamp from when it happened


def _activity(msg):
    """Real work (a build, a failure): flush any held context, then log."""
    global _had_activity
    _had_activity = True
    while _deferred:
        print(_deferred.pop(0), flush=True)
    _log(msg)


def _acquire_lock():
    """Return an open, flock'd file handle, or None if another instance holds it."""
    fh = open(LOCK_PATH, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def _load_ok(max_load):
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        return True, 0.0
    return load1 <= max_load, load1


def _minutes_since(iso_str):
    """Minutes since an ISO timestamp (naive, server-local like the rest of T9).
    Returns a large number when the timestamp is missing/unparseable so a book
    with no modified_date is never treated as 'too fresh'."""
    if not iso_str:
        return float("inf")
    try:
        dt = datetime.datetime.fromisoformat(str(iso_str).strip().replace("Z", ""))
    except (ValueError, TypeError):
        return float("inf")
    return (datetime.datetime.now() - dt).total_seconds() / 60.0


def _defer_build(mins_since_modified, served_age_minutes, args):
    """True when a stale/missing book should wait for a later tick: it changed
    within --quiet-minutes AND the copy readers are served is younger than
    --max-stale-minutes. A missing copy has infinite age, so it never waits."""
    if args.force:
        return False
    return (mins_since_modified < args.quiet_minutes
            and served_age_minutes < args.max_stale_minutes)


def _build_published_epub(db, config, logger, book, epub_path, version_basis):
    """Generate the published-only EPUB for a book onto epub_path. Returns True on
    success. Mirrors web/api/public.py's generation exactly (content + book_info)."""
    book_id = book["id"]
    book_info = {
        "id": book_id,
        "title": book.get("title", "Unknown"),
        "author": book.get("author") or "Translator",
        "language": book.get("language") or "en",
    }
    if book.get("cover_image"):
        cover_full = os.path.join(config.script_dir, book["cover_image"])
        if os.path.exists(cover_full):
            book_info["cover_image"] = cover_full

    all_chapters = [
        {
            "chapter": ch["chapter"],
            "title": ch.get("title") or f"Chapter {ch['chapter']}",
            "content": ch.get("content", []),
        }
        for ch in db.get_chapters_bulk(book_id, published_only=True)
    ]
    if not all_chapters:
        return False

    formatter = OutputFormatter(config, logger)
    # Build directly onto the cache path (atomic tmp+replace inside) and
    # version-stamp it so the public endpoint agrees the file is current.
    output_path = formatter.save_book_as_epub(all_chapters, book_info, output_path=epub_path)
    if not output_path or not os.path.exists(epub_path):
        return False
    ebook_build.write_stamp(epub_path, version_basis)
    from db.releases import record_epub
    record_epub(db, book_id, all_chapters, version_basis)
    return True


def _process_book(db, config, logger, book, args, azw3_ok, spaces_on):
    """Prewarm one book. Returns a short status string for logging.

    Currency is judged differently by deployment:
      - Spaces on:  against the versioned CDN keys (exact per content version);
        builds are uploaded, confirmed, and deleted locally.
      - Spaces off: against the .ver stamps on the local epub_cache/ files;
        generated files just stay on disk with no upload.
    A stale artifact is still on disk/CDN and still being served, so the
    freshness guard weighs how old that copy is, not just whether it exists.
    """
    book_id = book["id"]
    cache_dir = db._epub_cache_dir()
    epub_path = os.path.join(cache_dir, f"{book_id}.epub")
    azw3_path = os.path.join(cache_dir, f"{book_id}.azw3")

    # Same content-version basis the public endpoint uses (modified_date,
    # ebook_invalidated_at, latest already-passed publish time). Keys derived
    # from this match the endpoint's byte-for-byte, and the local cache files
    # are stamped with it in both modes.
    version_basis, _latest_published = db.ebook_version_basis(book_id, book)

    if spaces_on:
        ver = spaces.epub_version(book_id, version_basis)
        epub_key = spaces.epub_key(config, book_id, ver)
        azw3_key = spaces.azw3_key(config, book_id, ver)
        try:
            have_epub = spaces.exists(config, epub_key)
            have_azw3 = spaces.exists(config, azw3_key) if azw3_ok else True  # can't/needn't build
        except spaces.SpacesUnavailable as e:
            # Transient outage — DON'T treat as missing, or a network blip
            # would trigger a full rebuild + re-upload of every book.
            return f"skip: Spaces unavailable ({e})"
        dest = f"ver {ver}"
    else:
        # Local-only: the on-disk cache is the whole story. The version stamp
        # (not bare existence) decides currency; legacy unstamped files
        # rebuild once and converge onto the stamped scheme.
        have_epub = ebook_build.is_current(epub_path, version_basis)
        have_azw3 = ebook_build.is_current(azw3_path, version_basis) if azw3_ok else True
        dest = "local cache"

    need_epub = not have_epub
    need_azw3 = azw3_ok and not have_azw3
    if not need_epub and not need_azw3:
        return "skip: up-to-date"

    # Freshness guard — don't rebuild a book that's actively changing, unless
    # what readers are getting meanwhile has grown too old (or doesn't exist).
    # With Spaces on the served copy is in the CDN and only its stamp is local.
    mins = _minutes_since(book.get("modified_date"))
    served_age = max(ebook_build.age_minutes(p, require_file=not spaces_on) for p, needed in
                     ((epub_path, need_epub), (azw3_path, need_azw3)) if needed)
    if _defer_build(mins, served_age, args):
        return (f"skip: modified {mins:.0f}m ago (<{args.quiet_minutes:g}m), "
                f"serving a copy {served_age:.0f}m old (<{args.max_stale_minutes:g}m)")

    todo = []
    if need_epub:
        todo.append("epub")
    if need_azw3:
        todo.append("azw3")
    if args.dry_run:
        return f"DRY-RUN would build: {', '.join(todo)} ({dest})"

    # Rebuild the EPUB fresh whenever we're doing any work — AZW3 needs a local
    # source EPUB, and a stale on-disk file might belong to an older version.
    # The per-book EPUB lock is shared with the public endpoints, and held
    # through the AZW3 conversion (lock order EPUB → AZW3, see ebook_build) so
    # the source EPUB can't be offloaded from under it.
    built = []
    with ebook_build.book_lock(cache_dir, book_id):
        if not _build_published_epub(db, config, logger, book, epub_path, version_basis):
            return "error: EPUB generation failed / no chapters"

        if need_epub:
            # Spaces on: upload + confirm, kept on disk until the AZW3 is done.
            # Local-only: the build above already wrote epub_path — that's it.
            if spaces_on and not ebook_build.offload(config, book_id, "epub", epub_path,
                                                     version_basis, drop=False, logger=logger,
                                                     book=book):
                return "error: EPUB upload failed"
            built.append("epub")

        status = None
        if need_azw3:
            with ebook_build.book_lock(cache_dir, f"{book_id}-azw3"):
                if not azw3.convert_epub_to_azw3(epub_path, azw3_path, logger):
                    status = f"partial: built {built or ['(none)']}, AZW3 conversion failed"
                else:
                    ebook_build.write_stamp(azw3_path, version_basis)
                    if spaces_on and not ebook_build.offload(config, book_id, "azw3", azw3_path,
                                                             version_basis, logger=logger,
                                                             book=book):
                        status = f"partial: built {built}, AZW3 upload failed"
                    else:
                        built.append("azw3")

        # The CDN holds the current EPUB either way by now (uploaded above, or
        # already there), so the local one was only the AZW3's source.
        if spaces_on:
            ebook_build.drop_local(epub_path)

    return status or f"built: {', '.join(built)} ({dest})"


def drop_offloaded_copies(db, config, dry_run=False):
    """Spaces on: delete public EPUB/AZW3 files in epub_cache/ that Spaces
    makes redundant. Catches copies from builds that predate offloading and
    from uploads that failed and were later redone. A file goes when either
      - Spaces holds the book's CURRENT version of that format — the public
        endpoint serves it from there and never reads the file (covers legacy
        unstamped AZW3s, and EPUBs rebuilt locally as an AZW3 source); the
        stamp is rewritten to the current version, which is what the CDN now
        serves; or
      - Spaces holds the version the file's stamp records, at the same size.
    Admin "-full" exports (drafts included, never uploaded) are not touched.
    Returns (dropped_count, bytes_freed)."""
    import re
    cache_dir = db._epub_cache_dir()
    if not os.path.isdir(cache_dir):
        return 0, 0
    dropped = freed = 0
    for name in sorted(os.listdir(cache_dir)):
        m = re.fullmatch(r"(\d+)\.(epub|azw3)", name)
        if not m:
            continue
        book_id, fmt = int(m.group(1)), m.group(2)
        path = os.path.join(cache_dir, name)
        lock_id = book_id if fmt == "epub" else f"{book_id}-azw3"
        try:
            with ebook_build.book_lock(cache_dir, lock_id):
                if not os.path.exists(path):
                    continue
                size = os.path.getsize(path)
                current, _ = db.ebook_version_basis(book_id)
                if current is not None and spaces.object_size(
                        config, ebook_build.spaces_key(config, book_id, fmt, current)) is not None:
                    ok = True
                    if not dry_run:
                        ebook_build.drop_local(path)
                        ebook_build.write_stamp(path, current)
                elif dry_run:
                    basis = ebook_build.read_stamp(path)
                    ok = (basis is not None and spaces.object_size(
                        config, ebook_build.spaces_key(config, book_id, fmt, basis)) == size)
                else:
                    ok = ebook_build.drop_if_offloaded(config, book_id, fmt, path)
        except spaces.SpacesUnavailable as e:
            _context(f"Spaces unavailable during local-copy sweep ({e}) — stopping it.")
            break
        except OSError:
            continue
        if ok:
            dropped += 1
            freed += size
    return dropped, freed


def main():
    ap = argparse.ArgumentParser(description="Prewarm public EPUB + AZW3 into Spaces.")
    ap.add_argument("--dry-run", action="store_true", help="Report what would build; change nothing.")
    ap.add_argument("--force", action="store_true", help="Ignore the recent-modification freshness guard.")
    ap.add_argument("--book-id", type=int, default=None, help="Only process this book.")
    ap.add_argument("--max-load", type=float, default=None,
                    help="Skip run if 1-min load average exceeds this (default: cpu_count * %.2f)." % MAX_LOAD_PER_CPU)
    ap.add_argument("--max-minutes", type=float, default=MAX_RUN_MINUTES,
                    help="Soft wall-clock budget for the run (default %.1f)." % MAX_RUN_MINUTES)
    ap.add_argument("--quiet-minutes", type=float, default=QUIET_MINUTES,
                    help="Skip books modified within this many minutes (default %d)." % QUIET_MINUTES)
    ap.add_argument("--max-stale-minutes", type=float, default=MAX_STALE_MINUTES,
                    help="...unless the copy being served is older than this "
                         "(default %d)." % MAX_STALE_MINUTES)
    ap.add_argument("--verbose", action="store_true",
                    help="Log every tick, even when there is nothing to prewarm.")
    args = ap.parse_args()

    # A cron tick with nothing to do prints nothing at all. Manual invocations
    # are chatty so you can see what the run decided.
    global _verbose
    _verbose = args.verbose or args.dry_run or args.book_id is not None

    # 1) Single-instance guard.
    lock = _acquire_lock()
    if lock is None:
        _context("Another instance is running — exiting.")
        return 0

    try:
        config = TranslationConfig()
        logger = Logger(config)

        # Honor SPACES_ENABLED: with Spaces on we prewarm the versioned CDN keys;
        # with it off the public endpoint serves from the local epub_cache/, so we
        # prewarm those files instead.
        spaces_on = spaces.is_enabled(config)
        _context("Spaces enabled — prewarming versioned CDN keys." if spaces_on
                 else "Spaces disabled — prewarming the local epub_cache/ only.")

        # 2) Load guard.
        ncpu = os.cpu_count() or 1
        max_load = args.max_load if args.max_load is not None else ncpu * MAX_LOAD_PER_CPU
        ok, load1 = _load_ok(max_load)
        if not ok:
            _context(f"Load average {load1:.2f} > {max_load:.2f} — deferring. Exiting.")
            return 0

        db = DatabaseManager(config, logger)

        if spaces_on:
            n, freed = drop_offloaded_copies(db, config, dry_run=args.dry_run)
            if n:
                verb = "Would delete" if args.dry_run else "Deleted"
                _activity(f"{verb} {n} local ebook copies already in Spaces "
                          f"({freed / 1048576:.0f} MiB).")

        azw3_ok = azw3.is_available()
        if not azw3_ok:
            _context("ebook-convert not available — will prewarm EPUB only (no AZW3).")

        # Most-viewed first: when a run is cut short (load spike, time budget),
        # the books readers actually download are the ones already warmed.
        books = db.list_books(order_by="popular")
        if args.book_id is not None:
            books = [b for b in books if b["id"] == args.book_id]

        deadline = time.monotonic() + args.max_minutes * 60.0
        n_built = n_skip = n_err = 0

        for book in books:
            if not book.get("is_public", True):
                continue
            if not book.get("published_chapter_count", 0):
                continue

            if time.monotonic() > deadline:
                _context(f"Hit {args.max_minutes:.1f}m run budget — stopping; next tick resumes.")
                break
            ok, load1 = _load_ok(max_load)
            if not ok:
                _context(f"Load rose to {load1:.2f} > {max_load:.2f} mid-run — stopping.")
                break

            try:
                status = _process_book(db, config, logger, book, args, azw3_ok, spaces_on)
            except Exception as e:
                status = f"error: {e}"
            label = f'#{book["id"]} "{book.get("title", "")[:48]}"'
            if status.startswith("built") or status.startswith("DRY-RUN") or status.startswith("partial"):
                n_built += 1
                _activity(f"{label}: {status}")
            elif status.startswith("error"):
                n_err += 1
                _activity(f"{label}: {status}")
            else:
                n_skip += 1  # up-to-date / too-fresh: routine, never worth a log line
                if _verbose:
                    _log(f"{label}: {status}")

        # Only summarises a run that actually did something (or a manual run).
        _context(f"Done. built/attempted={n_built} skipped={n_skip} errors={n_err}")
        return 0
    finally:
        lock.close()  # releases the flock


if __name__ == "__main__":
    sys.exit(main())
