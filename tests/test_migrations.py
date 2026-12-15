"""Tests for the versioned migration runner (db/migrations.py)."""
import sqlite3

import pytest

from db.migrations import MIGRATIONS, run_migrations
from db_backend import SQLiteBackend


class CapturingLogger:
    def __init__(self):
        self.lines = []

    def info(self, msg, *a, **k):
        self.lines.append(str(msg))

    debug = warning = error = critical = info


@pytest.fixture
def backend(tmp_path):
    return SQLiteBackend(str(tmp_path / "mig.db"))


def _applied_versions(backend):
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("SELECT version FROM schema_migrations ORDER BY version")
    out = [r[0] for r in cur.fetchall()]
    conn.close()
    return out


def _columns(backend, table):
    conn = backend.get_connection()
    cols = backend.get_table_columns(conn, table)
    conn.close()
    return cols


def test_fresh_db_applies_all_and_creates_schema(backend):
    log = CapturingLogger()
    run_migrations(backend, log)
    assert _applied_versions(backend) == [m.version for m in MIGRATIONS]
    assert {"origin_chapter", "note"} <= _columns(backend, "entities")
    assert "is_proofread" in _columns(backend, "chapters")
    assert {"cover_image", "view_count", "tags", "modules", "is_original"} <= _columns(backend, "books")
    assert "retranslation_reason" in _columns(backend, "queue")
    assert {"wp_link", "wp_slug"} <= _columns(backend, "wp_publish_state")
    assert {"content", "word_count", "kind", "created_at"} <= _columns(backend, "chapter_revisions")


def test_second_run_is_silent_noop(backend):
    run_migrations(backend, CapturingLogger())
    log2 = CapturingLogger()
    run_migrations(backend, log2)
    assert not any("Applied migration" in l for l in log2.lines)
    assert _applied_versions(backend) == [m.version for m in MIGRATIONS]


def test_legacy_db_sweep_no_data_loss(backend):
    """A pre-runner deployment: tables + columns exist, data present, but no
    schema_migrations table. The one-time sweep must not touch the data."""
    # Build the schema the way the app does today, then drop the version table
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("DROP TABLE schema_migrations")
    cur.execute("INSERT INTO books (title, author) VALUES ('Legacy Book', 'A')")
    book_id = cur.lastrowid
    cur.execute(
        "INSERT INTO entities (category, untranslated, translation, last_chapter, book_id) "
        "VALUES ('characters', '张三', 'Zhang San', '7', ?)", (book_id,))
    conn.commit()
    conn.close()

    run_migrations(backend, CapturingLogger())

    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("SELECT title FROM books WHERE id = ?", (book_id,))
    assert cur.fetchone()[0] == "Legacy Book"
    # m002's backfill applies to the pre-existing entity (origin_chapter was NULL)
    cur.execute("SELECT origin_chapter FROM entities WHERE untranslated = '张三'")
    assert cur.fetchone()[0] == 7
    conn.close()
    assert _applied_versions(backend) == [m.version for m in MIGRATIONS]


def test_partially_stripped_legacy_db_gets_columns(backend):
    """Legacy DB missing newer columns: migrations add them and backfill."""
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("DROP TABLE schema_migrations")
    # Simulate an old schema: recreate books without tags/modules/view_count
    cur.execute("ALTER TABLE books DROP COLUMN tags")
    cur.execute("ALTER TABLE books DROP COLUMN modules")
    cur.execute("ALTER TABLE books DROP COLUMN view_count")
    cur.execute("INSERT INTO books (title) VALUES ('Old Book')")
    book_id = cur.lastrowid
    cur.execute(
        "INSERT INTO reader_log (book_id, chapter_number, ip, viewed_at) "
        "VALUES (?, 1, '1.1.1.1', '2026-01-01T00:00:00')", (book_id,))
    conn.commit()
    conn.close()

    log = CapturingLogger()
    run_migrations(backend, log)

    assert {"tags", "modules", "view_count"} <= _columns(backend, "books")
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("SELECT view_count FROM books WHERE id = ?", (book_id,))
    assert cur.fetchone()[0] == 1  # backfilled from reader_log
    conn.close()


def test_legacy_db_gains_original_works_schema(backend):
    """Legacy DB predating m010: no is_original column, no chapter_revisions
    table. The migration must add both."""
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("DROP TABLE schema_migrations")
    cur.execute("DROP TABLE chapter_revisions")
    cur.execute("ALTER TABLE books DROP COLUMN is_original")
    conn.commit()
    conn.close()

    run_migrations(backend, CapturingLogger())

    assert "is_original" in _columns(backend, "books")
    assert {"content", "kind", "created_at"} <= _columns(backend, "chapter_revisions")


def test_legacy_db_gains_entity_note_revisions(backend):
    """Legacy DB predating m018: no entity_note_revisions table. Without it the
    translation model's note revisions would have nowhere to be recorded, which
    is the only thing making them safe to apply."""
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute("DROP TABLE schema_migrations")
    cur.execute("DROP TABLE entity_note_revisions")
    conn.commit()
    conn.close()

    run_migrations(backend, CapturingLogger())

    assert {"entity_id", "previous_note", "new_note", "author", "chapter_number",
            "reason", "shrink", "created_at"} <= _columns(backend, "entity_note_revisions")


def test_versions_are_unique_and_ordered():
    versions = [m.version for m in MIGRATIONS]
    assert versions == sorted(versions)
    assert len(versions) == len(set(versions))


def test_board_upgrade_preserves_threads_and_notification_ids(backend):
    from db.migrations import _SCHEMA_MIGRATIONS_DDL
    conn = backend.get_connection()
    cur = conn.cursor()
    cur.execute(_SCHEMA_MIGRATIONS_DDL['sqlite'])
    for migration in MIGRATIONS:
        if migration.version >= 49:
            break
        migration.apply(conn, cur, backend, CapturingLogger())
        cur.execute("INSERT INTO schema_migrations VALUES (?,?,'test')", (migration.version, migration.name))
    cur.execute("INSERT INTO books (id,title) VALUES (1,'Example')")
    for cid, parent in [(12, None), (13, 12)]:
        cur.execute("""INSERT INTO comments(id,book_id,chapter_number,parent_id,commenter_uuid,
                     display_name,body,ip,created_at,notify_replies)
                     VALUES (?,1,0,?,'guest','Guest','test','local','today',1)""", (cid, parent))
    cur.execute("UPDATE sqlite_sequence SET seq=100 WHERE name='comments'")
    conn.commit()
    conn.close()
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    topic, = conn.execute("SELECT id FROM discussion_topics WHERE opening_id=12 AND book_id=1").fetchone()
    assert conn.execute("SELECT parent_id,notify_replies,topic_id,root_id,depth FROM comments WHERE id=13").fetchone() == (12, 1, topic, 12, 1)
    assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name='comments'").fetchone() == (100,)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # BooksRepo removes forum posts before deleting their book.
    conn.execute("DELETE FROM comments WHERE topic_id=?", (topic,))
    conn.execute("DELETE FROM books WHERE id=1")
    assert conn.execute("SELECT COUNT(*) FROM discussion_topics").fetchone() == (0,)
    assert conn.execute("SELECT COUNT(*) FROM comments").fetchone() == (0,)
    conn.close()


def test_early_discussion_upgrade_backfills_general(backend):
    """The first deployed version of migration 49 had no category column."""
    run_migrations(backend, CapturingLogger())
    with backend.get_connection() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version=51")
        conn.execute("ALTER TABLE discussion_topics DROP COLUMN category")
        conn.execute("INSERT INTO discussion_topics (title,created_at) VALUES ('Early topic','today')")
    conn.close()
    run_migrations(backend, CapturingLogger())
    with backend.get_connection() as conn:
        assert conn.execute("SELECT title,category FROM discussion_topics").fetchall() == [
            ('Early topic', 'general')]
        conn.execute("UPDATE discussion_topics SET category='requests'")
        conn.execute("DELETE FROM schema_migrations WHERE version=51")
    conn.close()
    run_migrations(backend, CapturingLogger())
    conn = backend.get_connection()
    assert conn.execute("SELECT category FROM discussion_topics").fetchone() == ('requests',)
    conn.close()
