#!/usr/bin/env python3
"""
Copy the whole database between the SQLite and MySQL backends, and prove the
copy is exact.

Usage:
    python3 sync_databases.py --direction m2s --dry-run      # counts + schema check
    python3 sync_databases.py --direction m2s --sqlite-path staging.db --init-schema
    python3 sync_databases.py --direction m2s --verify-only  # compare, write nothing
    python3 sync_databases.py --direction s2m                # SQLite → MySQL (rollback)

--direction is required: there is no default. (It used to default to s2m,
which replaces the MySQL data with whatever the local database.db holds.)

Reads MySQL connection details from .env (same vars the app uses). The SQLite
file is --sqlite-path, else SQLITE_PATH, else database.db next to this script.

How a run goes:
  1. Schema check. Table and column lists are INTROSPECTED from both sides; a
     table or column on one side only is a hard failure before anything is
     written (`--init-schema` first creates a fresh SQLite file's schema by
     running the app's own migrations). Tables a module creates lazily
     (LAZY_TABLES) are created on the destination instead.
  2. The source is read inside ONE consistent snapshot (MySQL: START
     TRANSACTION WITH CONSISTENT SNAPSHOT; SQLite: one read transaction), so
     the copy is a single instant even if something writes meanwhile — stop
     every writer before a real cutover anyway.
  3. Each destination table is emptied and refilled, streamed in batches:
     memory stays flat (the old fetchall() of `chapters` took ~4 GB).
  4. Values that differ only in spelling are converted: MySQL DATETIME columns
     (chapters.is_proofread) ⇄ the ISO-8601 'Z' text SQLite mode writes.
  5. ID counters are carried over (MySQL AUTO_INCREMENT ⇄ sqlite_sequence), so
     an id handed out before — and deleted since — is never handed out again.
  6. Verification, inside the same source snapshot: per table, row count and an
     order-independent digest of every row (values normalised so the two
     spellings of a datetime compare equal). Any mismatch exits nonzero.
     SQLite destinations also get PRAGMA foreign_key_check + quick_check.

`schema_migrations` is excluded — each side's migration bookkeeping is its
own business.
"""

import argparse
import datetime
import hashlib
import os
import sys
import time


# Migration bookkeeping — never mirrored.
EXCLUDED_TABLES = {"schema_migrations"}

# Tables a module creates on first use (not through migrations), with a DDL
# valid on both backends: created on the destination when the source has them.
def _lazy_tables():
    from character_fix_cache import _DDL as fix_cache_ddl
    return {"character_fix_cache": fix_cache_ddl}

# Tables whose rows can individually be huge (LONGTEXT chapter bodies, whole
# prompts); written in small batches so a MySQL packet stays small.
LARGE_TABLES = {"chapters", "queue", "chapter_revisions", "api_calls"}
BATCH = 1000
LARGE_BATCH = 20

# Parents before children, so a partially-completed run (crash mid-way)
# fails FK-forward rather than leaving child rows pointing at nothing.
# Tables not listed here sort after these, alphabetically.
PREFERRED_ORDER = ["books", "chapters", "entities", "queue"]

MYSQL_DT_FMT = "%Y-%m-%d %H:%M:%S"
SQLITE_DT_FMT = "%Y-%m-%dT%H:%M:%SZ"   # what SQLite mode writes (chapters_repo._proofread_timestamp)


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------

def default_sqlite_path():
    from db_backend import sqlite_path
    return sqlite_path()


def get_sqlite_conn(path, must_exist=True):
    import sqlite3
    if must_exist and not os.path.exists(path):
        print(f"ERROR: SQLite database not found at {path} (use --init-schema to create one)")
        sys.exit(1)
    conn = sqlite3.connect(path, timeout=30.0)
    conn.execute("PRAGMA foreign_keys = OFF")  # we control insert order
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def get_mysql_conn():
    try:
        import mysql.connector
    except ImportError:
        print("ERROR: mysql-connector-python is not installed.")
        print("       sudo apt-get install python3-mysql.connector")
        sys.exit(1)

    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "localhost"),
        user=os.getenv("MYSQL_USER", ""),
        password=os.getenv("MYSQL_PASS", ""),
        database=os.getenv("MYSQL_DB", "t9"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        charset="utf8mb4",
        collation="utf8mb4_unicode_ci",
        autocommit=False,
    )


def begin_snapshot(conn, is_mysql):
    """Start the read transaction every source read happens in. Ends whatever
    implicit transaction the schema queries left open first."""
    conn.commit()
    if is_mysql:
        # Raw SQL: mysql-connector reads MariaDB's '5.5.5-' handshake prefix as
        # server 5.5.5 and refuses start_transaction(readonly=…).
        cur = conn.cursor()
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cur.close()
    else:
        conn.execute("BEGIN")


def init_sqlite_schema(path):
    """Create a fresh SQLite file's schema with the app's own migrations, so it
    is exactly what the app would build."""
    saved = {k: os.environ.get(k) for k in ("DB_BACKEND", "SQLITE_PATH")}
    os.environ["DB_BACKEND"] = "sqlite"
    os.environ["SQLITE_PATH"] = os.path.abspath(path)
    try:
        from config import TranslationConfig
        from database import DatabaseManager
        from logger import Logger
        config = TranslationConfig()
        config.db_backend = "sqlite"
        DatabaseManager(config, Logger(config))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# ---------------------------------------------------------------------------
# Schema introspection
# ---------------------------------------------------------------------------

def list_tables(conn, is_mysql):
    cursor = conn.cursor()
    if is_mysql:
        cursor.execute("SHOW TABLES")
        tables = [row[0] for row in cursor.fetchall()]
    else:
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")
        tables = [row[0] for row in cursor.fetchall()]
    cursor.close()
    return sorted(t for t in tables if t not in EXCLUDED_TABLES)


def list_columns(conn, table, is_mysql):
    cursor = conn.cursor()
    if is_mysql:
        cursor.execute(f"SHOW COLUMNS FROM `{table}`")
        cols = [row[0] for row in cursor.fetchall()]
    else:
        cursor.execute(f"PRAGMA table_info({table})")
        cols = [row[1] for row in cursor.fetchall()]
    cursor.close()
    return cols


def mysql_datetime_columns(mysql_conn):
    """{table: {column}} for DATETIME/TIMESTAMP/DATE columns on the MySQL side —
    the only columns whose values are spelled differently on SQLite."""
    cur = mysql_conn.cursor()
    cur.execute("SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND DATA_TYPE IN ('datetime', 'timestamp', 'date')")
    out = {}
    for table, col in cur.fetchall():
        out.setdefault(table, set()).add(col)
    cur.close()
    return out


def build_schema(src_conn, src_is_mysql, dst_conn, dst_is_mysql):
    """Introspect both sides; return ordered [(table, columns)] or die on
    any table/column mismatch."""
    src_tables = list_tables(src_conn, src_is_mysql)
    dst_tables = list_tables(dst_conn, dst_is_mysql) if dst_conn else None

    errors = []
    if dst_tables is not None:
        for t in src_tables:
            if t not in dst_tables:
                errors.append(f"table '{t}' exists in source but not destination")
        for t in dst_tables:
            if t not in src_tables:
                errors.append(f"table '{t}' exists in destination but not source")

    schema = []
    for t in src_tables:
        src_cols = list_columns(src_conn, t, src_is_mysql)
        if dst_conn is not None and t in (dst_tables or []):
            dst_cols = list_columns(dst_conn, t, dst_is_mysql)
            only_src = sorted(set(src_cols) - set(dst_cols))
            only_dst = sorted(set(dst_cols) - set(src_cols))
            if only_src:
                errors.append(f"{t}: column(s) {only_src} exist in source but not destination")
            if only_dst:
                errors.append(f"{t}: column(s) {only_dst} exist in destination but not source")
        schema.append((t, src_cols))

    if errors:
        print("ERROR: schema mismatch between source and destination — refusing to sync.")
        for e in errors:
            print(f"  - {e}")
        print("\nRun the app once against the out-of-date side so its migrations "
              "apply (or --init-schema for a new SQLite file), then re-run this sync.")
        sys.exit(1)

    def sort_key(item):
        name = item[0]
        try:
            return (0, PREFERRED_ORDER.index(name))
        except ValueError:
            return (1, name)
    schema.sort(key=sort_key)
    return schema


def create_lazy_tables(src_conn, src_is_mysql, dst_conn, dst_is_mysql):
    """Create on the destination any lazily-created table the source has."""
    src = set(list_tables(src_conn, src_is_mysql))
    dst = set(list_tables(dst_conn, dst_is_mysql))
    made = []
    for table, ddl in _lazy_tables().items():
        if table in src and table not in dst:
            cur = dst_conn.cursor()
            cur.execute(ddl)
            cur.close()
            dst_conn.commit()
            made.append(table)
    return made


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------

def parse_datetime(value):
    """A datetime from either spelling ('2026-10-28 14:09:51',
    '2026-10-28T14:09:51Z', a datetime), naive UTC. None stays None."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day)
    s = value.decode() if isinstance(value, (bytes, bytearray)) else str(value)
    dt = datetime.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def convert_row(row, dt_idx, to_mysql):
    """Re-spell datetime columns for the destination backend."""
    if not dt_idx:
        return row
    row = list(row)
    for i in dt_idx:
        dt = parse_datetime(row[i])
        row[i] = None if dt is None else dt.strftime(MYSQL_DT_FMT if to_mysql else SQLITE_DT_FMT)
    return tuple(row)


def norm_value(value, is_dt=False):
    """Backend-neutral spelling of one value, for the digest."""
    if value is None:
        return "\x00"
    if is_dt:
        try:
            dt = parse_datetime(value)
            return "\x00" if dt is None else dt.strftime(MYSQL_DT_FMT)
        except ValueError:
            pass
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "surrogateescape")
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def row_digest(row, dt_idx=()):
    h = hashlib.sha256("\x1f".join(norm_value(v, i in dt_idx)
                                   for i, v in enumerate(row)).encode("utf-8", "surrogateescape"))
    return int.from_bytes(h.digest()[:16], "big")


# ---------------------------------------------------------------------------
# Read / write / verify
# ---------------------------------------------------------------------------

def stream_rows(conn, table, columns, is_mysql, batch=BATCH):
    """Yield lists of rows, `batch` at a time, without buffering the table."""
    col_list = ", ".join(f"`{c}`" if is_mysql else f'"{c}"' for c in columns)
    cursor = conn.cursor(buffered=False) if is_mysql else conn.cursor()
    cursor.execute(f"SELECT {col_list} FROM {table}")
    try:
        while True:
            rows = cursor.fetchmany(batch)
            if not rows:
                break
            yield rows
    finally:
        cursor.close()


def _cursor(conn):
    """A cursor that may be read partly (mysql-connector's default unbuffered
    cursor raises 'Unread result found' on the next statement otherwise)."""
    try:
        return conn.cursor(buffered=True)
    except TypeError:          # sqlite3
        return conn.cursor()


def count_rows(conn, table):
    cur = _cursor(conn)
    cur.execute(f"SELECT COUNT(*) FROM {table}")
    n = cur.fetchone()[0]
    cur.close()
    return n


def table_fingerprint(conn, table, columns, is_mysql, dt_cols=()):
    """(row count, order-independent digest of every row)."""
    dt_idx = {i for i, c in enumerate(columns) if c in dt_cols}
    count, acc = 0, 0
    big = table in LARGE_TABLES
    for rows in stream_rows(conn, table, columns, is_mysql, LARGE_BATCH * 10 if big else BATCH):
        for row in rows:
            acc = (acc + row_digest(row, dt_idx)) % (1 << 128)
        count += len(rows)
    return count, acc


def copy_table(src_conn, src_is_mysql, dst_conn, dst_is_mysql, table, columns, dt_cols=()):
    """Empty the destination table and stream every source row into it.
    Returns the number of rows written. Commits on the destination."""
    dt_idx = [i for i, c in enumerate(columns) if c in dt_cols]
    batch = LARGE_BATCH if table in LARGE_TABLES else BATCH
    cur = dst_conn.cursor()
    if dst_is_mysql:
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        cur.execute(f"TRUNCATE TABLE `{table}`")
        col_list = ", ".join(f"`{c}`" for c in columns)
        ph = ", ".join(["%s"] * len(columns))
    else:
        cur.execute(f"DELETE FROM {table}")
        col_list = ", ".join(f'"{c}"' for c in columns)
        ph = ", ".join(["?"] * len(columns))
    sql = f"INSERT INTO {table} ({col_list}) VALUES ({ph})"
    # mysql-connector turns executemany into one multi-row INSERT — one
    # packet — so huge rows go to MySQL one at a time (max_allowed_packet).
    one_by_one = dst_is_mysql and table in LARGE_TABLES
    written = 0
    for rows in stream_rows(src_conn, table, columns, src_is_mysql, batch):
        if dt_idx:
            rows = [convert_row(r, dt_idx, to_mysql=dst_is_mysql) for r in rows]
        if one_by_one:
            for r in rows:
                cur.execute(sql, r)
        else:
            cur.executemany(sql, rows)
        written += len(rows)
    if dst_is_mysql:
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    dst_conn.commit()
    cur.close()
    return written


def mysql_next_ids(mysql_conn):
    """{table: next AUTO_INCREMENT value}."""
    cur = mysql_conn.cursor(dictionary=True)
    cur.execute("SHOW TABLE STATUS")
    out = {r["Name"]: int(r["Auto_increment"]) for r in cur.fetchall() if r.get("Auto_increment")}
    cur.close()
    return out


def sqlite_sequences(sqlite_conn):
    try:
        return {name: int(seq) for name, seq in
                sqlite_conn.execute("SELECT name, seq FROM sqlite_sequence")}
    except Exception:
        return {}


def sqlite_autoincrement_tables(sqlite_conn):
    return {name for (name,) in sqlite_conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE '%AUTOINCREMENT%'")}


def carry_id_counters(src_conn, src_is_mysql, dst_conn, dst_is_mysql, tables):
    """Make the destination hand out ids no lower than the source would —
    including ids of rows deleted since (they may still be referenced from
    outside the database: emails, links, logs)."""
    if src_is_mysql:
        nexts = mysql_next_ids(src_conn)
        autoinc = sqlite_autoincrement_tables(dst_conn)
        for table in tables:
            if table not in autoinc:
                continue
            (max_id,) = dst_conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()
            seq = max(int(max_id), nexts.get(table, 1) - 1, sqlite_sequences(dst_conn).get(table, 0))
            cur = dst_conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = ?", (seq, table))
            if cur.rowcount == 0:
                dst_conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (table, seq))
        dst_conn.commit()
    else:
        seqs = sqlite_sequences(src_conn)
        cur = _cursor(dst_conn)
        for table in tables:
            if "id" not in list_columns(dst_conn, table, True):
                continue
            cur.execute(f"SELECT COALESCE(MAX(id), 0) FROM `{table}`")
            max_id = int(cur.fetchone()[0])
            cur.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT = {max(max_id, seqs.get(table, 0)) + 1}")
        dst_conn.commit()
        cur.close()


def verify(src_conn, src_is_mysql, dst_conn, dst_is_mysql, schema, dt_cols):
    """Compare every table; return a list of mismatch descriptions."""
    problems = []
    for table, columns in schema:
        dts = dt_cols.get(table, set())
        t = time.time()
        s = table_fingerprint(src_conn, table, columns, src_is_mysql, dts)
        d = table_fingerprint(dst_conn, table, columns, dst_is_mysql, dts)
        ok = s == d
        print(f"  {table:<26} {s[0]:>9} rows  {'ok' if ok else 'MISMATCH'}  ({time.time() - t:.1f}s)",
              flush=True)
        if not ok:
            problems.append(f"{table}: source {s[0]} rows / destination {d[0]} rows"
                            + ("" if s[0] != d[0] else " (same count, different content)"))
    if not dst_is_mysql:
        fk = dst_conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            tables = sorted({r[0] for r in fk})
            print(f"  foreign_key_check: {len(fk)} orphan row(s) in {tables} "
                  "(copied as they are in the source)")
        (qc,) = dst_conn.execute("PRAGMA quick_check").fetchone()
        if qc != "ok":
            problems.append(f"quick_check: {qc}")
    return problems


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description="Copy the database between SQLite and MySQL, verified.")
    parser.add_argument("--direction", "-d", choices=["s2m", "m2s"], required=True,
                        help="s2m = SQLite→MySQL, m2s = MySQL→SQLite")
    parser.add_argument("--sqlite-path", default=None,
                        help="SQLite file (default: SQLITE_PATH, else database.db here)")
    parser.add_argument("--init-schema", action="store_true",
                        help="m2s: create the SQLite file's schema via the app's migrations first")
    parser.add_argument("--dry-run", "-n", action="store_true",
                        help="Schema check + row counts; write nothing.")
    parser.add_argument("--verify-only", action="store_true",
                        help="Compare source and destination; write nothing.")
    parser.add_argument("--yes", "-y", action="store_true", help="Don't ask before replacing data.")
    args = parser.parse_args(argv)
    # Here, not at import: importing this module (tests) must not load .env.
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

    sqlite_path = os.path.abspath(args.sqlite_path or default_sqlite_path())
    if args.init_schema:
        if args.direction != "m2s":
            parser.error("--init-schema only applies to m2s")
        print(f"Creating schema in {sqlite_path} …")
        init_sqlite_schema(sqlite_path)

    if args.direction == "s2m":
        src_label, dst_label = f"SQLite ({sqlite_path})", "MySQL"
        src_conn, src_is_mysql = get_sqlite_conn(sqlite_path), False
        dst_conn, dst_is_mysql = get_mysql_conn(), True
        mysql_conn = dst_conn
    else:
        src_label, dst_label = "MySQL", f"SQLite ({sqlite_path})"
        src_conn, src_is_mysql = get_mysql_conn(), True
        dst_conn, dst_is_mysql = get_sqlite_conn(sqlite_path), False
        mysql_conn = src_conn

    print(f"Direction: {src_label} → {dst_label}")
    dt_cols = mysql_datetime_columns(mysql_conn)
    if dst_is_mysql:
        mysql_conn.commit()   # end the implicit read; the destination writes later

    writing = not (args.dry_run or args.verify_only)
    if writing:
        made = create_lazy_tables(src_conn, src_is_mysql, dst_conn, dst_is_mysql)
        if made:
            print(f"Created lazily-made table(s) on the destination: {', '.join(made)}")
    elif args.dry_run:
        # A real run would create lazily-made tables first; don't fail on them.
        missing = set(_lazy_tables()) - set(list_tables(dst_conn, dst_is_mysql))
        EXCLUDED_TABLES.update(missing)

    schema = build_schema(src_conn, src_is_mysql, dst_conn, dst_is_mysql)
    begin_snapshot(src_conn, src_is_mysql)

    if args.dry_run:
        total = 0
        print(f"\n{'Table':<26} {'Rows':>10}")
        print("-" * 37)
        for table, _cols in schema:
            n = count_rows(src_conn, table)
            total += n
            print(f"{table:<26} {n:>10}")
        print("-" * 37)
        print(f"{'TOTAL':<26} {total:>10}")
        print("\nDry run complete. Schemas match; no data written.")
        return 0

    if writing:
        print(f"\nThis will REPLACE all data in {dst_label}.")
        if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
            print("Aborted.")
            return 1
        if not dst_is_mysql:
            dst_conn.execute("PRAGMA journal_mode = WAL")
            dst_conn.execute("PRAGMA synchronous = OFF")   # bulk load; re-run on a crash
        start = time.time()
        total = 0
        for table, columns in schema:
            t = time.time()
            print(f"  {table:<26} ", end="", flush=True)
            n = copy_table(src_conn, src_is_mysql, dst_conn, dst_is_mysql, table, columns,
                           dt_cols.get(table, set()))
            total += n
            print(f"{n:>9} rows  ({time.time() - t:.1f}s)", flush=True)
        carry_id_counters(src_conn, src_is_mysql, dst_conn, dst_is_mysql, [t for t, _ in schema])
        if not dst_is_mysql:
            dst_conn.execute("PRAGMA synchronous = NORMAL")
            dst_conn.execute("ANALYZE")
            dst_conn.commit()
            dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        print(f"\nCopied {total} rows in {time.time() - start:.1f}s.")

    print("\nVerifying (same source snapshot) …")
    problems = verify(src_conn, src_is_mysql, dst_conn, dst_is_mysql, schema, dt_cols)
    src_conn.close()
    dst_conn.close()
    if problems:
        print("\nVERIFY FAILED:")
        for p in problems:
            print(f"  - {p}")
        return 2
    print("\nVerified: every table matches row for row.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
