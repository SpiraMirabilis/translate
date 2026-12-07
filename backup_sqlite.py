#!/usr/bin/env python3
"""
Daily backup of the t9 SQLite database — the SQLite twin of backup_mysql.sh.

    backup_sqlite.py                     # snapshot → gzip → private bucket → prune
    backup_sqlite.py --no-upload         # local snapshot only (testing)
    backup_sqlite.py restore latest --to /path/new.db   # fetch + verify + unpack

How a backup goes:
  1. A consistent snapshot through SQLite's online backup API, in one step (one
     read transaction). In WAL mode readers don't block writers, so the app
     keeps running; the snapshot is a single instant.
  2. SCHEMA_ONLY_TABLES (api_calls, as in backup_mysql.sh) are emptied in the
     snapshot — table and indexes kept, so a restore has the full schema —
     then VACUUM compacts it.
  3. PRAGMA integrity_check must say "ok", and books/chapters must be
     non-empty, or nothing is uploaded.
  4. gzip → backups/t9-<ts>.sqlite.gz (atomic .partial + rename), uploaded to
     the PRIVATE backup bucket under sqlite/ (backup_spaces.py --kind sqlite,
     which verifies the byte count by HEAD and stores the sha256).
  5. Bucket prune (14 daily + 6 monthly, sqlite/ only) — a failure is only a
     warning. Then, only after a verified upload, local dumps other than the
     newest are deleted. A failed upload keeps everything and exits nonzero.

Standalone on purpose (no config/settings_store/db_backend imports), like
backup_spaces.py: a backup must work on a day the app doesn't import. It opens
the file with sqlite3 directly because the online backup API is a property of
the SQLite file, the way mysqldump is of the MySQL server.

The database path: --db, else SQLITE_PATH from .env, else database.db here.
Cron (after a cutover to SQLite):
    30 3 * * * /usr/bin/python3 /home/mdm/t9/backup_sqlite.py
"""
import argparse
import datetime
import glob
import gzip
import os
import shutil
import sqlite3
import sys

import backup_spaces

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
BACKUP_DIR = os.path.join(PROJECT_DIR, "backups")
LOG_FILE = os.path.join(BACKUP_DIR, "backup.log")
SCHEMA_ONLY_TABLES = ("api_calls",)
NAME_PREFIX = "t9-"
SUFFIX = ".sqlite.gz"


def log(msg):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as fh:
        fh.write(f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n")
    print(msg)


def fail(msg):
    log(f"BACKUP FAILED: {msg}")
    print(f"BACKUP FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def db_path(arg=None):
    path = arg or backup_spaces._env("SQLITE_PATH") or os.path.join(PROJECT_DIR, "database.db")
    return os.path.abspath(path)


def snapshot(src_path, dest_path):
    """Consistent copy of src_path at dest_path via the online backup API."""
    if not os.path.exists(src_path):
        raise FileNotFoundError(src_path)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=60)
    dst = sqlite3.connect(dest_path)
    try:
        src.execute("PRAGMA busy_timeout = 60000")
        src.backup(dst, pages=-1)   # one step = one read transaction = one instant
    finally:
        dst.close()
        src.close()


def strip_and_check(path, schema_only=SCHEMA_ONLY_TABLES):
    """Empty the schema-only tables, VACUUM, integrity-check. Returns
    {table: rowcount} for a few sanity tables. Raises on any problem."""
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode = DELETE")  # a self-contained single file
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in schema_only:
            if t in tables:
                conn.execute(f"DELETE FROM {t}")
        conn.commit()
        conn.execute("VACUUM")
        (res,) = conn.execute("PRAGMA integrity_check").fetchone()
        if res != "ok":
            raise RuntimeError(f"integrity_check: {res}")
        counts = {}
        for t in ("books", "chapters", "entities"):
            if t in tables:
                (counts[t],) = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()
        for t in ("books", "chapters"):
            if not counts.get(t):
                raise RuntimeError(f"snapshot has no rows in {t}")
        return counts
    finally:
        conn.close()


def gzip_file(src, dest, level=6):
    tmp = dest + ".partial"
    with open(src, "rb") as fin, gzip.open(tmp, "wb", compresslevel=level) as fout:
        shutil.copyfileobj(fin, fout, 4 * 1024 * 1024)
    os.replace(tmp, dest)


def backup(args):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)
    src = db_path(args.db)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{NAME_PREFIX}{stamp}{SUFFIX}"
    out = os.path.join(BACKUP_DIR, name)
    raw = os.path.join(BACKUP_DIR, f".{NAME_PREFIX}{stamp}.sqlite.partial")

    log(f"Starting SQLite backup of {src} -> {out} (schema-only: {', '.join(SCHEMA_ONLY_TABLES)})")
    try:
        snapshot(src, raw)
        counts = strip_and_check(raw)
        gzip_file(raw, out)
    except Exception as e:
        for p in (raw, out + ".partial"):
            if os.path.exists(p):
                os.remove(p)
        fail(f"snapshot failed: {e}")
    finally:
        if os.path.exists(raw):
            os.remove(raw)
    log(f"Backup OK ({os.path.getsize(out) / 1e6:.0f} MB; "
        + ", ".join(f"{k} {v}" for k, v in counts.items()) + ")")

    if args.no_upload:
        return 0

    prefix = backup_spaces.PREFIXES["sqlite"]
    try:
        ok = backup_spaces.upload(out, prefix=prefix)
    except Exception as e:
        ok = False
        log(f"upload error: {e}")
    if not ok:
        fail(f"upload of {name} to the backup bucket failed — keeping all local backups")
    log(f"Uploaded {name} to the backup bucket")

    try:
        backup_spaces.prune(prefix=prefix)
        log("Bucket prune OK")
    except Exception as e:
        log(f"WARNING: bucket prune failed (backups intact, extra objects retained): {e}")

    removed = 0
    for p in glob.glob(os.path.join(BACKUP_DIR, f"{NAME_PREFIX}*{SUFFIX}")):
        if os.path.basename(p) != name:
            os.remove(p)
            removed += 1
    log(f"Local prune: {removed} older file(s) removed, kept {name}")
    return 0


def restore(args):
    """Fetch a snapshot (sha256-verified) and unpack it to a NEW file. Never
    writes over an existing database unless --force — and never do that with
    the app running."""
    target = os.path.abspath(args.to)
    if os.path.exists(target) and not args.force:
        print(f"ERROR: {target} exists; restore to a new path (or --force with every "
              "service stopped).", file=sys.stderr)
        return 1
    dest = args.dest or os.path.join(BACKUP_DIR, "restore")
    gz = backup_spaces.fetch(args.name, dest, backup_spaces.PREFIXES["sqlite"])
    if not gz:
        return 1
    tmp = target + ".partial"
    with gzip.open(gz, "rb") as fin, open(tmp, "wb") as fout:
        shutil.copyfileobj(fin, fout, 4 * 1024 * 1024)
    conn = sqlite3.connect(tmp)
    (res,) = conn.execute("PRAGMA integrity_check").fetchone()
    conn.close()
    if res != "ok":
        os.remove(tmp)
        print(f"ERROR: restored file fails integrity_check: {res}", file=sys.stderr)
        return 1
    for side in ("-wal", "-shm"):
        if os.path.exists(target + side):
            os.remove(target + side)
    os.replace(tmp, target)
    print(f"Restored {os.path.basename(gz)} -> {target} (integrity ok). "
          "api_calls comes back empty by design.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="database file (default: SQLITE_PATH from .env, else database.db)")
    ap.add_argument("--no-upload", action="store_true", help="local snapshot only")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("restore", help="fetch + verify + unpack a snapshot to a new file")
    p.add_argument("name", help="'latest' or a key/name under sqlite/")
    p.add_argument("--to", required=True, help="path of the database file to create")
    p.add_argument("--dest", help="download directory (default backups/restore)")
    p.add_argument("--force", action="store_true", help="overwrite --to if it exists")
    args = ap.parse_args(argv)
    if args.cmd == "restore":
        return restore(args)
    return backup(args)


if __name__ == "__main__":
    sys.exit(main())
