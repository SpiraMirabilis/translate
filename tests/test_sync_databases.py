"""sync_databases.py: the verified, streaming MySQL ⇄ SQLite copy.

No MySQL here: the copy/verify/counter functions run SQLite → SQLite (both
`is_mysql=False`), and the MySQL-specific pieces are checked as pure functions.
"""
import datetime
import sqlite3

import pytest

import db_backend
import sync_databases as sd


def make_db(path, rows=(), seq=None):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, "
                 "is_proofread TEXT)")
    conn.executemany("INSERT INTO books (id, title, is_proofread) VALUES (?, ?, ?)", rows)
    if seq is not None:
        conn.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'books'", (seq,))
    conn.commit()
    return conn


ROWS = [(1, "Alpha", None), (2, "Beta\x00 with nul", "2026-10-28T14:09:51Z"),
        (5, "仙逆", None)]


# ---------------------------------------------------------------- values

def test_datetime_spellings_parse_alike():
    want = datetime.datetime(2026, 10, 28, 14, 9, 51)
    assert sd.parse_datetime("2026-10-28 14:09:51") == want
    assert sd.parse_datetime("2026-10-28T14:09:51Z") == want
    assert sd.parse_datetime(want) == want
    assert sd.parse_datetime(None) is None


def test_convert_row_respells_only_datetime_columns():
    row = (7, "t", datetime.datetime(2026, 10, 28, 14, 9, 51))
    assert sd.convert_row(row, [2], to_mysql=False) == (7, "t", "2026-10-28T14:09:51Z")
    assert sd.convert_row((7, "t", "2026-10-28T14:09:51Z"), [2], to_mysql=True) == \
        (7, "t", "2026-10-28 14:09:51")
    assert sd.convert_row((7, "t", None), [2], to_mysql=False) == (7, "t", None)


def test_digest_is_backend_neutral():
    mysql_row = (3, bytearray("仙".encode()), datetime.datetime(2026, 1, 2, 3, 4, 5), True)
    sqlite_row = (3, "仙", "2026-01-02T03:04:05Z", 1)
    assert sd.row_digest(mysql_row, {2}) == sd.row_digest(sqlite_row, {2})


def test_digest_tells_null_from_empty_and_shifted_values():
    assert sd.row_digest((None, "a")) != sd.row_digest(("", "a"))
    assert sd.row_digest(("ab", "c")) != sd.row_digest(("a", "bc"))


# ---------------------------------------------------------------- copy + verify

def test_copy_then_verify_matches(tmp_path):
    src = make_db(tmp_path / "src.db", ROWS)
    dst = make_db(tmp_path / "dst.db", [(9, "stale", None)])
    cols = ["id", "title", "is_proofread"]
    assert sd.copy_table(src, False, dst, False, "books", cols) == 3
    assert dst.execute("SELECT id, title FROM books ORDER BY id").fetchall() == \
        [(1, "Alpha"), (2, "Beta\x00 with nul"), (5, "仙逆")]
    assert sd.verify(src, False, dst, False, [("books", cols)], {}) == []


def test_verify_catches_changed_content_with_same_count(tmp_path):
    src = make_db(tmp_path / "src.db", ROWS)
    dst = make_db(tmp_path / "dst.db", ROWS)
    dst.execute("UPDATE books SET title = 'Alphb' WHERE id = 1")
    dst.commit()
    problems = sd.verify(src, False, dst, False, [("books", ["id", "title", "is_proofread"])], {})
    assert problems and "same count, different content" in problems[0]


def test_verify_catches_missing_row(tmp_path):
    src = make_db(tmp_path / "src.db", ROWS)
    dst = make_db(tmp_path / "dst.db", ROWS[:2])
    assert sd.verify(src, False, dst, False, [("books", ["id", "title", "is_proofread"])], {})


def test_large_tables_stream_in_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(sd, "LARGE_BATCH", 2)
    src = sqlite3.connect(tmp_path / "src.db")
    src.execute("CREATE TABLE chapters (id INTEGER PRIMARY KEY, body TEXT)")
    src.executemany("INSERT INTO chapters VALUES (?, ?)", [(i, "x" * 1000) for i in range(7)])
    src.commit()
    batches = [len(b) for b in sd.stream_rows(src, "chapters", ["id", "body"], False, 2)]
    assert batches == [2, 2, 2, 1]


# ---------------------------------------------------------------- id counters

def test_sqlite_sequence_never_goes_backwards(tmp_path):
    """m2s: MySQL said next id 101 after rows up to 5 were kept — the
    destination must not hand out 6..100 again."""
    dst = make_db(tmp_path / "dst.db", ROWS)

    class FakeMySQL:
        pass

    def fake_next_ids(_conn):
        return {"books": 101}
    sd_next = sd.mysql_next_ids
    try:
        sd.mysql_next_ids = fake_next_ids
        sd.carry_id_counters(FakeMySQL(), True, dst, False, ["books"])
    finally:
        sd.mysql_next_ids = sd_next
    assert sd.sqlite_sequences(dst)["books"] == 100
    dst.execute("INSERT INTO books (title) VALUES ('new')")
    assert dst.execute("SELECT MAX(id) FROM books").fetchone()[0] == 101


# ---------------------------------------------------------------- CLI safety

def test_direction_is_required():
    with pytest.raises(SystemExit):
        sd.main([])


def test_sqlite_path_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "x.db"))
    assert db_backend.sqlite_path() == str(tmp_path / "x.db")
    assert db_backend.create_backend(type("C", (), {"db_backend": "sqlite",
                                                    "script_dir": "/nowhere/"})()).db_path \
        == str(tmp_path / "x.db")
    monkeypatch.delenv("SQLITE_PATH")
    assert db_backend.sqlite_path().endswith("/database.db")


def test_init_schema_builds_the_app_schema(tmp_path, monkeypatch):
    path = tmp_path / "fresh.db"
    sd.init_sqlite_schema(str(path))
    conn = sqlite3.connect(path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"books", "chapters", "entities", "chapter_entities", "api_calls"} <= tables
    import os
    assert "SQLITE_PATH" not in os.environ
