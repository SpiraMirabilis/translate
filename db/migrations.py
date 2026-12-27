"""
Versioned schema migrations.

Replaces the inline column-existence probes that DatabaseManager ran on every
startup: each migration runs exactly once per database, recorded in the
schema_migrations table.

Compatibility matrix (all must work):
  * fresh install            — no tables: migration 1 creates the baseline
    schema, 2..N find their columns present (baseline DDL is current) and
    no-op, then all are recorded.
  * legacy deployment        — all tables/columns exist but no
    schema_migrations table: every migration runs once; each is internally
    guarded (add_column_if_missing / WHERE ... IS NULL backfills) so the
    sweep is a no-op, then versions are recorded and never run again.
  * already-versioned DB     — versions recorded: nothing runs.

Each migration's `apply(conn, cursor, backend, logger)` must be idempotent.
"""
import datetime
from dataclasses import dataclass
from typing import Callable

_SCHEMA_MIGRATIONS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INT PRIMARY KEY,
            name       VARCHAR(255) NOT NULL,
            applied_at DATETIME NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
}


@dataclass
class Migration:
    version: int
    name: str
    apply: Callable  # (conn, cursor, backend, logger) -> None


def add_column_if_missing(conn, cursor, backend, table, column, ddl_sqlite, ddl_mysql=None):
    """ALTER TABLE ... ADD COLUMN guarded by a column-existence probe.

    Returns True if the column was added (lets callers gate one-time backfills
    on fresh column creation).
    """
    if column in backend.get_table_columns(conn, table):
        return False
    cursor.execute(ddl_mysql if (backend.name == "mysql" and ddl_mysql) else ddl_sqlite)
    return True


# ---------------------------------------------------------------------------
# Migrations (absorbed verbatim from DatabaseManager._initialize_database)
# ---------------------------------------------------------------------------

def _m001_baseline(conn, cursor, backend, logger):
    """Create all tables from the backend's baseline DDL (IF NOT EXISTS)."""
    for ddl in backend.create_tables_ddl():
        try:
            cursor.execute(ddl)
        except Exception as e:
            # MySQL raises on CREATE INDEX for an index that already exists
            # (no IF NOT EXISTS form pre-8.0.29) — tolerate exactly that;
            # any other DDL failure is real and must surface.
            msg = str(e).lower()
            if "duplicate key name" in msg or "already exists" in msg:
                continue
            logger.error(f"Baseline DDL failed: {e}\nStatement: {ddl.strip()[:200]}")
            raise


def _m002_entities_origin_chapter(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "entities", "origin_chapter",
                          "ALTER TABLE entities ADD COLUMN origin_chapter INTEGER")
    # Backfill: set origin_chapter = last_chapter for entities missing it.
    # Only copy values that are actually numeric (SQLite allows text in
    # INTEGER columns, MySQL doesn't).
    if backend.name == "mysql":
        cursor.execute(
            "UPDATE entities SET origin_chapter = CAST(last_chapter AS SIGNED) "
            "WHERE origin_chapter IS NULL AND last_chapter IS NOT NULL "
            "AND last_chapter REGEXP '^[0-9]+$'")
    else:
        # Same numeric guard as MySQL — SQLite happily stores text in an
        # INTEGER column, so an unguarded copy propagated junk values.
        cursor.execute(
            "UPDATE entities SET origin_chapter = CAST(last_chapter AS INTEGER) "
            "WHERE origin_chapter IS NULL AND last_chapter IS NOT NULL "
            "AND last_chapter GLOB '[0-9]*' AND NOT last_chapter GLOB '*[^0-9]*'")
    if cursor.rowcount > 0:
        logger.info(f"Backfilled origin_chapter for {cursor.rowcount} entities")


def _m003_entities_note(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "entities", "note",
                          "ALTER TABLE entities ADD COLUMN note TEXT")


def _m004_chapters_is_proofread(conn, cursor, backend, logger):
    added = add_column_if_missing(
        conn, cursor, backend, "chapters", "is_proofread",
        "ALTER TABLE chapters ADD COLUMN is_proofread TEXT",
        "ALTER TABLE chapters ADD COLUMN is_proofread DATETIME NULL")
    if added:
        return
    # Column pre-exists: migrate legacy INTEGER (0/1) values to timestamps.
    if backend.name == "mysql":
        cursor.execute(
            "SELECT DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chapters' "
            "AND COLUMN_NAME = 'is_proofread'")
        row = cursor.fetchone()
        if row and row[0] == "int":
            now = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("ALTER TABLE chapters ADD COLUMN is_proofread_new DATETIME NULL")
            cursor.execute("UPDATE chapters SET is_proofread_new = ? WHERE is_proofread = 1", (now,))
            cursor.execute("ALTER TABLE chapters DROP COLUMN is_proofread")
            cursor.execute("ALTER TABLE chapters CHANGE COLUMN is_proofread_new is_proofread DATETIME NULL")
            logger.info("Migrated is_proofread from INT to DATETIME (MySQL)")
    else:
        cursor.execute("SELECT COUNT(*) FROM chapters WHERE is_proofread = '1' OR is_proofread = '0'")
        if cursor.fetchone()[0] > 0:
            now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            cursor.execute("UPDATE chapters SET is_proofread = ? WHERE is_proofread = '1'", (now,))
            cursor.execute("UPDATE chapters SET is_proofread = NULL WHERE is_proofread = '0'")
            logger.info("Migrated is_proofread from boolean to timestamp")


def _m005_books_columns(conn, cursor, backend, logger):
    for column, ddl, ddl_mysql in [
        ("cover_image", "ALTER TABLE books ADD COLUMN cover_image TEXT", None),
        ("categories", "ALTER TABLE books ADD COLUMN categories TEXT", None),
        ("is_public", "ALTER TABLE books ADD COLUMN is_public INTEGER DEFAULT 1", None),
        ("total_source_chapters", "ALTER TABLE books ADD COLUMN total_source_chapters INTEGER", None),
        ("status", "ALTER TABLE books ADD COLUMN status TEXT DEFAULT 'ongoing'",
         "ALTER TABLE books ADD COLUMN status VARCHAR(32) DEFAULT 'ongoing'"),
        ("comments_enabled", "ALTER TABLE books ADD COLUMN comments_enabled INTEGER DEFAULT 1", None),
        ("source_url", "ALTER TABLE books ADD COLUMN source_url TEXT", None),
        ("notes", "ALTER TABLE books ADD COLUMN notes TEXT", None),
        ("trad_to_simp", "ALTER TABLE books ADD COLUMN trad_to_simp INTEGER DEFAULT NULL", None),
        ("tags", "ALTER TABLE books ADD COLUMN tags TEXT", None),
        ("modules", "ALTER TABLE books ADD COLUMN modules TEXT", None),
    ]:
        if add_column_if_missing(conn, cursor, backend, "books", column, ddl, ddl_mysql=ddl_mysql):
            logger.info(f"Added {column} column to books table")


def _m006_books_view_count(conn, cursor, backend, logger):
    if add_column_if_missing(
            conn, cursor, backend, "books", "view_count",
            "ALTER TABLE books ADD COLUMN view_count INTEGER NOT NULL DEFAULT 0"):
        cursor.execute("""
            UPDATE books
            SET view_count = COALESCE(
                (SELECT COUNT(*) FROM reader_log WHERE reader_log.book_id = books.id),
                0
            )
        """)
        logger.info("Backfilled view_count from reader_log")


def _m007_comments_notify_replies(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "comments", "notify_replies",
                          "ALTER TABLE comments ADD COLUMN notify_replies INTEGER NOT NULL DEFAULT 0")


def _m008_queue_retranslation_reason(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "queue", "retranslation_reason",
                          "ALTER TABLE queue ADD COLUMN retranslation_reason TEXT")


def _m009_wp_state_link_slug(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "wp_publish_state", "wp_link",
                          "ALTER TABLE wp_publish_state ADD COLUMN wp_link TEXT")
    add_column_if_missing(conn, cursor, backend, "wp_publish_state", "wp_slug",
                          "ALTER TABLE wp_publish_state ADD COLUMN wp_slug TEXT")


_CHAPTER_REVISIONS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS chapter_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            title TEXT,
            content TEXT NOT NULL,
            word_count INTEGER,
            kind TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS chapter_revisions (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            title VARCHAR(500),
            content LONGTEXT NOT NULL,
            word_count INTEGER,
            kind VARCHAR(10) NOT NULL DEFAULT 'manual',
            created_at VARCHAR(50) NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m010_original_works(conn, cursor, backend, logger):
    if add_column_if_missing(conn, cursor, backend, "books", "is_original",
                             "ALTER TABLE books ADD COLUMN is_original INTEGER NOT NULL DEFAULT 0"):
        logger.info("Added is_original column to books table")
    cursor.execute(_CHAPTER_REVISIONS_DDL[backend.name])
    try:
        cursor.execute("CREATE INDEX idx_chapter_revisions_chapter "
                       "ON chapter_revisions(book_id, chapter_number)")
    except Exception:
        # Index already exists (fresh installs create it via baseline DDL)
        pass


def _m011_chapter_publishing(conn, cursor, backend, logger):
    """Per-chapter publish state: published_at NULL = draft, future =
    scheduled, past = publicly visible. Everything that existed before this
    feature was already live, so backfill to the translation date."""
    if add_column_if_missing(
            conn, cursor, backend, "chapters", "published_at",
            "ALTER TABLE chapters ADD COLUMN published_at TEXT",
            "ALTER TABLE chapters ADD COLUMN published_at VARCHAR(50)"):
        now = datetime.datetime.now().isoformat()
        cursor.execute(
            "UPDATE chapters SET published_at = COALESCE(translation_date, ?) "
            "WHERE published_at IS NULL", (now,))
        logger.info(f"Backfilled published_at for {cursor.rowcount} chapters")


_POLISH_JOBS_DDL = {
    "sqlite": ["""
        CREATE TABLE IF NOT EXISTS polish_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER,
            chapter_number INTEGER,
            status TEXT NOT NULL DEFAULT 'running',
            model TEXT,
            text_chars INTEGER,
            truncated INTEGER NOT NULL DEFAULT 0,
            error TEXT,
            created_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """, """
        CREATE TABLE IF NOT EXISTS polish_suggestions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            ord INTEGER NOT NULL DEFAULT 0,
            find_text TEXT NOT NULL,
            replace_text TEXT NOT NULL,
            reason TEXT,
            occurrences INTEGER,
            status TEXT NOT NULL DEFAULT 'open',
            resolved_at TEXT,
            FOREIGN KEY(job_id) REFERENCES polish_jobs(id) ON DELETE CASCADE
        )
    """],
    "mysql": ["""
        CREATE TABLE IF NOT EXISTS polish_jobs (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER,
            chapter_number INTEGER,
            status VARCHAR(16) NOT NULL DEFAULT 'running',
            model VARCHAR(100),
            text_chars INTEGER,
            truncated TINYINT NOT NULL DEFAULT 0,
            error TEXT,
            created_at VARCHAR(50) NOT NULL,
            finished_at VARCHAR(50),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """, """
        CREATE TABLE IF NOT EXISTS polish_suggestions (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            job_id INTEGER NOT NULL,
            ord INTEGER NOT NULL DEFAULT 0,
            find_text TEXT NOT NULL,
            replace_text TEXT NOT NULL,
            reason TEXT,
            occurrences INTEGER,
            status VARCHAR(16) NOT NULL DEFAULT 'open',
            resolved_at VARCHAR(50),
            FOREIGN KEY(job_id) REFERENCES polish_jobs(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """],
}


def _m012_polish_jobs(conn, cursor, backend, logger):
    """Persisted LLM-polish jobs + per-suggestion resolution state for the
    write editor (results survive navigation and restarts)."""
    for ddl in _POLISH_JOBS_DDL[backend.name]:
        cursor.execute(ddl)
    for index_ddl in (
        "CREATE INDEX idx_polish_jobs_chapter ON polish_jobs(book_id, chapter_number)",
        "CREATE INDEX idx_polish_suggestions_job ON polish_suggestions(job_id)",
    ):
        try:
            cursor.execute(index_ddl)
        except Exception:
            # Index already exists (fresh installs create it via baseline DDL)
            pass


_RECOMMENDATION_REPLIES_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS recommendation_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recommendation_id INTEGER,
            from_email TEXT,
            from_name TEXT,
            subject TEXT,
            body TEXT NOT NULL,
            message_id TEXT,
            in_reply_to TEXT,
            correlation TEXT NOT NULL DEFAULT 'unmatched',
            received_at TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(recommendation_id) REFERENCES recommendations(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS recommendation_replies (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            recommendation_id INTEGER,
            from_email VARCHAR(255),
            from_name VARCHAR(255),
            subject TEXT,
            body LONGTEXT NOT NULL,
            message_id VARCHAR(255),
            in_reply_to VARCHAR(255),
            correlation VARCHAR(20) NOT NULL DEFAULT 'unmatched',
            received_at VARCHAR(50) NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            UNIQUE KEY uq_rec_replies_msgid (message_id),
            KEY idx_rec_replies_rec (recommendation_id),
            FOREIGN KEY(recommendation_id) REFERENCES recommendations(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m013_recommendation_replies(conn, cursor, backend, logger):
    """Ingested email replies from translation-request requesters (surfaced in
    the Recommendations admin page by the mail-monitor daemon)."""
    cursor.execute(_RECOMMENDATION_REPLIES_DDL[backend.name])
    # SQLite needs its indexes created separately; MySQL declares them inline.
    if backend.name == "sqlite":
        for index_ddl in (
            "CREATE INDEX IF NOT EXISTS idx_rec_replies_rec ON recommendation_replies(recommendation_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_rec_replies_msgid ON recommendation_replies(message_id)",
        ):
            cursor.execute(index_ddl)


def _m014_chapters_translation_date_index(conn, cursor, backend, logger):
    """Index for the RSS/recent-chapters query, which orders by
    translation_date and previously full-scanned the chapters table."""
    if backend.name == "mysql":
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chapters' "
            "AND INDEX_NAME = 'idx_chapters_translation_date'")
        if cursor.fetchone()[0] == 0:
            cursor.execute(
                "CREATE INDEX idx_chapters_translation_date "
                "ON chapters(translation_date)")
    else:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_chapters_translation_date "
            "ON chapters(translation_date)")


def _m015_queue_claim_status(conn, cursor, backend, logger):
    """Claim/lease columns so concurrent workers can't process the same row.

    status: 'queued' (available) | 'processing' (claimed). claimed_at /
    claimed_by identify the worker; stale processing rows are re-queued on
    app start via release_stale_queue_claims.
    """
    if backend.name == "mysql":
        add_column_if_missing(
            conn, cursor, backend, "queue", "status",
            "ALTER TABLE queue ADD COLUMN status TEXT NOT NULL DEFAULT 'queued'",
            "ALTER TABLE queue ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'queued'")
        add_column_if_missing(
            conn, cursor, backend, "queue", "claimed_at",
            "ALTER TABLE queue ADD COLUMN claimed_at TEXT",
            "ALTER TABLE queue ADD COLUMN claimed_at VARCHAR(50)")
        add_column_if_missing(
            conn, cursor, backend, "queue", "claimed_by",
            "ALTER TABLE queue ADD COLUMN claimed_by TEXT",
            "ALTER TABLE queue ADD COLUMN claimed_by VARCHAR(64)")
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'queue' "
            "AND INDEX_NAME = 'idx_queue_status'")
        if cursor.fetchone()[0] == 0:
            cursor.execute("CREATE INDEX idx_queue_status ON queue(status)")
    else:
        add_column_if_missing(
            conn, cursor, backend, "queue", "status",
            "ALTER TABLE queue ADD COLUMN status TEXT NOT NULL DEFAULT 'queued'")
        add_column_if_missing(
            conn, cursor, backend, "queue", "claimed_at",
            "ALTER TABLE queue ADD COLUMN claimed_at TEXT")
        add_column_if_missing(
            conn, cursor, backend, "queue", "claimed_by",
            "ALTER TABLE queue ADD COLUMN claimed_by TEXT")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_queue_status ON queue(status)")
    # Normalize any NULL status from partial upgrades.
    cursor.execute("UPDATE queue SET status = 'queued' WHERE status IS NULL OR status = ''")


_FOOTNOTE_CANDIDATES_DDL = {
    "sqlite": ["""
        CREATE TABLE IF NOT EXISTS footnote_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            chapter_title TEXT,
            term_zh TEXT,
            term_en TEXT,
            body TEXT NOT NULL,
            sentence TEXT,
            model TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            created_date TEXT NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """, """
        CREATE TABLE IF NOT EXISTS footnote_scans (
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            model TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            n_found INTEGER NOT NULL,
            scanned_at TEXT NOT NULL,
            PRIMARY KEY (book_id, chapter_number),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """],
    "mysql": ["""
        CREATE TABLE IF NOT EXISTS footnote_candidates (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            chapter_title TEXT,
            term_zh VARCHAR(255),
            term_en VARCHAR(500),
            body TEXT NOT NULL,
            sentence TEXT,
            model VARCHAR(100) NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'pending',
            created_date VARCHAR(50) NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """, """
        CREATE TABLE IF NOT EXISTS footnote_scans (
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            model VARCHAR(100) NOT NULL,
            content_hash VARCHAR(64) NOT NULL,
            n_found INTEGER NOT NULL,
            scanned_at VARCHAR(50) NOT NULL,
            PRIMARY KEY (book_id, chapter_number),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """],
}


def _m016_footnote_candidates(conn, cursor, backend, logger):
    """LLM-collected footnote suggestions awaiting review (footnote_scan
    module + CLI) and the per-chapter scan guard that prevents re-scanning
    unchanged source. Promoted from the standalone footnote_candidates.db."""
    for ddl in _FOOTNOTE_CANDIDATES_DDL[backend.name]:
        cursor.execute(ddl)
    for index_ddl in (
        "CREATE INDEX idx_footnote_candidates_book_ch ON footnote_candidates(book_id, chapter_number)",
        "CREATE INDEX idx_footnote_candidates_book_status ON footnote_candidates(book_id, status)",
    ):
        try:
            cursor.execute(index_ddl)
        except Exception:
            # Index already exists (fresh installs create it via baseline DDL)
            pass


def _m017_chapters_book_rollup_indexes(conn, cursor, backend, logger):
    """Covering indexes for the per-book rollups in list_books().

    list_books runs four correlated subqueries per book (chapter count, latest
    translation_date, and the published-only variants of both). idx_chapters_
    book_id covers the plain COUNT(*) index-only (~16ms for 57 books), but the
    MAX(translation_date) and published_at ones had to fall back to row lookups
    across every chapter of every book — ~2.4s each, which is the whole of the
    ~3s /api/books and /api/public/books latency.

    (book_id, translation_date) turns the MAX into a backward index seek;
    (book_id, published_at, translation_date) makes both published-only
    rollups index-only.
    """
    INDEXES = (
        ("idx_chapters_book_td", "chapters(book_id, translation_date)"),
        ("idx_chapters_book_pub_td", "chapters(book_id, published_at, translation_date)"),
    )
    for name, target in INDEXES:
        if backend.name == "mysql":
            cursor.execute(
                "SELECT COUNT(*) FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chapters' "
                "AND INDEX_NAME = ?", (name,))
            if cursor.fetchone()[0] == 0:
                cursor.execute(f"CREATE INDEX {name} ON {target}")
        else:
            cursor.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")


_ENTITY_NOTE_REVISIONS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS entity_note_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            book_id INTEGER,
            previous_note TEXT,
            new_note TEXT,
            author TEXT NOT NULL DEFAULT 'model',
            chapter_number INTEGER,
            reason TEXT,
            shrink INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS entity_note_revisions (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            entity_id INTEGER NOT NULL,
            book_id INTEGER,
            previous_note TEXT,
            new_note TEXT,
            author VARCHAR(16) NOT NULL DEFAULT 'model',
            chapter_number INTEGER,
            reason TEXT,
            shrink TINYINT NOT NULL DEFAULT 0,
            created_at VARCHAR(50) NOT NULL,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m018_entity_note_revisions(conn, cursor, backend, logger):
    """History of every change to an entity's note, whoever made it.

    The translation model may now revise notes on existing entities
    (note_updates channel); nothing is locked, so the safety net is that each
    write snapshots the prior note here and can be reverted one click. Human
    and script note edits are recorded on the same timeline."""
    cursor.execute(_ENTITY_NOTE_REVISIONS_DDL[backend.name])
    for name, target in (
        ("idx_entity_note_revisions_book", "entity_note_revisions(book_id, id)"),
        ("idx_entity_note_revisions_entity", "entity_note_revisions(entity_id, id)"),
    ):
        try:
            cursor.execute(f"CREATE INDEX {name} ON {target}")
        except Exception:
            # Index already exists (fresh installs create it via baseline DDL)
            pass


_CHAPTER_ENTITIES_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS chapter_entities (
            chapter_id  INTEGER NOT NULL,
            entity_id   INTEGER NOT NULL,
            occurrences INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (chapter_id, entity_id),
            FOREIGN KEY(chapter_id) REFERENCES chapters(id) ON DELETE CASCADE,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS chapter_entities (
            chapter_id  INTEGER NOT NULL,
            entity_id   INTEGER NOT NULL,
            occurrences INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (chapter_id, entity_id),
            FOREIGN KEY(chapter_id) REFERENCES chapters(id) ON DELETE CASCADE,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m019_chapter_entities(conn, cursor, backend, logger):
    """Per-chapter index of the entities that actually occur in the chapter.

    Powers the reader's "Terms this chapter" panel. Rows are written by
    save_chapter; existing chapters are filled in by
    backfill_chapter_entities.py (the migration deliberately does not scan
    38k chapters inline — a deploy must not block on it, and an unindexed
    chapter degrades to an empty panel, not an error)."""
    cursor.execute(_CHAPTER_ENTITIES_DDL[backend.name])
    try:
        cursor.execute("CREATE INDEX idx_chapter_entities_entity "
                       "ON chapter_entities(entity_id)")
    except Exception:
        # Already exists (fresh installs create it via baseline DDL)
        pass

_ENTITY_GENDER_REVISIONS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS entity_gender_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entity_id INTEGER NOT NULL,
            book_id INTEGER,
            previous_gender TEXT,
            new_gender TEXT,
            author TEXT NOT NULL DEFAULT 'model',
            chapter_number INTEGER,
            reason TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS entity_gender_revisions (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            entity_id INTEGER NOT NULL,
            book_id INTEGER,
            previous_gender VARCHAR(16),
            new_gender VARCHAR(16),
            author VARCHAR(16) NOT NULL DEFAULT 'model',
            chapter_number INTEGER,
            reason TEXT,
            created_at VARCHAR(50) NOT NULL,
            FOREIGN KEY(entity_id) REFERENCES entities(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m020_entity_gender_revisions(conn, cursor, backend, logger):
    """History of every change to an entity's gender, whoever made it.

    The translation model may now correct gender on entities it already knows
    (the same note_updates channel), and a wrong flip is otherwise invisible
    until pronouns go wrong chapters later. Unlike notes this is NOT a
    point-in-time record — the current gender is the only truth, and a genuine
    in-story transformation is recorded by correcting the gender and saying so
    in the entity's note. These rows exist so a change can be seen and undone.

    Only *changes* are recorded: an entity born with a gender writes no row,
    which keeps the feed to what somebody might want to disagree with."""
    cursor.execute(_ENTITY_GENDER_REVISIONS_DDL[backend.name])
    for name, target in (
        ("idx_entity_gender_revisions_book", "entity_gender_revisions(book_id, id)"),
        ("idx_entity_gender_revisions_entity", "entity_gender_revisions(entity_id, id)"),
    ):
        try:
            cursor.execute(f"CREATE INDEX {name} ON {target}")
        except Exception:
            # Index already exists (fresh installs create it via baseline DDL)
            pass


_ERROR_REPORTS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS error_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER,
            report_type TEXT NOT NULL,
            quote TEXT,
            problem TEXT NOT NULL,
            suggested_fix TEXT,
            reporter_email TEXT,
            status TEXT DEFAULT 'new',
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            admin_notes TEXT,
            ip TEXT,
            user_agent TEXT,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS error_reports (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER,
            report_type VARCHAR(32) NOT NULL,
            quote TEXT,
            problem TEXT NOT NULL,
            suggested_fix TEXT,
            reporter_email VARCHAR(254),
            status VARCHAR(20) DEFAULT 'new',
            created_at VARCHAR(50) NOT NULL,
            reviewed_at VARCHAR(50),
            admin_notes TEXT,
            ip VARCHAR(45),
            user_agent VARCHAR(256),
            KEY idx_error_reports_status (status, id),
            KEY idx_error_reports_book (book_id, chapter_number),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m021_error_reports(conn, cursor, backend, logger):
    """Reader-submitted translation error reports, triaged in the admin
    Error Reports queue. chapter_number NULL means a book-wide report; `quote`
    is the highlighted passage and is what makes a report actionable without
    re-reading the chapter."""
    cursor.execute(_ERROR_REPORTS_DDL[backend.name])
    # SQLite needs its indexes created separately; MySQL declares them inline.
    if backend.name == "sqlite":
        for index_ddl in (
            "CREATE INDEX IF NOT EXISTS idx_error_reports_status ON error_reports(status, id)",
            "CREATE INDEX IF NOT EXISTS idx_error_reports_book ON error_reports(book_id, chapter_number)",
        ):
            cursor.execute(index_ddl)


def _m022_books_ebook_invalidated_at(conn, cursor, backend, logger):
    """Soft ebook invalidation: a content change stamps this instead of deleting
    the cached EPUB/AZW3. It is folded into the artifact version basis, so the
    old files keep being served (stale) until prewarm rebuilds them. NULL on
    every existing book, so deploying it moves no version token."""
    if add_column_if_missing(
            conn, cursor, backend, "books", "ebook_invalidated_at",
            "ALTER TABLE books ADD COLUMN ebook_invalidated_at TEXT",
            "ALTER TABLE books ADD COLUMN ebook_invalidated_at VARCHAR(50)"):
        logger.info("Added ebook_invalidated_at column to books table")


def _m023_reader_log_viewed_book_index(conn, cursor, backend, logger):
    """Covering index for the Library's "Trending" count.

    recent_book_views is `WHERE viewed_at >= ? GROUP BY book_id`. With only
    single-column indexes MySQL walked idx_reader_log_book in full and looked
    up every row to test viewed_at — 0.8-1.3s on 284k rows, paid by one
    Library visitor per memo expiry. (viewed_at, book_id) makes it an
    index-only range scan over the window.
    """
    name, target = "idx_reader_log_viewed_book", "reader_log(viewed_at, book_id)"
    if backend.name == "mysql":
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'reader_log' "
            "AND INDEX_NAME = ?", (name,))
        if cursor.fetchone()[0] == 0:
            cursor.execute(f"CREATE INDEX {name} ON {target}")
    else:
        cursor.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")


def _m024_footnote_candidates_footnote_id(conn, cursor, backend, logger):
    """Link a footnote candidate to the real footnote it was placed as.

    The inline scan (scan_mode "translation") now places its candidates
    straight into the chapter; the review then curates them, and rejecting one
    has to know which footnote row to take back out. No FK: a footnote deleted
    by hand (delete_footnote.py) leaves the link dangling, and the review shows
    that as "missing" rather than cascading anything. NULL on every existing
    row — nothing was ever auto-placed before this."""
    if add_column_if_missing(
            conn, cursor, backend, "footnote_candidates", "footnote_id",
            "ALTER TABLE footnote_candidates ADD COLUMN footnote_id INTEGER",
            "ALTER TABLE footnote_candidates ADD COLUMN footnote_id INT NULL"):
        logger.info("Added footnote_id column to footnote_candidates table")



_EMAIL_LOG_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS email_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sent_at TEXT NOT NULL,
            recipient TEXT NOT NULL,
            kind TEXT NOT NULL,
            subject TEXT,
            message_id TEXT,
            recommendation_id INTEGER,
            comment_id INTEGER,
            status TEXT NOT NULL,
            detail TEXT,
            bounced_at TEXT,
            bounce_status TEXT,
            bounce_diagnostic TEXT
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS email_log (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            sent_at VARCHAR(50) NOT NULL,
            recipient VARCHAR(255) NOT NULL,
            kind VARCHAR(32) NOT NULL,
            subject TEXT,
            message_id VARCHAR(255),
            recommendation_id INTEGER,
            comment_id INTEGER,
            status VARCHAR(20) NOT NULL,
            detail TEXT,
            bounced_at VARCHAR(50),
            bounce_status VARCHAR(20),
            bounce_diagnostic TEXT,
            KEY idx_email_log_recipient (recipient),
            KEY idx_email_log_message_id (message_id),
            KEY idx_email_log_rec (recommendation_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m025_email_log(conn, cursor, backend, logger):
    """Outbound email log. Unsubscribe tokens are stateless, so until now the
    only record of a send was Postfix's rotating mail.log — and a bounce never
    reached the admin. Every send now writes a row keyed by its Message-ID,
    which the mail monitor matches against incoming bounce notices. No FK to
    recommendations: the log should outlive a deleted request."""
    cursor.execute(_EMAIL_LOG_DDL[backend.name])
    # SQLite needs its indexes created separately; MySQL declares them inline.
    if backend.name == "sqlite":
        for index_ddl in (
            "CREATE INDEX IF NOT EXISTS idx_email_log_recipient ON email_log(recipient)",
            "CREATE INDEX IF NOT EXISTS idx_email_log_message_id ON email_log(message_id)",
            "CREATE INDEX IF NOT EXISTS idx_email_log_rec ON email_log(recommendation_id)",
        ):
            cursor.execute(index_ddl)


_SCRAPE_DDL = {
    "sqlite": [
        """
        CREATE TABLE IF NOT EXISTS book_scrape (
            book_id INTEGER PRIMARY KEY,
            mode TEXT NOT NULL DEFAULT 'off',
            auto_gap INTEGER,
            number_offset INTEGER NOT NULL DEFAULT 0,
            linked INTEGER NOT NULL DEFAULT 0,
            cursor_url TEXT,
            cursor_number INTEGER,
            run_options TEXT,
            last_toc TEXT,
            toc_count INTEGER,
            toc_latest_title TEXT,
            pending_count INTEGER,
            last_checked_at TEXT,
            last_sweep_at TEXT,
            last_new_at TEXT,
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            hold_reason TEXT,
            updated_at TEXT,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scrape_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            reason TEXT,
            priority INTEGER NOT NULL DEFAULT 50,
            status TEXT NOT NULL DEFAULT 'queued',
            from_url TEXT,
            to_url TEXT,
            max_chapters INTEGER,
            options TEXT,
            scraper_job_id TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            not_before TEXT,
            last_error TEXT,
            vnc_url TEXT,
            progress TEXT,
            result_summary TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_scrape_tasks_status ON scrape_tasks(status, priority, id)",
        "CREATE INDEX IF NOT EXISTS idx_scrape_tasks_book ON scrape_tasks(book_id, status)",
    ],
    "mysql": [
        """
        CREATE TABLE IF NOT EXISTS book_scrape (
            book_id INTEGER PRIMARY KEY,
            mode VARCHAR(10) NOT NULL DEFAULT 'off',
            auto_gap INTEGER,
            number_offset INTEGER NOT NULL DEFAULT 0,
            linked INTEGER NOT NULL DEFAULT 0,
            cursor_url TEXT,
            cursor_number INTEGER,
            run_options TEXT,
            last_toc LONGTEXT,
            toc_count INTEGER,
            toc_latest_title TEXT,
            pending_count INTEGER,
            last_checked_at VARCHAR(50),
            last_sweep_at VARCHAR(50),
            last_new_at VARCHAR(50),
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            hold_reason TEXT,
            updated_at VARCHAR(50),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS scrape_tasks (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            kind VARCHAR(16) NOT NULL,
            reason VARCHAR(16),
            priority INTEGER NOT NULL DEFAULT 50,
            status VARCHAR(16) NOT NULL DEFAULT 'queued',
            from_url TEXT,
            to_url TEXT,
            max_chapters INTEGER,
            options TEXT,
            scraper_job_id VARCHAR(64),
            attempts INTEGER NOT NULL DEFAULT 0,
            not_before VARCHAR(50),
            last_error TEXT,
            vnc_url TEXT,
            progress TEXT,
            result_summary MEDIUMTEXT,
            created_at VARCHAR(50) NOT NULL,
            started_at VARCHAR(50),
            finished_at VARCHAR(50),
            KEY idx_scrape_tasks_status (status, priority, id),
            KEY idx_scrape_tasks_book (book_id, status),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ],
}


def _m026_scraping(conn, cursor, backend, logger):
    """Automated source scraping (scrape_worker.py). book_scrape holds each
    book's mode (off|queue|auto), its cursor into the source TOC and the last
    TOC read; scrape_tasks is the single scraper lane t9 feeds one job at a
    time. Every book starts at mode 'off' — nothing is scraped until a book
    is linked and switched on."""
    for ddl in _SCRAPE_DDL[backend.name]:
        cursor.execute(ddl)


def _m027_book_scrape_unplaced(conn, cursor, backend, logger):
    """Unnumbered TOC entries the scraper fetched that couldn't be placed:
    `unplaced` holds them (JSON, text included) until the admin discards,
    appends or queues each one; `unplaced_pending` counts the undecided ones
    so the auto-translate gate and the nav badge needn't parse the JSON.
    Not in the baseline book_scrape DDL (migration 26 copies it verbatim), so
    fresh installs get the columns here too."""
    add_column_if_missing(conn, cursor, backend, "book_scrape", "unplaced",
                          "ALTER TABLE book_scrape ADD COLUMN unplaced TEXT",
                          "ALTER TABLE book_scrape ADD COLUMN unplaced LONGTEXT")
    add_column_if_missing(conn, cursor, backend, "book_scrape", "unplaced_pending",
                          "ALTER TABLE book_scrape ADD COLUMN unplaced_pending INTEGER NOT NULL DEFAULT 0")


def _m028_book_scrape_warnings(conn, cursor, backend, logger):
    """`warnings`: numbering notices from scraping (repeats, gaps, collisions)
    kept per book until the admin dismisses them. Unlike hold_reason they
    never block anything — the chapters were queued in source order anyway."""
    add_column_if_missing(conn, cursor, backend, "book_scrape", "warnings",
                          "ALTER TABLE book_scrape ADD COLUMN warnings TEXT")


def _m029_books_source_title(conn, cursor, backend, logger):
    """`source_title`: the book's title in its source language (原名), shown on
    the reader's book page and searchable in the Library. NULL until filled in."""
    if add_column_if_missing(
            conn, cursor, backend, "books", "source_title",
            "ALTER TABLE books ADD COLUMN source_title TEXT",
            "ALTER TABLE books ADD COLUMN source_title VARCHAR(500)"):
        logger.info("Added source_title column to books table")


_TRANSLATION_REQUESTS_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS translation_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER,
            kind TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            priority INTEGER NOT NULL DEFAULT 10,
            options TEXT,
            last_error TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS translation_requests (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NULL,
            kind VARCHAR(16) NOT NULL,
            source VARCHAR(16) NOT NULL DEFAULT 'manual',
            priority INTEGER NOT NULL DEFAULT 10,
            options LONGTEXT,
            last_error TEXT,
            created_at VARCHAR(50) NOT NULL,
            KEY idx_translation_requests_order (priority, id),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
}


def _m030_translation_requests(conn, cursor, backend, logger):
    """Translation starts waiting for a free job slot (web/services/start_queue.py).
    A row exists only while it waits: it is deleted the moment it starts or is
    dropped, and the activity log records which. `kind` 'queue' = a
    process-next run (options = the run options), 'text' = a Dashboard
    Translate (options carry the pasted text). Persisted so an admin restart
    doesn't lose them."""
    cursor.execute(_TRANSLATION_REQUESTS_DDL[backend.name])
    if backend.name == "sqlite":
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_translation_requests_order "
                       "ON translation_requests(priority, id)")


def _m031_books_nu_title(conn, cursor, backend, logger):
    """`nu_title`: the title NovelUpdates lists the novel under, which often
    differs from ours. Admin-only — it is the key a NovelUpdates module will
    match releases against. NULL until filled in."""
    if add_column_if_missing(
            conn, cursor, backend, "books", "nu_title",
            "ALTER TABLE books ADD COLUMN nu_title TEXT",
            "ALTER TABLE books ADD COLUMN nu_title VARCHAR(500)"):
        logger.info("Added nu_title column to books table")


def _m054_books_original_url(conn, cursor, backend, logger):
    """`original_url`: where the novel was first published (Qidian, Fanqie,
    Munpia, author.today…), shown to readers on the book page beside the
    mirrors we translate from. NULL until filled in."""
    if add_column_if_missing(
            conn, cursor, backend, "books", "original_url",
            "ALTER TABLE books ADD COLUMN original_url TEXT",
            "ALTER TABLE books ADD COLUMN original_url VARCHAR(1000)"):
        logger.info("Added original_url column to books table")


def _nu_ddl(dialect):
    """NovelUpdates posting (nu_sync.py). book_nu: per-book NU state (the series,
    the baseline chapter, holds); nu_releases: one row per chapter we posted or
    tried to; nu_tasks: the NU lane (one scraper job in flight), book_id NULL for
    group sync / vocabulary."""
    my = dialect == "mysql"
    text = "TEXT"
    ts = "VARCHAR(50)" if my else "TEXT"
    short = "VARCHAR(32)" if my else "TEXT"
    pk = "INTEGER PRIMARY KEY AUTO_INCREMENT" if my else "INTEGER PRIMARY KEY AUTOINCREMENT"
    big = "MEDIUMTEXT" if my else "TEXT"
    tail = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci" if my else ""
    stmts = [
        f"""
        CREATE TABLE IF NOT EXISTS book_nu (
            book_id INTEGER PRIMARY KEY,
            mode {short} NOT NULL DEFAULT 'off',
            state {short} NOT NULL DEFAULT 'untracked',
            nu_slug {"VARCHAR(255)" if my else "TEXT"},
            nu_url {text},
            nu_series_id {short},
            start_chapter INTEGER,
            candidates {big},
            search_names {text},
            series_draft {big},
            draft_dry_run_at {ts},
            draft_dry_run {big},
            first_release_label {short},
            first_release_at {ts},
            active_since {ts},
            last_release_label {short},
            last_release_at {ts},
            checked_at {ts},
            hold_reason {short},
            hold_detail {text},
            alerted_at {ts},
            consecutive_failures INTEGER NOT NULL DEFAULT 0,
            last_error {text},
            updated_at {ts},
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ){tail}
        """,
        f"""
        CREATE TABLE IF NOT EXISTS nu_releases (
            id {pk},
            book_id INTEGER NOT NULL,
            chapter_number INTEGER NOT NULL,
            label {short} NOT NULL,
            link {text},
            status {short} NOT NULL,
            nu_task_id INTEGER,
            submitted_at {ts},
            message {text},
            error {text},
            created_at {ts} NOT NULL,
            updated_at {ts},
            UNIQUE (book_id, chapter_number),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ){tail}
        """,
        f"""
        CREATE TABLE IF NOT EXISTS nu_tasks (
            id {pk},
            book_id INTEGER,
            kind {short} NOT NULL,
            priority INTEGER NOT NULL DEFAULT 50,
            status {short} NOT NULL DEFAULT 'queued',
            options {text},
            scraper_job_id {"VARCHAR(64)" if my else "TEXT"},
            attempts INTEGER NOT NULL DEFAULT 0,
            not_before {ts},
            last_error {text},
            vnc_url {text},
            progress {text},
            result {big},
            created_at {ts} NOT NULL,
            started_at {ts},
            finished_at {ts},
            {"KEY idx_nu_tasks_status (status, priority, id), KEY idx_nu_tasks_book (book_id, status)," if my else ""}
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ){tail}
        """,
    ]
    if not my:
        stmts += [
            "CREATE INDEX IF NOT EXISTS idx_nu_tasks_status ON nu_tasks(status, priority, id)",
            "CREATE INDEX IF NOT EXISTS idx_nu_tasks_book ON nu_tasks(book_id, status)",
        ]
    return stmts


def _m032_novelupdates(conn, cursor, backend, logger):
    for ddl in _nu_ddl(backend.name):
        cursor.execute(ddl)


def _m033_nu_backlog(conn, cursor, backend, logger):
    """NovelUpdates rate limit. nu_releases.backlog marks a release whose chapter
    wasn't in our RSS feeds when posted — NU auto-approves only what it finds
    there, so these land in its manual queue and are the ones rate-limited.
    book_nu.rate_limited_until: when the book's next backlog release may go."""
    add_column_if_missing(conn, cursor, backend, "nu_releases", "backlog",
                          "ALTER TABLE nu_releases ADD COLUMN backlog INTEGER NOT NULL DEFAULT 0")
    add_column_if_missing(conn, cursor, backend, "book_nu", "rate_limited_until",
                          "ALTER TABLE book_nu ADD COLUMN rate_limited_until TEXT",
                          "ALTER TABLE book_nu ADD COLUMN rate_limited_until VARCHAR(50)")


def _m034_recommendations_book_id(conn, cursor, backend, logger):
    """`book_id`: the book an accepted request became. Our title is often not
    the one the reader asked for, so the acceptance email names and links the
    book we actually created. No FK: the request outlives a deleted book, and
    the admin list LEFT JOINs (a dangling id just reads as unlinked)."""
    add_column_if_missing(conn, cursor, backend, "recommendations", "book_id",
                          "ALTER TABLE recommendations ADD COLUMN book_id INTEGER")


def _m035_book_scrape_cursor_unverified(conn, cursor, backend, logger):
    """`cursor_unverified`: set by a link (manual or auto). The next catch-up
    re-reads the cursor's own entry and checks we hold that chapter's text, so
    a link placed by our chapter *number* can't silently skip a chapter when
    the source repeated or skipped a 第N章 (book 166, 2026-11-16)."""
    add_column_if_missing(conn, cursor, backend, "book_scrape", "cursor_unverified",
                          "ALTER TABLE book_scrape ADD COLUMN cursor_unverified INTEGER NOT NULL DEFAULT 0")


def _m036_error_reports_autofix(conn, cursor, backend, logger):
    """Auto-fix proposals for reader error reports: the LLM's validated edit /
    footnote proposal lives on the report row so it survives a reload or a
    restart. `autofix_status` NULL = never run, else running|done|failed."""
    big_text = "MEDIUMTEXT" if backend.name == "mysql" else "TEXT"
    status_type = "VARCHAR(20)" if backend.name == "mysql" else "TEXT"
    add_column_if_missing(conn, cursor, backend, "error_reports", "autofix_status",
                          f"ALTER TABLE error_reports ADD COLUMN autofix_status {status_type}")
    add_column_if_missing(conn, cursor, backend, "error_reports", "autofix_result",
                          f"ALTER TABLE error_reports ADD COLUMN autofix_result {big_text}")


def _m037_queue_chapter_instructions(conn, cursor, backend, logger):
    """Free-text instructions a human attaches to one queued chapter (Queue
    page), appended to that chapter's translation prompt — e.g. how to handle
    a passage most models refuse. Separate from `retranslation_reason`, whose
    presence marks a row as a retranslation and changes how it is numbered."""
    add_column_if_missing(conn, cursor, backend, "queue", "chapter_instructions",
                          "ALTER TABLE queue ADD COLUMN chapter_instructions TEXT")


def _m038_hot_path_indexes(conn, cursor, backend, logger):
    """Add missing indexes on polled/admin hot paths."""
    indexes = [
        ("idx_scrape_tasks_scraper_job",
         "CREATE INDEX idx_scrape_tasks_scraper_job ON scrape_tasks(scraper_job_id)",
         "CREATE INDEX idx_scrape_tasks_scraper_job ON scrape_tasks(scraper_job_id)"),
        ("idx_comments_status_created",
         "CREATE INDEX idx_comments_status_created ON comments(status, created_at)",
         "CREATE INDEX idx_comments_status_created ON comments(status, created_at)"),
        ("idx_comments_created",
         "CREATE INDEX idx_comments_created ON comments(created_at)",
         "CREATE INDEX idx_comments_created ON comments(created_at)"),
        ("idx_comments_parent_id",
         "CREATE INDEX idx_comments_parent_id ON comments(parent_id)",
         "CREATE INDEX idx_comments_parent_id ON comments(parent_id)"),
        ("idx_nu_releases_backlog_status",
         "CREATE INDEX idx_nu_releases_backlog_status ON nu_releases(backlog, status, submitted_at)",
         "CREATE INDEX idx_nu_releases_backlog_status ON nu_releases(backlog, status, submitted_at)"),
        ("idx_entities_book_translation",
         "CREATE INDEX idx_entities_book_translation ON entities(book_id, translation)",
         "CREATE INDEX idx_entities_book_translation ON entities(book_id, translation(191))"),
    ]
    for name, ddl_sqlite, ddl_mysql in indexes:
        sql = ddl_mysql if backend.name == "mysql" else ddl_sqlite
        try:
            cursor.execute(sql)
        except Exception as e:
            msg = str(e).lower()
            if "already exists" in msg or "duplicate key name" in msg:
                continue
            raise


def _m039_chapters_source_heading(conn, cursor, backend, logger):
    """`source_heading`: the chapter heading taken off the top of the stored
    source (`# 第12章 …`) when the translation has no heading of its own, so
    the two line up by index. Kept for the scraper's backfill dedup
    (`source_titles_at`) and re-attached when the source is queued again.
    NULL = nothing was taken off. See source_heading.py."""
    if add_column_if_missing(conn, cursor, backend, "chapters", "source_heading",
                             "ALTER TABLE chapters ADD COLUMN source_heading TEXT"):
        logger.info("Added source_heading column to chapters table")



def _m040_sqlite_covering_indexes(conn, cursor, backend, logger):
    """SQLite only: covering indexes for the two Library queries.

    SQLite stores a row's columns in order, and `chapters` / `reader_log` put
    small columns after big TEXT ones, so reading published_at or viewed_at
    means walking each row's overflow pages. MySQL's (InnoDB) secondary-index
    plans don't hit that. Measured 2026-12-06 on a full copy:
    latest_published_chapters 231 → 5 ms, recent_book_views 414 → 24 ms.
    A no-op on MySQL."""
    if backend.name == "mysql":
        return
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chapters_book_num_pub "
                   "ON chapters(book_id, chapter_number, published_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_reader_log_book_viewed "
                   "ON reader_log(book_id, viewed_at)")


_CDN_PURGE_QUEUE_DDL = {
    "sqlite": """
        CREATE TABLE IF NOT EXISTS cdn_purge_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tag TEXT NOT NULL,
            enqueued_at TEXT NOT NULL
        )
    """,
    "mysql": """
        CREATE TABLE IF NOT EXISTS cdn_purge_queue (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            tag VARCHAR(255) NOT NULL,
            enqueued_at VARCHAR(50) NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
}


def _m041_cdn_purge_queue(conn, cursor, backend, logger):
    """Cloudflare Cache-Tag purges waiting to be sent (db/cdn_repo.py).
    Any process that changes public content enqueues tags; the admin process
    drains them in batches (Free plan: 5 tag-purge requests a minute)."""
    cursor.execute(_CDN_PURGE_QUEUE_DDL[backend.name])


def _m042_chapters_title_covering_index(conn, cursor, backend, logger):
    """Covering index for public chapter lists and adjacent-chapter lookups on
    SQLite. Including `title` lets both queries resolve purely from the index
    without reading multi-KB prose rows from the table B-tree (~117ms -> ~2ms
    on a 2,800-chapter book)."""
    if backend.name != "sqlite":
        return
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_chapters_book_num_pub_title "
        "ON chapters(book_id, chapter_number, published_at, title)"
    )


def _m043_api_calls_cache_and_thinking_tokens(conn, cursor, backend, logger):
    """What a call's prompt actually cost: tokens read from the provider's
    prompt cache, tokens written to it, and thinking tokens (already counted
    inside completion_tokens). NULL = the provider did not report it, which is
    not the same as zero; rows from before this migration are all NULL."""
    for col in ("cached_tokens", "cache_creation_tokens", "thinking_tokens"):
        add_column_if_missing(conn, cursor, backend, "api_calls", col,
                              f"ALTER TABLE api_calls ADD COLUMN {col} INTEGER")


def _m044_revision_identity(conn, cursor, backend, logger):
    add_column_if_missing(conn, cursor, backend, "chapter_revisions", "chapter_id",
                          "ALTER TABLE chapter_revisions ADD COLUMN chapter_id INTEGER")
    # Keep unlinked history archived. Never attach it to a future occupant.
    cursor.execute("""
        UPDATE chapter_revisions SET chapter_id = COALESCE((
            SELECT c.id FROM chapters c
            WHERE c.book_id = chapter_revisions.book_id
              AND c.chapter_number = chapter_revisions.chapter_number
        ), 0) WHERE chapter_id IS NULL
    """)


_BOOK_SOURCES_DDL = {
    "sqlite": [
        """
        CREATE TABLE IF NOT EXISTS book_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            position INTEGER,
            url TEXT NOT NULL,
            url_key TEXT NOT NULL,
            site TEXT,
            status TEXT NOT NULL DEFAULT 'confirmed',
            found_via TEXT NOT NULL DEFAULT 'manual',
            match_score REAL,
            last_toc TEXT,
            toc_count INTEGER,
            detail TEXT,
            checked_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_book_sources_key ON book_sources(book_id, url_key)",
        """
        CREATE TABLE IF NOT EXISTS gap_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER,
            kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            detail TEXT,
            source_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
        """,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_gap_findings_key ON gap_findings(book_id, chapter_number, kind)",
        "CREATE INDEX IF NOT EXISTS idx_gap_findings_status ON gap_findings(status, book_id)",
    ],
    "mysql": [
        """
        CREATE TABLE IF NOT EXISTS book_sources (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            position INTEGER,
            url TEXT NOT NULL,
            url_key VARCHAR(500) NOT NULL,
            site VARCHAR(255),
            status VARCHAR(16) NOT NULL DEFAULT 'confirmed',
            found_via VARCHAR(16) NOT NULL DEFAULT 'manual',
            match_score DOUBLE,
            last_toc LONGTEXT,
            toc_count INTEGER,
            detail MEDIUMTEXT,
            checked_at VARCHAR(50),
            created_at VARCHAR(50) NOT NULL,
            UNIQUE KEY idx_book_sources_key (book_id, url_key(255)),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS gap_findings (
            id INTEGER PRIMARY KEY AUTO_INCREMENT,
            book_id INTEGER NOT NULL,
            chapter_number INTEGER,
            kind VARCHAR(32) NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'open',
            detail MEDIUMTEXT,
            source_id INTEGER,
            created_at VARCHAR(50) NOT NULL,
            updated_at VARCHAR(50) NOT NULL,
            UNIQUE KEY idx_gap_findings_key (book_id, chapter_number, kind),
            KEY idx_gap_findings_status (status, book_id),
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ],
}


def _m047_book_sources(conn, cursor, backend, logger):
    """A book's source URLs as an ordered list (db/sources_repo.py).
    `book_sources`: position 0 = the primary, which `books.source_url` mirrors
    (its 23 readers stay as they are); confirmed alternates follow; candidates
    found by the scraper's title search and rejected ones carry no position.
    `gap_findings`: what gap_check.py found per chapter, so a dismissal
    survives the next audit. Seeds one primary row per book with a source URL."""
    import datetime
    from scrape_sync import site_of, url_key
    for ddl in _BOOK_SOURCES_DDL[backend.name]:
        cursor.execute(ddl)
    _m048_gap_audited_at(conn, cursor, backend, logger)
    now = datetime.datetime.now().isoformat(timespec="seconds")
    cursor.execute("SELECT id, source_url FROM books WHERE source_url IS NOT NULL AND source_url <> ''")
    rows = cursor.fetchall()
    cursor.execute("SELECT book_id FROM book_sources")
    seeded = {r[0] for r in cursor.fetchall()}
    added = 0
    for book_id, url in rows:
        url = (url or "").strip()
        if book_id in seeded or not url_key(url):
            continue
        cursor.execute(
            "INSERT INTO book_sources (book_id, position, url, url_key, site, status, found_via, created_at) "
            "VALUES (?, 0, ?, ?, ?, 'confirmed', 'migrated', ?)",
            (book_id, url, url_key(url), site_of(url), now))
        added += 1
    logger.info(f"book_sources: seeded {added} primary source(s) from books.source_url")


def _m048_gap_audited_at(conn, cursor, backend, logger):
    """When gap_check last audited the book (the worker's weekly audit). Its
    own migration because production applied 47 before 47 added the column."""
    add_column_if_missing(conn, cursor, backend, "book_scrape", "gap_audited_at",
                          "ALTER TABLE book_scrape ADD COLUMN gap_audited_at TEXT",
                          "ALTER TABLE book_scrape ADD COLUMN gap_audited_at VARCHAR(50)")


def _m051_discussion_category(conn, cursor, backend, logger):
    """Early deployments ran migration 49 before categories were added."""
    add_column_if_missing(
        conn, cursor, backend, "discussion_topics", "category",
        "ALTER TABLE discussion_topics ADD COLUMN category VARCHAR(24) NOT NULL DEFAULT 'general'",
    )


from db.editorial import install as _m045_editorial, install_chapter_comparisons
from db.discussions import install_book_forums, install_discussions, migrate_book_comments
from db.community import install_community

MIGRATIONS = [
    Migration(1, "baseline_schema", _m001_baseline),
    Migration(2, "entities_origin_chapter", _m002_entities_origin_chapter),
    Migration(3, "entities_note", _m003_entities_note),
    Migration(4, "chapters_is_proofread_timestamp", _m004_chapters_is_proofread),
    Migration(5, "books_columns", _m005_books_columns),
    Migration(6, "books_view_count_backfill", _m006_books_view_count),
    Migration(7, "comments_notify_replies", _m007_comments_notify_replies),
    Migration(8, "queue_retranslation_reason", _m008_queue_retranslation_reason),
    Migration(9, "wp_state_link_slug", _m009_wp_state_link_slug),
    Migration(10, "original_works", _m010_original_works),
    Migration(11, "chapter_publishing", _m011_chapter_publishing),
    Migration(12, "polish_jobs", _m012_polish_jobs),
    Migration(13, "recommendation_replies", _m013_recommendation_replies),
    Migration(14, "chapters_translation_date_index", _m014_chapters_translation_date_index),
    Migration(15, "queue_claim_status", _m015_queue_claim_status),
    Migration(16, "footnote_candidates", _m016_footnote_candidates),
    Migration(17, "chapters_book_rollup_indexes", _m017_chapters_book_rollup_indexes),
    Migration(18, "entity_note_revisions", _m018_entity_note_revisions),
    Migration(19, "chapter_entities", _m019_chapter_entities),
    Migration(20, "entity_gender_revisions", _m020_entity_gender_revisions),
    Migration(21, "error_reports", _m021_error_reports),
    Migration(22, "books_ebook_invalidated_at", _m022_books_ebook_invalidated_at),
    Migration(23, "reader_log_viewed_book_index", _m023_reader_log_viewed_book_index),
    Migration(24, "footnote_candidates_footnote_id", _m024_footnote_candidates_footnote_id),
    Migration(25, "email_log", _m025_email_log),
    Migration(26, "scraping", _m026_scraping),
    Migration(27, "book_scrape_unplaced", _m027_book_scrape_unplaced),
    Migration(28, "book_scrape_warnings", _m028_book_scrape_warnings),
    Migration(29, "books_source_title", _m029_books_source_title),
    Migration(30, "translation_requests", _m030_translation_requests),
    Migration(31, "books_nu_title", _m031_books_nu_title),
    Migration(32, "novelupdates", _m032_novelupdates),
    Migration(33, "nu_backlog", _m033_nu_backlog),
    Migration(34, "recommendations_book_id", _m034_recommendations_book_id),
    Migration(35, "book_scrape_cursor_unverified", _m035_book_scrape_cursor_unverified),
    Migration(36, "error_reports_autofix", _m036_error_reports_autofix),
    Migration(37, "queue_chapter_instructions", _m037_queue_chapter_instructions),
    Migration(38, "hot_path_indexes", _m038_hot_path_indexes),
    Migration(39, "chapters_source_heading", _m039_chapters_source_heading),
    Migration(40, "sqlite_covering_indexes", _m040_sqlite_covering_indexes),
    Migration(41, "cdn_purge_queue", _m041_cdn_purge_queue),
    Migration(42, "chapters_title_covering_index", _m042_chapters_title_covering_index),
    Migration(43, "api_calls_cache_and_thinking_tokens", _m043_api_calls_cache_and_thinking_tokens),
    Migration(44, "chapter_revision_identity", _m044_revision_identity),
    Migration(45, "editorial", _m045_editorial),
    Migration(46, "chapter_comparisons", install_chapter_comparisons),
    Migration(47, "book_sources", _m047_book_sources),
    Migration(48, "book_scrape_gap_audited_at", _m048_gap_audited_at),
    Migration(49, "discussions", install_discussions),
    Migration(50, "community_accounts", install_community),
    Migration(51, "discussion_category", _m051_discussion_category),
    Migration(52, "book_forums", install_book_forums),
    Migration(53, "move_book_comments_to_forums", migrate_book_comments),
    Migration(54, "books_original_url", _m054_books_original_url),
]


def run_migrations(backend, logger):
    """Apply all unapplied migrations, serialized across processes."""
    conn = backend.get_connection()
    mysql_locked = False
    try:
        cursor = conn.cursor()
        if backend.name == "mysql":
            cursor.execute("SELECT GET_LOCK('t9_migrations', 30)")
            row = cursor.fetchone()
            mysql_locked = bool(row and row[0] == 1)
        elif backend.name == "sqlite":
            try:
                cursor.execute("BEGIN IMMEDIATE")
            except Exception:
                pass

        cursor.execute(_SCHEMA_MIGRATIONS_DDL[backend.name])
        conn.commit()

        cursor.execute("SELECT version FROM schema_migrations")
        applied = {row[0] for row in cursor.fetchall()}

        for mig in MIGRATIONS:
            if mig.version in applied:
                continue
            mig.apply(conn, cursor, backend, logger)
            try:
                cursor.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (mig.version, mig.name,
                     datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")))
                conn.commit()
                logger.info(f"Applied migration {mig.version}: {mig.name}")
            except Exception as e:
                msg = str(e).lower()
                if "duplicate" in msg or "unique" in msg:
                    conn.rollback()
                else:
                    raise
    finally:
        if mysql_locked:
            try:
                c = conn.cursor()
                c.execute("SELECT RELEASE_LOCK('t9_migrations')")
                c.fetchone()
            except Exception:
                pass
        conn.close()
