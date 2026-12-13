"""SQLite editorial journal. Triggers include CLI, MCP and direct maintenance writes."""

import datetime
import json
import uuid
from contextlib import contextmanager

FIELDS = {
    "chapters": (
        "title",
        "translated_content",
        "untranslated_content",
        "summary",
        "translation_model",
        "source_heading",
        "published_at",
    ),
    "entities": ("untranslated", "translation", "category", "incorrect_translation", "note", "gender"),
    "footnotes": ("anchor", "body", "source_term", "occurrence", "is_source"),
}


def install(conn, cursor, backend, logger):
    if backend.name != "sqlite":
        return  # MySQL is the frozen rollback installation.
    for definition in (
        "change_scope (singleton INTEGER PRIMARY KEY CHECK(singleton=1), token TEXT, label TEXT)",
        """book_changes (id INTEGER PRIMARY KEY, book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            token TEXT, label TEXT, at TEXT, object_type TEXT, object_id INTEGER,
            chapter_number INTEGER, prior TEXT, result TEXT, reverted_at TEXT)""",
        """interrupted_runs (id TEXT PRIMARY KEY, book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            queue_id INTEGER UNIQUE, chapter_number INTEGER, source TEXT NOT NULL, settings TEXT,
            attempt INTEGER, stage TEXT, error TEXT, updated TEXT, checkpoints TEXT, owner TEXT)""",
        """review_settings (book_id INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
            hold INTEGER DEFAULT 0)""",
        """review_exceptions (book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            fingerprint TEXT, reason TEXT, PRIMARY KEY(book_id, fingerprint))""",
        """term_aliases (book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            entity_id INTEGER REFERENCES entities(id) ON DELETE CASCADE, alias TEXT,
            PRIMARY KEY(book_id, alias))""",
        """comparison_cases (id INTEGER PRIMARY KEY, book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            chapter_number INTEGER, language TEXT, difficulty TEXT, source TEXT, reference TEXT,
            glossary TEXT, prompt TEXT)""",
        """comparison_results (id INTEGER PRIMARY KEY, case_id INTEGER REFERENCES comparison_cases(id)
            ON DELETE CASCADE, variant TEXT, output TEXT, metrics TEXT, at TEXT, prompt TEXT)""",
        """release_events (id INTEGER PRIMARY KEY, book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            chapter_number INTEGER, channel TEXT, revision TEXT, status TEXT, at TEXT)""",
    ):
        cursor.execute("CREATE TABLE IF NOT EXISTS " + definition)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_changes_book ON book_changes(book_id, token, id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_aliased_entity ON term_aliases(entity_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_release_events ON release_events(book_id,channel,id)")
    # Mirror confirmed local state transitions. No polling of external services.
    for table, channel, field, revision, status in (
        ("wp_publish_state", "WordPress", "content_hash", "NEW.content_hash", "'published'"),
        ("nu_releases", "NovelUpdates", "status", "NULL", "NEW.status"),
        (
            "chapters",
            "Reader",
            "published_at",
            "NEW.translation_date",
            "COALESCE(NEW.published_at, 'draft')",
        ),
    ):
        for event in ("INSERT", "UPDATE"):
            changed = f"AND NEW.{field} IS NOT OLD.{field}" if event == "UPDATE" else ""
            cursor.execute(f"""
                CREATE TRIGGER IF NOT EXISTS releases_{table}_{event} AFTER {event} ON {table}
                WHEN NEW.chapter_number IS NOT NULL {changed}
                  AND EXISTS(SELECT 1 FROM books WHERE id=NEW.book_id)
                BEGIN
                    INSERT INTO release_events(book_id,chapter_number,channel,revision,status,at)
                    VALUES (NEW.book_id,NEW.chapter_number,'{channel}',{revision},{status},
                            strftime('%Y-%m-%dT%H:%M:%f','now','localtime'));
                END""")
    # A CLI resume can finish a queue item without a WebInterface. Retire
    # a dormant web checkpoint in the same transaction as completing it.
    cursor.execute("""CREATE TRIGGER IF NOT EXISTS retire_queue_receipt AFTER DELETE ON queue
        WHEN OLD.status='processing'
        BEGIN
            DELETE FROM interrupted_runs WHERE queue_id=OLD.id AND owner IS NULL;
        END""")
    for table, fields in FIELDS.items():

        def snapshot(prefix):
            args = ", ".join(f"'{k}', {prefix}.{k}" for k in fields)
            return f"json_object({args})"

        number = {
            "chapters": "NEW.chapter_number",
            "entities": "NEW.origin_chapter",
            "footnotes": "(SELECT chapter_number FROM chapters WHERE id=NEW.chapter_id)",
        }[table]
        for event in ("INSERT", "UPDATE"):
            condition, prior = "", "NULL"
            if event == "UPDATE":
                condition = " AND (" + " OR ".join(f"NEW.{k} IS NOT OLD.{k}" for k in fields) + ")"
                prior = snapshot("OLD")
            cursor.execute(f"""
            CREATE TRIGGER IF NOT EXISTS journal_{table}_{event} AFTER {event} ON {table}
            WHEN NEW.book_id IS NOT NULL {condition}
                AND EXISTS (SELECT 1 FROM books WHERE id=NEW.book_id)
            BEGIN
              INSERT INTO book_changes(book_id,token,label,at,object_type,object_id,chapter_number,prior,result)
              VALUES (NEW.book_id, COALESCE((SELECT token FROM change_scope),lower(hex(randomblob(16)))),
                COALESCE((SELECT label FROM change_scope),'{table} {event.lower()}'),
                strftime('%Y-%m-%dT%H:%M:%f','now','localtime'),'{table}',NEW.id,
                {number},{prior},{snapshot("NEW")});
            END""")


@contextmanager
def operation(db, cursor, label, token=None):
    """SQLite serializes writers. The marker never leaves the write transaction."""
    if db.backend.name != "sqlite":
        yield
        return
    cursor.execute("INSERT INTO change_scope VALUES (1,?,?)", (token or uuid.uuid4().hex, label))
    try:
        yield
    finally:
        cursor.execute("DELETE FROM change_scope")


def history(db, book_id, before=None):
    with db._conn(dict_rows=True) as conn:
        return [
            dict(x)
            for x in conn.execute(
                """
            SELECT token, min(id) AS first_id, max(at) AS at, label,
              count(distinct CASE WHEN object_type='chapters' THEN object_id END) AS chapters,
              count(distinct CASE WHEN object_type='entities' THEN object_id END) AS terms,
              count(distinct CASE WHEN object_type='footnotes' THEN object_id END) AS footnotes,
              sum(prior IS NOT NULL AND reverted_at IS NULL) AS reversible
            FROM book_changes WHERE book_id=? AND (? IS NULL OR id < ?)
            GROUP BY token ORDER BY max(id) DESC LIMIT 40""",
                (book_id, before, before),
            )
        ]


def restore(db, book_id, token, apply=False):
    """Restore only unchanged fields. Changed rows stay untouched and are reported."""
    now = datetime.datetime.now().isoformat()
    changes, conflicts, rerender, reindex = [], [], set(), set()
    withdraw = False
    with db._conn(dict_rows=True) as conn:
        c = conn.cursor()
        c.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        rows = c.execute(
            """SELECT * FROM book_changes WHERE token=? AND book_id=?
                           AND reverted_at IS NULL ORDER BY id""",
            (token, book_id),
        ).fetchall()
        groups = {}
        for row in rows:
            key = row["object_type"], row["object_id"]
            groups.setdefault(key, []).append(row)
        if apply:
            c.execute("INSERT INTO change_scope VALUES (1,?,?)", (uuid.uuid4().hex, "Restore changes"))
        for (table, obj), group in groups.items():
            first, last = group[0], group[-1]
            old, new = json.loads(first["prior"] or "{}"), json.loads(last["result"])
            fields = [k for k in FIELDS[table] if old.get(k) != new[k]]
            info = dict(
                kind=table,
                id=obj,
                chapter=first["chapter_number"],
                fields=fields,
                before=old.get("title") or old.get("translation") or old.get("anchor"),
                after=new.get("title") or new.get("translation") or new.get("anchor"),
            )
            if not first["prior"]:
                changes.append(dict(info, creation=True))
                continue
            current = c.execute(
                f"SELECT * FROM {table} WHERE id=? AND book_id=?", (obj, book_id)
            ).fetchone()
            if not current or any(current[k] != new[k] for k in fields):
                conflicts.append(info)
                continue
            if table == "chapters":
                info["chapter"] = current["chapter_number"]
                body = (
                    old["translated_content"]
                    if "translated_content" in fields
                    else current["translated_content"]
                )
                anchors = c.execute(
                    "SELECT anchor, occurrence FROM footnotes WHERE chapter_id=? AND is_source=0", (obj,)
                ).fetchall()
                if anchors:
                    try:
                        prose = "\n".join(json.loads(body))
                    except (TypeError, ValueError):
                        prose = body or ""
                    info["orphan_risk"] = [a for a, n in anchors if prose.count(a) < n]
                    if "translated_content" in fields:
                        rerender.add(obj)
                if "published_at" in fields:
                    info["publication"] = [new["published_at"], old["published_at"]]
                    if (
                        current["published_at"]
                        and current["published_at"] <= now
                        and (not old["published_at"] or old["published_at"] > now)
                    ):
                        withdraw = True
            changes.append(info)
            if not apply:
                continue
            values = {k: old[k] for k in fields}
            if table == "entities":
                for key, setter in (("note", db.set_entity_note), ("gender", db.set_entity_gender)):
                    if key in values:
                        setter(obj, values.pop(key), author="human", cursor=c)
            elif table == "chapters":
                values["translation_date"] = now
                if "untranslated_content" in fields:
                    reindex.add(obj)
            else:
                rerender.add(current["chapter_id"])
            if values:
                assignments = ", ".join(f"{k}=?" for k in values)
                c.execute(f"UPDATE {table} SET {assignments} WHERE id=?", (*values.values(), obj))
            c.execute(
                "UPDATE book_changes SET reverted_at=? WHERE token=? AND book_id=? "
                "AND object_type=? AND object_id=?",
                (now, token, book_id, table, obj),
            )
        if apply:
            c.execute("DELETE FROM change_scope")
    if apply:
        db.invalidate_epub_cache(book_id, purge=withdraw)
        for chapter_id in rerender:
            db.rerender_chapter_footnotes(chapter_id)
        index = db.entity_index_rows(book_id) if reindex else []
        for chapter_id in reindex:
            chapter = db.get_chapter(chapter_id=chapter_id)
            if chapter:
                db.index_chapter_entities(chapter_id, book_id, chapter["untranslated"], index_rows=index)
    return dict(changes=changes, conflicts=conflicts)


def install_chapter_comparisons(conn, cursor, backend, logger):
    if backend.name != "sqlite":
        return
    cursor.execute(
        """CREATE TABLE IF NOT EXISTS chapter_comparisons (id TEXT PRIMARY KEY, book_id INTEGER REFERENCES books(id) ON DELETE CASCADE,
            chapter_number INTEGER, title TEXT, source_type TEXT, source_id INTEGER, source TEXT NOT NULL,
            instructions TEXT, models TEXT NOT NULL, reviewers TEXT NOT NULL, status TEXT NOT NULL,
            progress TEXT, translations TEXT NOT NULL, reviews TEXT NOT NULL, error TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_chapter_comparisons_book ON chapter_comparisons(book_id,created_at)")
    if "owner" not in {row[1] for row in cursor.execute("PRAGMA table_info(chapter_comparisons)")}:
        cursor.execute("ALTER TABLE chapter_comparisons ADD COLUMN owner TEXT")
