"""Durable receipts for web translations. Successful saves retire them atomically."""

from datetime import datetime
import hashlib
import json
import uuid
from copy import deepcopy

from db.queue_repo import worker_identity, _pid_is_alive


def digest(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def alive(owner):
    if not owner:
        return False
    host, _, pid = owner.rpartition(":")
    return host != worker_identity().rpartition(":")[0] or (pid.isdecimal() and _pid_is_alive(int(pid)))


def interrupted(interface, error):
    """Recording a failure must never prevent the job or claim being released."""
    receipt = getattr(interface, "receipt", None)
    if receipt:
        try:
            receipt.save(None, str(error) or type(error).__name__)
        except Exception as exc:
            receipt.db.logger.error(f"Could not update interrupted run {receipt.id}: {exc}")


class Receipt:
    def __init__(self, db, book, chapter, lines, settings, queue_id=None, resume=None, fresh=False):
        self.db = db
        self.id = resume or uuid.uuid4().hex
        self.data = {}
        self.attempt = 1
        with db._conn(dict_rows=True) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM interrupted_runs WHERE book_id=? AND (id=? OR queue_id=?)",
                (book, self.id, queue_id),
            ).fetchone()
            if row:
                if alive(row["owner"]) or (resume and row["id"] != resume):
                    raise ValueError("This translation is already active")
                self.attempt = row["attempt"] + 1
                self.id = row["id"]
                if (
                    not fresh
                    and json.loads(row["source"]) == lines
                    and json.loads(row["settings"]) == settings
                    and row["chapter_number"] == chapter
                ):
                    self.data = json.loads(row["checkpoints"])
            elif resume:
                raise ValueError("The previous attempt has already completed or was discarded")
            conn.execute(
                """INSERT OR REPLACE INTO interrupted_runs
                (id,book_id,chapter_number,queue_id,source,settings,stage,updated,checkpoints,attempt,owner)
                VALUES (?,?,?,?,?,?,'Preparing source',?,?,?,?)""",
                (
                    self.id,
                    book,
                    chapter,
                    queue_id,
                    json.dumps(lines),
                    json.dumps(settings),
                    datetime.now().isoformat(),
                    json.dumps(self.data),
                    self.attempt,
                    worker_identity(),
                ),
            )

    def save(self, stage, error=None):
        with self.db._conn() as conn:
            changed = conn.execute(
                """UPDATE interrupted_runs SET stage=COALESCE(?,stage),error=?,updated=?,checkpoints=?,owner=?
                         WHERE id=? AND attempt=?""",
                (
                    stage,
                    error,
                    datetime.now().isoformat(),
                    json.dumps(self.data),
                    None if error else worker_identity(),
                    self.id,
                    self.attempt,
                ),
            )
            if changed.rowcount != 1 and not error:
                raise RuntimeError("Translation no longer owns its receipt")

    def checkpoint(self, key, value, stage):
        self.data[key] = deepcopy(value)
        self.save(stage)

    def finish(self, cursor):
        cursor.execute("DELETE FROM interrupted_runs WHERE id=? AND attempt=?", (self.id, self.attempt))
        if cursor.rowcount != 1:
            raise RuntimeError("Translation no longer owns its receipt")


def inbox(db, book=None):
    with db._conn(dict_rows=True) as conn:
        rows = conn.execute(
            """SELECT r.id,r.book_id,b.title,r.chapter_number,r.queue_id,r.attempt,
               r.stage,r.updated,r.error,r.owner,json_array_length(r.source) AS lines,
               (SELECT COUNT(*) FROM json_each(r.checkpoints) WHERE key LIKE 'chunk-%') AS chunks
               FROM interrupted_runs r JOIN books b ON b.id=r.book_id
               WHERE (? IS NULL OR r.book_id=?) ORDER BY r.updated DESC""",
            (book, book),
        )
        return [dict(r) for r in rows if not alive(r["owner"])]
