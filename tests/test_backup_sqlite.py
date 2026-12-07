"""backup_sqlite.py — snapshot, strip, verify; no bucket calls."""
import gzip
import sqlite3

import pytest

import backup_spaces
import backup_sqlite as bs


def make_db(path):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
    conn.execute("CREATE TABLE chapters (id INTEGER PRIMARY KEY, book_id INT, body TEXT)")
    conn.execute("CREATE TABLE api_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, prompt TEXT)")
    conn.execute("CREATE INDEX idx_api ON api_calls(prompt)")
    conn.execute("INSERT INTO books VALUES (1, '仙逆')")
    conn.executemany("INSERT INTO chapters VALUES (?, 1, ?)", [(i, "x" * 500) for i in range(50)])
    conn.executemany("INSERT INTO api_calls (prompt) VALUES (?)", [("p" * 2000,)] * 200)
    conn.commit()
    return conn


@pytest.fixture
def backup_dir(tmp_path, monkeypatch):
    d = tmp_path / "backups"
    monkeypatch.setattr(bs, "BACKUP_DIR", str(d))
    monkeypatch.setattr(bs, "LOG_FILE", str(d / "backup.log"))
    return d


def test_snapshot_includes_uncheckpointed_wal(tmp_path):
    src = tmp_path / "live.db"
    live = make_db(src)            # left open: rows sit in the WAL
    live.execute("INSERT INTO books VALUES (2, 'late')")
    live.commit()
    bs.snapshot(str(src), str(tmp_path / "snap.db"))
    snap = sqlite3.connect(tmp_path / "snap.db")
    assert snap.execute("SELECT COUNT(*) FROM books").fetchone()[0] == 2


def test_strip_keeps_schema_drops_rows(tmp_path):
    make_db(tmp_path / "a.db").close()
    counts = bs.strip_and_check(str(tmp_path / "a.db"))
    assert counts == {"books": 1, "chapters": 50}
    conn = sqlite3.connect(tmp_path / "a.db")
    assert conn.execute("SELECT COUNT(*) FROM api_calls").fetchone()[0] == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"api_calls", "idx_api"} <= names


def test_strip_refuses_empty_snapshot(tmp_path):
    conn = sqlite3.connect(tmp_path / "e.db")
    conn.execute("CREATE TABLE books (id INTEGER)")
    conn.execute("CREATE TABLE chapters (id INTEGER)")
    conn.close()
    with pytest.raises(RuntimeError):
        bs.strip_and_check(str(tmp_path / "e.db"))


def test_local_backup_roundtrip(tmp_path, backup_dir):
    make_db(tmp_path / "live.db").close()
    assert bs.main(["--db", str(tmp_path / "live.db"), "--no-upload"]) == 0
    (gz,) = backup_dir.glob("t9-*.sqlite.gz")
    assert backup_spaces._stamp(gz.name) is not None
    out = tmp_path / "unpacked.db"
    out.write_bytes(gzip.decompress(gz.read_bytes()))
    conn = sqlite3.connect(out)
    assert conn.execute("SELECT title FROM books").fetchone()[0] == "仙逆"
    assert not list(backup_dir.glob("*.partial"))


def test_restore_refuses_existing_target(tmp_path, monkeypatch):
    target = tmp_path / "database.db"
    target.write_bytes(b"live")
    monkeypatch.setattr(backup_spaces, "fetch", lambda *a, **k: pytest.fail("fetched"))
    assert bs.main(["restore", "latest", "--to", str(target)]) == 1
    assert target.read_bytes() == b"live"


def test_kinds_have_separate_prefixes():
    assert backup_spaces.PREFIXES == {"mysql": "mysql/", "sqlite": "sqlite/"}
    assert backup_spaces._stamp("sqlite/t9-20261206-033000.sqlite.gz")
    assert backup_spaces._stamp("mysql/t9-20261206-033000.sql.gz")
