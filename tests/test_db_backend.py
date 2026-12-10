"""Behavior lock-in tests for db_backend.py (SQLite backend)."""
import os

import db_backend
from db_backend import SQLiteBackend, create_backend


class _SqliteConfig:
    db_backend = "sqlite"

    def __init__(self, tmp_path):
        self.script_dir = str(tmp_path) + "/"


def test_create_backend_sqlite(tmp_path):
    backend = create_backend(_SqliteConfig(tmp_path))
    assert isinstance(backend, SQLiteBackend)
    assert backend.name == "sqlite"
    assert backend.db_path == os.path.join(str(tmp_path) + "/", "database.db")


def test_create_backend_sqlite_case_insensitive(tmp_path):
    cfg = _SqliteConfig(tmp_path)
    cfg.db_backend = "  SQLite "
    assert isinstance(create_backend(cfg), SQLiteBackend)


def test_create_backend_unknown_falls_back_to_sqlite(tmp_path):
    cfg = _SqliteConfig(tmp_path)
    cfg.db_backend = "postgres"
    assert isinstance(create_backend(cfg), SQLiteBackend)


def test_sqlite_path_override(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "x.db"))
    assert db_backend.sqlite_path() == str(tmp_path / "x.db")
    assert db_backend.create_backend(type("C", (), {"db_backend": "sqlite",
                                                    "script_dir": "/nowhere/"})()).db_path \
        == str(tmp_path / "x.db")
    monkeypatch.delenv("SQLITE_PATH")
    assert db_backend.sqlite_path().endswith("/database.db")


def test_sqlite_dialect_helpers():
    lite = SQLiteBackend("ignored.db")
    assert "ON CONFLICT(book_id) DO UPDATE SET" in lite.upsert_token_ratio_sql()
    assert "ON CONFLICT(book_id, chapter_number) DO UPDATE SET" in lite.upsert_wp_state_sql()
    assert lite.cap_activity_log_sql().startswith("DELETE FROM activity_log")
    assert len(lite.create_tables_ddl()) > 0
