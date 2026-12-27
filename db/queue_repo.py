import json
import os
import sys
import datetime
import socket
import threading
from db.results import QueueClaim
import traceback
from modules import apply_source_ingest, apply_source_module


class EmptySource(ValueError):
    """A source transform removed all translatable text."""


def worker_identity():
    """Identity stamped into queue.claimed_by: '<host>:<pid>'.

    Lets a restarting process tell its own dead claims (reclaimable) apart from
    claims held by a *live* worker — the admin app, a CLI --resume, or the
    public app booting while a translation runs in the other process.
    """
    pid_suffix = f":{os.getpid()}"
    host_budget = max(1, 64 - len(pid_suffix))
    return f"{socket.gethostname()[:host_budget]}{pid_suffix}"


def _releaser():
    """Who is releasing a claim: pid, program and thread, for the warning log.
    A worker that loses its claim mid-chapter fails at save time; this line is
    how to find out which process took it."""
    prog = os.path.basename(sys.argv[0]) if sys.argv and sys.argv[0] else "?"
    return f"pid {os.getpid()} ({prog}, thread {threading.current_thread().name})"


def _pid_is_alive(pid):
    """True if some process holds `pid`. Errs toward 'alive' when unsure.

    A false 'alive' only strands the row until the age-based sweep; a false
    'dead' would let a second worker claim a chapter that is mid-translation.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by another user
    except Exception:
        return True
    return True


# An unnumbered item queued within this many seconds of the book's previous
# item continues its sequence (previous number + 1). See _infer_sequence_number.
QUEUE_SEQUENCE_WINDOW_SECONDS = 10


class QueueRepo:
    """Translation queue management (translation_queue table)."""

    def _infer_sequence_number(self, book_id, retranslation_reason):
        """Chapter number for an item queued without one, or None.

        An unnumbered item queued right behind a numbered one for the same book
        is the next chapter of the same feed (pasting or scripting a run of
        chapters), so it takes previous + 1. Deliberately not max(chapter) + 1:
        re-queueing an earlier stretch (a rescrape) must continue *that*
        stretch, not jump to the book's head.

        Only when neither side is a retranslation — a retranslation of chN says
        nothing about what comes after it — and the previous item was queued
        within QUEUE_SEQUENCE_WINDOW_SECONDS. Otherwise None: the number stays
        NULL and is settled at translation time as before.
        """
        if (retranslation_reason or "").strip():
            return None
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT chapter_number, created_date, retranslation_reason "
                "FROM queue WHERE book_id = ? ORDER BY id DESC LIMIT 1",
                (book_id,),
            )
            row = cursor.fetchone()
        if not row:
            return None
        prev_number, prev_created, prev_reason = row
        if not isinstance(prev_number, int) or prev_number <= 0:
            return None
        if (prev_reason or "").strip():
            return None
        try:
            prev_dt = datetime.datetime.fromisoformat(str(prev_created))
        except (TypeError, ValueError):
            return None
        age = (datetime.datetime.now() - prev_dt).total_seconds()
        if not 0 <= age <= QUEUE_SEQUENCE_WINDOW_SECONDS:
            return None
        return prev_number + 1

    def shift_queue_chapter_numbers(self, book_id, from_chapter, delta=1, exclude_queue_id=None):
        """Bulk-shift queue.chapter_number for one book.

        Used by the chapter-conflict 'insert_shift' resolution to make room
        at `from_chapter` (typically existing_chapter_number + 1) for the
        incoming item. Returns rowcount, or -1 on error.
        """
        if not isinstance(delta, int) or delta == 0:
            return 0
        if not isinstance(from_chapter, int) or from_chapter < 1:
            return 0
        with self._conn() as conn:
            cursor = conn.cursor()
            try:
                if exclude_queue_id is not None:
                    cursor.execute(
                        "UPDATE queue SET chapter_number = chapter_number + ? "
                        "WHERE book_id = ? AND chapter_number IS NOT NULL "
                        "AND chapter_number >= ? AND id != ?",
                        (delta, book_id, from_chapter, exclude_queue_id),
                    )
                else:
                    cursor.execute(
                        "UPDATE queue SET chapter_number = chapter_number + ? "
                        "WHERE book_id = ? AND chapter_number IS NOT NULL "
                        "AND chapter_number >= ?",
                        (delta, book_id, from_chapter),
                    )
                affected = cursor.rowcount
            except Exception as e:
                conn.rollback()
                self.logger.error(
                    f"shift_queue_chapter_numbers failed (book={book_id}, "
                    f"from={from_chapter}, delta={delta}): {e}"
                )
                return -1
        return affected

    def insert_queue_slot(self, book_id, target, claim=None):
        """Shift the tail and move the incoming claim as one transaction."""
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE queue SET chapter_number = chapter_number + 1 "
                        "WHERE book_id = ? AND chapter_number >= ? AND id != ?",
                        (book_id, target, claim["id"] if claim else -1))
            shifted = cur.rowcount
            if claim:
                cur.execute("UPDATE queue SET chapter_number = ? WHERE book_id = ? "
                            "AND id = ? AND status = 'processing' AND claimed_at = ?",
                            (target, book_id, claim["id"], claim["claimed_at"]))
                if cur.rowcount != 1:
                    raise RuntimeError("Queue claim changed during renumbering")
            return shifted

    def update_queue_chapter_number(self, queue_id, new_chapter_number):
        """Update a single queue row's chapter_number. Returns True on success."""
        if not isinstance(new_chapter_number, int) or new_chapter_number < 1:
            return False
        with self._conn() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "UPDATE queue SET chapter_number = ? WHERE id = ?",
                    (new_chapter_number, queue_id),
                )
                return cursor.rowcount == 1
            except Exception as e:
                conn.rollback()
                self.logger.error(
                    f"update_queue_chapter_number failed (queue_id={queue_id}, "
                    f"new={new_chapter_number}): {e}"
                )
                return False

    def queued_source_lines(self, book_id, chapter_number):
        """Content lines of the book's first queue row numbered
        ``chapter_number`` (queued or claimed), or None."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT content FROM queue WHERE book_id = ? AND chapter_number = ? "
                "ORDER BY id LIMIT 1", (book_id, chapter_number))
            row = cursor.fetchone()
        if not row or row[0] is None:
            return None
        try:
            content = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            content = row[0]
        return content.split("\n") if isinstance(content, str) else content

    # Queue management section
    def _reattach_source_heading(self, book_id, chapter_number, content):
        """Put a chapter's stored heading back in front of its source when that
        source is queued again (retranslation, batch requeue, scrape append).

        save_chapter moves the heading off the stored source into
        chapters.source_heading (source_heading.py), so without this a requeued
        chapter would reach the model with no title. It applies only when
        `content` starts the way the stored source does, i.e. it *is* that
        source, and doesn't already open with a heading."""
        if not isinstance(content, list) or not isinstance(chapter_number, int):
            return content
        from source_heading import is_source_heading
        first = next((l.strip() for l in content if isinstance(l, str) and l.strip()), "")
        if not first or is_source_heading(first):
            return content
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT source_heading, SUBSTR(untranslated_content, 1, 2000) FROM chapters "
                    "WHERE book_id = ? AND chapter_number = ? AND source_heading IS NOT NULL",
                    (book_id, chapter_number))
                row = cursor.fetchone()
        except Exception as e:
            self.logger.error(f"Source heading lookup failed for book {book_id} ch{chapter_number}: {e}")
            return content
        if not row or not row[0]:
            return content
        from db.scrape_repo import _first_source_line
        if _first_source_line(row[1] or "") != first:
            return content
        return [row[0], ""] + list(content)

    def add_to_queue(self, book_id, content, title=None, chapter_number=None, source=None, metadata=None, priority=False, retranslation_reason=None, *, scrape_checkpoint=None):
        """
        Add an item to the translation queue.

        Args:
            book_id: Book ID (required, NOT NULL)
            content: List of content lines or string
            title: Chapter title (optional)
            chapter_number: Chapter number (optional)
            source: Source file path or description (optional)
            metadata: Additional metadata dict (optional)
            priority: If True, place at the front of the queue instead of the back
            retranslation_reason: Optional free-text reason shown to the model
                when retranslating an existing chapter. Appended to the system prompt.

        Returns:
            int: Queue item ID if successful, None otherwise
        """
        try:
            # Verify book exists
            book = self.get_book(book_id=book_id)
            if not book:
                self.logger.error(f"Book with ID {book_id} not found")
                return None

            if chapter_number is None:
                inferred = self._infer_sequence_number(book_id, retranslation_reason)
                if inferred is not None:
                    chapter_number = inferred
                    self.logger.info(
                        f"Queue item for book {book_id} had no chapter number; "
                        f"continuing the previous item's sequence as ch{inferred}"
                    )

            # Per-book module source transforms (trad→simp, novel543 boilerplate strip, …)
            content = apply_source_ingest(book, content, self.config, self.logger, db=self,
                                          chapter_number=chapter_number)
            lines = content if isinstance(content, list) else [content]
            if not any(str(line or "").strip() for line in lines):
                raise EmptySource("No source text remains after preprocessing")
            content = self._reattach_source_heading(book_id, chapter_number, content)
            # The title is source text too. Only trad→simp applies to it — the
            # other source transforms (ad stripping, chatgroup tables, …) are
            # for chapter bodies. Without this a traditional raw queued fine-
            # grained simplified content under a traditional title (book 106).
            if isinstance(title, str) and title:
                title = apply_source_module(book, title, "trad_to_simp", self.config,
                                            self.logger, db=self,
                                            chapter_number=chapter_number)
            with self._conn() as conn:
                cursor = conn.cursor()

                # Serialize content as JSON if list (like chapters table)
                if isinstance(content, list):
                    content_json = json.dumps(content, ensure_ascii=False)
                else:
                    content_json = content

                # Serialize metadata if provided
                metadata_json = json.dumps(metadata, ensure_ascii=False) if metadata else None

                # Get current timestamp
                from datetime import datetime
                created_date = datetime.now().isoformat()

                # Normalize reason: treat empty/whitespace as None
                reason = (retranslation_reason or "").strip() or None

                # Insert queue item. The position is computed inside the INSERT
                # (single statement) — a separate SELECT MAX + INSERT raced under
                # concurrency and the loser's row violated the UNIQUE(position)
                # constraint (silently swallowed in non-strict mode).
                if priority:
                    pos_select = "SELECT COALESCE(MIN(position), 1) - 1 FROM queue"
                else:
                    pos_select = "SELECT COALESCE(MAX(position), -1) + 1 FROM queue"
                # Under MySQL InnoDB concurrency, simultaneous inserts can hit
                # duplicate position or lock-upgrade deadlock (1213); retry briefly.
                queue_id = None
                for attempt in range(4):
                    try:
                        cursor.execute(f'''
                    INSERT INTO queue (book_id, chapter_number, title, source, content, metadata, position, created_date, retranslation_reason)
                    SELECT ?, ?, ?, ?, ?, ?, ({pos_select}), ?, ?
                    ''', (book_id, chapter_number, title or "Untitled", source, content_json, metadata_json, created_date, reason))
                        queue_id = cursor.lastrowid
                        break
                    except Exception as ins_err:
                        msg = str(ins_err).lower()
                        if attempt < 3 and ("deadlock" in msg or "1213" in msg or "duplicate" in msg or "unique" in msg):
                            conn.rollback()
                            continue
                        raise

                if scrape_checkpoint:
                    # The receipt survives even if a translator consumes the row
                    # before a failed batch is retried.
                    task_id, summary = scrape_checkpoint
                    cursor.execute("UPDATE scrape_tasks SET result_summary = ? WHERE id = ? AND book_id = ?",
                                   (json.dumps(summary), task_id, book_id))
                    if cursor.rowcount != 1:
                        raise RuntimeError("Scrape task disappeared before enqueue")
                cursor.execute("SELECT position FROM queue WHERE id = ?", (queue_id,))
                row = cursor.fetchone()
                next_position = row[0] if row else None

            self.logger.info(f"Added item to queue (ID: {queue_id}, position: {next_position}) for book '{book['title']}'")
            return queue_id

        except Exception as e:
            self.logger.error(f"Error adding to queue: {e}\n{traceback.format_exc()}")
            if self.strict_writes or isinstance(e, EmptySource):
                raise
            return None

    # Only "queued" rows are available for claim/list/count. "processing"
    # means another worker has claimed the row until it finishes or releases.
    _QUEUED_STATUS = "(q.status IS NULL OR q.status = 'queued')"

    @staticmethod
    def _row_to_queue_item(row):
        content_json = row[5]
        try:
            content = json.loads(content_json)
        except (json.JSONDecodeError, TypeError):
            content = content_json

        metadata_json = row[6]
        metadata = None
        if metadata_json:
            try:
                metadata = json.loads(metadata_json)
            except (json.JSONDecodeError, TypeError):
                pass

        return {
            'id': row[0],
            'book_id': row[1],
            'chapter_number': row[2],
            'title': row[3],
            'source': row[4],
            'content': content,
            'metadata': metadata,
            'position': row[7],
            'created_date': row[8],
            'book_title': row[9],
            'retranslation_reason': row[10],
            'chapter_instructions': row[11],
        }

    def get_next_queue_item(self, book_id=None):
        """
        Peek at the next queued item (lowest position) without claiming it.

        Prefer claim_next_queue_item() before starting work so concurrent
        consumers cannot take the same row.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                if book_id:
                    cursor.execute(f'''
                SELECT q.id, q.book_id, q.chapter_number, q.title, q.source, q.content,
                       q.metadata, q.position, q.created_date, b.title as book_title,
                       q.retranslation_reason, q.chapter_instructions
                FROM queue q
                JOIN books b ON q.book_id = b.id
                WHERE q.book_id = ? AND {self._QUEUED_STATUS}
                ORDER BY q.position ASC
                LIMIT 1
                ''', (book_id,))
                else:
                    cursor.execute(f'''
                SELECT q.id, q.book_id, q.chapter_number, q.title, q.source, q.content,
                       q.metadata, q.position, q.created_date, b.title as book_title,
                       q.retranslation_reason, q.chapter_instructions
                FROM queue q
                JOIN books b ON q.book_id = b.id
                WHERE {self._QUEUED_STATUS}
                ORDER BY q.position ASC
                LIMIT 1
                ''')
                row = cursor.fetchone()
            if not row:
                return None
            return self._row_to_queue_item(row)
        except Exception as e:
            self.logger.error(f"Error getting next queue item: {e}")
            return None

    def get_queue_item_book_id(self, queue_id):
        """Return the book a queue row belongs to, or None if it is gone.

        Used by the release endpoint to decide whether the row's *own* book is
        translating — a job on some other book has no claim on it.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT book_id FROM queue WHERE id = ?", (queue_id,))
                row = cursor.fetchone()
            return row[0] if row else None
        except Exception as e:
            self.logger.error(f"Error getting book for queue item {queue_id}: {e}")
            return None

    def claim_next_queue_item(self, book_id=None, worker_id=None, *, queue_id=None) -> QueueClaim | None:
        """
        Atomically claim the next queued item for processing.

        Sets status='processing' in the same transaction as the SELECT so two
        workers cannot process one book simultaneously. Importers can
        request a specific queue_id. Use complete_claim on success or
        release_queue_item on failure, with the returned claim timestamp.

        claimed_by defaults to '<host>:<pid>' so release_dead_worker_claims()
        can reclaim the row if this process dies holding it (e.g. a restart
        during the two-pass entity-review pause, which blocks indefinitely).
        """
        now = datetime.datetime.now().isoformat()
        worker = (worker_id or worker_identity())[:64]
        is_mysql = getattr(self.backend, "name", None) == "mysql"
        lock_clause = " FOR UPDATE SKIP LOCKED" if is_mysql else ""
        try:
            for _attempt in range(5):
                with self._conn() as conn:
                    cursor = conn.cursor()
                    # SQLite serializes selection and claim. On MySQL also
                    # lock the book row so SKIP LOCKED cannot skip ahead
                    # to chapter two of a book another worker just selected.
                    if not is_mysql:
                        cursor.execute("BEGIN IMMEDIATE")
                    scope = "AND q.book_id = ?" if book_id is not None else ""
                    params = [book_id] if book_id is not None else []
                    if queue_id is not None:
                        scope += " AND q.id = ?"
                        params.append(queue_id)
                    cursor.execute(f'''
                        SELECT q.id, q.book_id FROM queue q
                        WHERE {self._QUEUED_STATUS} {scope}
                        AND NOT EXISTS (SELECT 1 FROM queue running
                                        WHERE running.book_id = q.book_id
                                        AND running.status = 'processing')
                        ORDER BY q.position LIMIT 1{lock_clause}
                    ''', params)
                    row = cursor.fetchone()
                    if not row:
                        return None
                    qid = row[0]
                    if is_mysql:
                        cursor.execute("SELECT id FROM books WHERE id = ? FOR UPDATE", (row[1],))
                        cursor.fetchone()
                        cursor.execute("SELECT id FROM queue WHERE book_id = ? "
                                       "AND status = 'processing' LIMIT 1 FOR UPDATE", (row[1],))
                        if cursor.fetchone():
                            continue

                    cursor.execute(
                        "UPDATE queue SET status = 'processing', claimed_at = ?, claimed_by = ? "
                        "WHERE id = ? AND (status IS NULL OR status = 'queued')",
                        (now, worker, qid),
                    )
                    if cursor.rowcount != 1:
                        # Lost the race to another claimer — retry for the next row.
                        continue

                    cursor.execute('''
                    SELECT q.id, q.book_id, q.chapter_number, q.title, q.source, q.content,
                           q.metadata, q.position, q.created_date, b.title as book_title,
                           q.retranslation_reason, q.chapter_instructions
                    FROM queue q
                    JOIN books b ON q.book_id = b.id
                    WHERE q.id = ?
                    ''', (qid,))
                    full = cursor.fetchone()
                if not full:
                    return None
                item = self._row_to_queue_item(full)
                item["claimed_at"] = now
                return item
            return None
        except Exception as e:
            self.logger.error(f"Error claiming next queue item: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return None

    def set_queue_item_instructions(self, queue_id, instructions):
        """Set (or, with blank/None, clear) a queued chapter's translator
        instructions. Returns True if the row exists.

        Allowed on a row that is processing too: the run in flight already
        built its prompt, so the text takes effect the next time the chapter
        is translated — which, after a refusal, is the point.
        """
        text = (instructions or "").strip() or None
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id FROM queue WHERE id = ?", (queue_id,))
                if not cursor.fetchone():
                    return False
                cursor.execute(
                    "UPDATE queue SET chapter_instructions = ? WHERE id = ?",
                    (text, queue_id),
                )
            return True
        except Exception as e:
            self.logger.error(f"Error setting instructions on queue item {queue_id}: {e}")
            if self.strict_writes:
                raise
            return False

    def complete_claim(self, cursor, item):
        """Retire a finished claim inside the chapter-save transaction.

        If the row was handed back to the queue while this worker still held
        it (a sweep or a release that misjudged the worker), and nobody has
        claimed it since, take it back: the translation in hand is for exactly
        that row, and the save transaction holds the write lock, so no one can
        claim it in between. Only a row that is gone or held by another claim
        fails the save.
        """
        cursor.execute("DELETE FROM queue WHERE id = ? AND status = 'processing' AND claimed_at = ?",
                       (item["id"], item["claimed_at"]))
        if cursor.rowcount == 1:
            return
        cursor.execute("SELECT status, claimed_at, claimed_by FROM queue WHERE id = ?", (item["id"],))
        row = cursor.fetchone()
        if row and (row[0] is None or row[0] == "queued"):
            # Re-stamp first so the retire_queue_receipt trigger sees a
            # processing row, exactly as on the normal path.
            cursor.execute(
                "UPDATE queue SET status = 'processing', claimed_at = ? "
                "WHERE id = ? AND (status IS NULL OR status = 'queued')",
                (item["claimed_at"], item["id"]))
            cursor.execute("DELETE FROM queue WHERE id = ? AND status = 'processing' AND claimed_at = ?",
                           (item["id"], item["claimed_at"]))
            if cursor.rowcount == 1:
                self.logger.warning(
                    f"Queue item {item['id']} (book {item.get('book_id')}, ch{item.get('chapter_number')}) "
                    f"was released while this worker held it; nobody re-claimed it, so the "
                    f"finished translation completes it")
                return
        state = ("deleted" if not row
                 else f"status={row[0]}, claimed_at={row[1]}, claimed_by={row[2]}")
        raise RuntimeError(f"Queue item is no longer owned by this worker ({state})")

    def release_queue_item(self, queue_id, claimed_at=None):
        """Return a claimed item to the queue (status=queued) after cancel/error."""
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE queue SET status = 'queued', claimed_at = NULL, claimed_by = NULL "
                    "WHERE id = ? AND status = 'processing'" +
                    (" AND claimed_at = ?" if claimed_at else ""),
                    (queue_id, claimed_at) if claimed_at else (queue_id,),
                )
                released = cursor.rowcount > 0
            if released:
                self.logger.warning(f"Queue item {queue_id} released back to the queue by {_releaser()}")
            return released
        except Exception as e:
            self.logger.error(f"Error releasing queue item {queue_id}: {e}")
            if self.strict_writes:
                raise
            return False

    def recover_translation_claims(self):
        """Run only when starting a translation worker with host PID visibility.

        A scraper or reporting process may share our hostname but run in a
        separate PID namespace. Neither sweep is safe on ordinary DB open.
        """
        try:
            self.release_dead_worker_claims(include_self=(os.getpid() == 1))
        except Exception as e:
            self.logger.warning(f"Dead worker claim release skipped: {e}")
        try:
            self.release_stale_queue_claims()
        except Exception as e:
            self.logger.warning(f"Stale queue claim release skipped: {e}")

    def release_dead_worker_claims(self, include_self: bool = False):
        """Re-queue items whose claiming process is gone.

        When `include_self=True` (startup initialization before any worker
        threads have started in this process), claims matching our own PID are
        also reclaimed — necessary in Docker where uvicorn restarts as PID 1.
        """
        host = socket.gethostname()
        my_pid = os.getpid()
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, claimed_by FROM queue WHERE status = 'processing'"
                )
                rows = cursor.fetchall()

                dead = []
                for qid, claimed_by in rows:
                    if not claimed_by or ":" not in claimed_by:
                        continue  # legacy/unknown owner — leave to the age sweep
                    owner_host, _, pid_str = claimed_by.rpartition(":")
                    pid_suffix_len = len(pid_str) + 1
                    expected_host = host[: max(1, 64 - pid_suffix_len)]
                    if owner_host != expected_host and owner_host != host:
                        continue  # another machine — can't check liveness
                    try:
                        pid = int(pid_str)
                    except ValueError:
                        continue
                    if (include_self and pid == my_pid) or not _pid_is_alive(pid):
                        dead.append(qid)

                owners = dict(rows)
                for qid in dead:
                    cursor.execute(
                        "UPDATE queue SET status = 'queued', claimed_at = NULL, "
                        "claimed_by = NULL WHERE id = ? AND status = 'processing' AND claimed_by = ?",
                        (qid, owners[qid]),
                    )
            if dead:
                self.logger.warning(
                    f"Re-queued {len(dead)} claim(s) held by dead worker(s) "
                    f"{sorted({owners[q] for q in dead})}: {dead} — swept by {_releaser()}"
                )
            return len(dead)
        except Exception as e:
            self.logger.error(f"Error releasing dead worker claims: {e}")
            return 0

    def release_stale_queue_claims(self, max_age_hours=6):
        """Re-queue items stuck in 'processing' longer than max_age_hours.

        Backstop for claims release_dead_worker_claims() can't judge: another
        host, or the legacy PID-less 'worker' stamp.
        """
        try:
            cutoff = (
                datetime.datetime.now() - datetime.timedelta(hours=max_age_hours)
            ).isoformat()
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id, claimed_by, claimed_at FROM queue "
                               "WHERE status = 'processing' AND (claimed_at IS NULL OR claimed_at < ?)",
                               (cutoff,))
                n = 0
                for qid, owner, stamp in cursor.fetchall():
                    host, _, pid = (owner or "").rpartition(":")
                    if (pid.isdecimal() and host == socket.gethostname()[:max(1, 63 - len(pid))]
                            and _pid_is_alive(int(pid))):
                        continue
                    cursor.execute(
                        "UPDATE queue SET status = 'queued', claimed_at = NULL, claimed_by = NULL "
                        "WHERE id = ? AND status = 'processing' AND COALESCE(claimed_at, '') = ?",
                        (qid, stamp or ""))
                    n += cursor.rowcount
            if n:
                self.logger.warning(f"Released {n} stale queue claim(s) — swept by {_releaser()}")
            return n
        except Exception as e:
            self.logger.error(f"Error releasing stale queue claims: {e}")
            return 0

    def remove_from_queue(self, queue_id):
        """
        Remove an item from the queue.

        Remaining rows are NOT renumbered — gaps in `position` are fine, and
        leaving them is what makes this safe to call from several book workers
        at once (a global renumber would race on UNIQUE(position)).

        Args:
            queue_id: Queue item ID to remove

        Returns:
            bool: True if successful
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                # Get the position of the item being removed
                cursor.execute('SELECT position FROM queue WHERE id = ?', (queue_id,))
                row = cursor.fetchone()

                if not row:
                    self.logger.warning(f"Queue item {queue_id} not found")
                    return False

                removed_position = row[0]

                # Delete the item (no need to reorder — gaps in position are fine)
                cursor.execute('DELETE FROM queue WHERE id = ?', (queue_id,))

            self.logger.info(f"Removed queue item {queue_id} from position {removed_position}")
            return True

        except Exception as e:
            self.logger.error(f"Error removing from queue: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def list_queue(self, book_id=None, include_content=False, include_processing=False):
        """
        List all items in the queue.

        Args:
            book_id: Optional book ID to filter by specific book
            include_content: When False (default), the large per-item content
                and metadata columns are not fetched or decoded — they are
                returned as None. List/UI callers never use them; fetching them
                made the queue page download every queued chapter's full text.
                Pass True only when the actual chapter content is needed.
            include_processing: Also list rows claimed by a worker. The admin UI
                passes True so an in-flight chapter doesn't appear to vanish from
                the queue the moment it's claimed — which is how a two-pass run
                stranded mid-review used to look like it had eaten the chapter.

        Returns:
            list: List of queue item dicts ordered by position. Each carries
                'status' ('queued' or 'processing') and 'claimed_at'.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                content_cols = "q.content, q.metadata," if include_content else ""
                status_filter = (
                    f"({self._QUEUED_STATUS} OR q.status = 'processing')"
                    if include_processing
                    else self._QUEUED_STATUS
                )

                if book_id:
                    cursor.execute(f'''
                SELECT q.id, q.book_id, q.chapter_number, q.title, q.source, {content_cols}
                       q.position, q.created_date, b.title as book_title,
                       q.retranslation_reason, q.status, q.claimed_at,
                       q.chapter_instructions
                FROM queue q
                JOIN books b ON q.book_id = b.id
                WHERE q.book_id = ? AND {status_filter}
                ORDER BY q.position ASC
                ''', (book_id,))
                else:
                    cursor.execute(f'''
                SELECT q.id, q.book_id, q.chapter_number, q.title, q.source, {content_cols}
                       q.position, q.created_date, b.title as book_title,
                       q.retranslation_reason, q.status, q.claimed_at,
                       q.chapter_instructions
                FROM queue q
                JOIN books b ON q.book_id = b.id
                WHERE {status_filter}
                ORDER BY q.position ASC
                ''')

                rows = cursor.fetchall()

            result = []
            for row in rows:
                if include_content:
                    # Deserialize content
                    content_json = row[5]
                    try:
                        content = json.loads(content_json)
                    except (json.JSONDecodeError, TypeError):
                        content = content_json

                    # Deserialize metadata if present
                    metadata_json = row[6]
                    metadata = None
                    if metadata_json:
                        try:
                            metadata = json.loads(metadata_json)
                        except (json.JSONDecodeError, TypeError):
                            pass
                    tail = row[7:]
                else:
                    content = None
                    metadata = None
                    tail = row[5:]

                result.append({
                    'id': row[0],
                    'book_id': row[1],
                    'chapter_number': row[2],
                    'title': row[3],
                    'source': row[4],
                    'content': content,
                    'metadata': metadata,
                    'position': tail[0],
                    'created_date': tail[1],
                    'book_title': tail[2],
                    'retranslation_reason': tail[3],
                    'status': tail[4] or 'queued',
                    'claimed_at': tail[5],
                    'chapter_instructions': tail[6],
                })

            return result

        except Exception as e:
            self.logger.error(f"Error listing queue: {e}")
            return []

    def get_queued_book_ids(self):
        """
        Return the distinct book IDs that currently have queued items.

        Cheap index-friendly scan used to populate the queue page's book
        filter without re-fetching the entire (content-laden) queue.

        Returns:
            list[int]: Distinct book IDs present in the queue.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT DISTINCT book_id FROM queue "
                    "WHERE status IS NULL OR status = 'queued'")
                rows = cursor.fetchall()
            return [row[0] for row in rows]
        except Exception as e:
            self.logger.error(f"Error getting queued book ids: {e}")
            return []

    def books_awaiting_translation(self, book_id=None):
        """The set of book IDs with new chapters still in the queue, claimed
        ones included. Retranslations (rows with a reason) don't count: the
        reader already has those chapters."""
        sql = ("SELECT DISTINCT book_id FROM queue "
               "WHERE (retranslation_reason IS NULL OR retranslation_reason = '')")
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(sql + (" AND book_id = ?" if book_id is not None else ""),
                               (book_id,) if book_id is not None else ())
                return {row[0] for row in cursor.fetchall()}
        except Exception as e:
            self.logger.error(f"Error getting books awaiting translation: {e}")
            return set()

    def get_next_queued_book_ids(self):
        """Distinct book IDs with claimable items, in queue order.

        Ordered by each book's earliest queued position, so a worker asked for
        "whatever is next" picks the book the flat queue would have served
        next. Excludes books already owned by another worker.

        Returns:
            list[int]: Book IDs, earliest-queued first.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT q.book_id FROM queue q "
                    "WHERE (q.status IS NULL OR q.status = 'queued') "
                    "AND NOT EXISTS (SELECT 1 FROM queue running WHERE running.book_id = q.book_id "
                    "AND running.status = 'processing') "
                    "GROUP BY q.book_id ORDER BY MIN(q.position) ASC")
                rows = cursor.fetchall()
            return [row[0] for row in rows]
        except Exception as e:
            self.logger.error(f"Error getting next queued book ids: {e}")
            return []

    def clear_queue(self, book_id=None):
        """
        Clear the queue (all items or for specific book).

        Args:
            book_id: Optional book ID to clear queue for specific book only

        Returns:
            int: Number of items removed

        Raises:
            Exception: re-raises any database error so callers can surface it
            (the API turns this into a 500 instead of falsely reporting success).
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                if book_id:
                    # Clear queue for specific book. Leave the remaining items'
                    # positions untouched — gaps are fine (same as remove_from_queue),
                    # and a sequential 0..n reassignment would collide with the
                    # UNIQUE constraint on queue.position mid-loop, raising a
                    # duplicate-key error that rolls back the DELETE.
                    cursor.execute('DELETE FROM queue WHERE book_id = ?', (book_id,))
                    count = cursor.rowcount
                else:
                    # Clear entire queue
                    cursor.execute('DELETE FROM queue')
                    count = cursor.rowcount

            self.logger.info(f"Cleared {count} items from queue" + (f" for book_id {book_id}" if book_id else ""))
            return count

        except Exception as e:
            self.logger.error(f"Error clearing queue: {e}")
            raise

    def get_queue_count(self, book_id=None):
        """
        Get count of items in queue.

        Args:
            book_id: Optional book ID to count for specific book

        Returns:
            int: Number of items in queue
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                if book_id:
                    cursor.execute(
                        "SELECT COUNT(*) FROM queue WHERE book_id = ? "
                        "AND (status IS NULL OR status = 'queued')",
                        (book_id,))
                else:
                    cursor.execute(
                        "SELECT COUNT(*) FROM queue "
                        "WHERE status IS NULL OR status = 'queued'")

                count = cursor.fetchone()[0]

            return count

        except Exception as e:
            self.logger.error(f"Error getting queue count: {e}")
            return 0

    def check_duplicate_in_queue(self, book_id, chapter_number):
        """
        Check if a chapter is already in the queue.

        Args:
            book_id: Book ID
            chapter_number: Chapter number

        Returns:
            bool: True if duplicate exists
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                cursor.execute('SELECT id FROM queue WHERE book_id = ? AND chapter_number = ?',
                              (book_id, chapter_number))

                result = cursor.fetchone()

            return result is not None

        except Exception as e:
            self.logger.error(f"Error checking duplicate in queue: {e}")
            return False
