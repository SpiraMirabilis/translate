import json
import re
import datetime
import hashlib
import uuid
from contextlib import nullcontext
from db.editorial import operation
from db.results import ChapterSummary, FullChapter
import traceback
from modules import apply_source_ingest, fire_new_chapter_saved


class ChapterConflict(RuntimeError):
    """The destination changed after the caller inspected it."""


_UNCHECKED = object()


class ChaptersRepo:
    """Chapter storage, retrieval, search/replace, and renumbering."""

    @staticmethod
    def _published_filter(prefix=""):
        """SQL predicate (+ its parameter) selecting publicly-visible chapters:
        published_at set and not in the future. NULL = draft, future =
        scheduled — both invisible until their time comes, no cron needed."""
        return (f"{prefix}published_at IS NOT NULL AND {prefix}published_at <= ?",
                datetime.datetime.now().isoformat())

    # Chapter management section
    def save_chapter(self, book_id, chapter_number, title, untranslated_content, translated_content,
                    summary=None, translation_model=None, publish=None, *,
                    expected=_UNCHECKED, before_commit=None, return_version=False, change_label="Chapter save"):
        """
        Save a chapter to the database.

        Args:
            book_id: Book ID
            chapter_number: Chapter number
            title: Chapter title
            untranslated_content: Original untranslated text (list of lines)
            translated_content: Translated text (list of lines)
            summary: Chapter summary (optional)
            translation_model: Model used for translation (optional)
            return_version: Return (chapter ID, committed translation_date) for editors.
            expected: Previous get_chapter result, or None to require an empty slot.
            before_commit: Optional database-only work sharing the chapter cursor.
            publish: Publish state for NEWLY created chapters — True publishes
                immediately, False saves a draft, None (default) publishes
                unless the book is an original work (drafts by default).
                Only the opt-in continuity hold can withdraw an existing chapter.

        Returns:
            int: Chapter ID if successful, None otherwise
        """
        try:
            # Get book info to make sure it exists
            book = self.get_book(book_id=book_id)
            if not book:
                self.logger.error(f"Book with ID {book_id} not found")
                return None

            # Per-book module source transforms (trad→simp, novel543 boilerplate strip, …)
            untranslated_content = apply_source_ingest(book, untranslated_content,
                                                       self.config, self.logger, db=self,
                                                       chapter_number=chapter_number)

            # Take the chapter heading off the top of the source when the
            # translation has none, so the two line up; it is kept in
            # chapters.source_heading (see source_heading.py).
            source_heading = None
            if isinstance(untranslated_content, list):
                from source_heading import split_source_heading
                tr_lines = (translated_content if isinstance(translated_content, list)
                            else str(translated_content or "").split("\n"))
                with self._conn() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT source_heading FROM chapters "
                                   "WHERE book_id = ? AND chapter_number = ?",
                                   (book_id, chapter_number))
                    row = cursor.fetchone()
                untranslated_content, source_heading = split_source_heading(
                    untranslated_content, tr_lines, title,
                    known_heading=row[0] if row else None)

            # Serialize content if it's a list
            if isinstance(untranslated_content, list):
                untranslated_text = json.dumps(untranslated_content, ensure_ascii=False)
            else:
                untranslated_text = untranslated_content

            if isinstance(translated_content, list):
                translated_text = json.dumps(translated_content, ensure_ascii=False)
            else:
                translated_text = translated_content
            
            hold = False
            if change_label in ("Translation", "Import"):
                from db.continuity import should_hold
                hold = should_hold(self, book_id, chapter_number, untranslated_content, translated_content)
                if hold:
                    publish = False

            # Current timestamp
            timestamp = datetime.datetime.now().isoformat()
            
            # Get current translation model if not specified
            if translation_model is None:
                translation_model = self.config.translation_model
                
            # Post-commit side effects (cache invalidation, illustration links,
            # footnote re-render) stay OUTSIDE this scope: they must only run
            # once the chapter row is durably committed.
            with self._conn() as conn:
                cursor = conn.cursor()

                lock = ""
                if self.backend.name == "sqlite":
                    cursor.execute("BEGIN IMMEDIATE")
                else:
                    lock = " FOR UPDATE"
                cursor.execute("SELECT id, translation_date FROM chapters "
                               "WHERE book_id = ? AND chapter_number = ?" + lock,
                               (book_id, chapter_number))
                existing = cursor.fetchone()
                if expected is not _UNCHECKED:
                    prior = (expected["id"], expected["translation_date"]) if expected else None
                    if (tuple(existing) if existing else None) != prior:
                        raise ChapterConflict(f"Chapter {chapter_number} changed or is already occupied.")

                withdraw = hold and existing and self._withdraws_live(cursor, book_id, [(chapter_number, None)])
                with operation(self, cursor, change_label):
                    if existing:
                        # Update existing chapter
                        chapter_id = existing[0]

                        cursor.execute('''
                        UPDATE chapters
                        SET title = ?, untranslated_content = ?, translated_content = ?,
                            summary = ?, translation_date = ?, translation_model = ?,
                            source_heading = COALESCE(?, source_heading)
                        WHERE id = ?
                        ''', (title, untranslated_text, translated_text, summary, timestamp,
                            translation_model, source_heading, chapter_id))

                        # Update book modified date
                        cursor.execute('''
                        UPDATE books
                        SET modified_date = ?
                        WHERE id = ?
                        ''', (timestamp, book_id))

                        self.logger.info(f"Updated chapter {chapter_number} for book ID {book_id}")
                    else:
                        # Insert new chapter. Publish state is decided only here —
                        # updates (retranslation, editor saves) never change it.
                        if publish is None:
                            publish = not book.get("is_original", False)
                        published_at = timestamp if publish else None
                        cursor.execute('''
                        INSERT INTO chapters
                        (book_id, chapter_number, title, untranslated_content, translated_content,
                        summary, translation_date, translation_model, published_at, source_heading)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ''', (book_id, chapter_number, title, untranslated_text, translated_text,
                            summary, timestamp, translation_model, published_at, source_heading))

                        chapter_id = cursor.lastrowid

                        # Update book modified date
                        cursor.execute('''
                        UPDATE books
                        SET modified_date = ?
                        WHERE id = ?
                        ''', (timestamp, book_id))

                        self.logger.info(f"Added chapter {chapter_number} to book ID {book_id}")

                    if hold:
                        cursor.execute("UPDATE chapters SET published_at=NULL WHERE id=?", (chapter_id,))
                    if before_commit:
                        before_commit(cursor)

            self.invalidate_epub_cache(book_id, purge=bool(withdraw), cdn=None)
            # Invalidate both published neighbors and the chapter list/feed.
            self.enqueue_chapter_purge(book_id, chapter_number)

            # Link any illustration rows referenced by this chapter's content
            # (markers in the saved source array) to this chapter_id.
            try:
                from illustrations import markers_in
                if isinstance(untranslated_content, list):
                    src_lines = untranslated_content
                elif isinstance(untranslated_content, str):
                    src_lines = untranslated_content.split('\n')
                else:
                    src_lines = []
                marker_ids = markers_in(src_lines)
                if marker_ids:
                    self.link_illustrations_to_chapter(book_id, chapter_id, marker_ids)
            except Exception as e:
                self.logger.error(f"Illustration linkage skipped for chapter {chapter_number}: {e}")

            # Re-apply persisted footnotes onto the freshly-saved content. A brand-new
            # chapter has no footnote rows, so this is a no-op for initial translation;
            # on retranslation (or any re-save) it re-anchors them and flags orphans.
            try:
                if self.get_chapter_footnotes(chapter_id):
                    self.rerender_chapter_footnotes(chapter_id)
            except Exception as e:
                self.logger.error(f"Footnote reapply skipped for chapter {chapter_number}: {e}")

            # Refresh this chapter's entity index (the reader's "Terms this
            # chapter" panel). Runs on every save, not just the first: a
            # retranslation or an editor rewrite changes which terms are in the
            # text. Entity records are written before save_chapter, so terms
            # first seen in this chapter are already indexable here.
            try:
                self.index_chapter_entities(chapter_id, book_id, untranslated_content)
            except Exception as e:
                self.logger.error(f"Entity index skipped for chapter {chapter_number}: {e}")

            # New-chapter module events (e.g. footnote_scan's background
            # candidate collection). First inserts only — re-saves and
            # retranslations never re-fire.
            try:
                if not existing:
                    if isinstance(untranslated_content, list):
                        source_lines = untranslated_content
                    elif isinstance(untranslated_content, str):
                        source_lines = untranslated_content.split('\n')
                    else:
                        source_lines = []
                    fire_new_chapter_saved(book, self.config, self.logger, db=self,
                                           chapter_number=chapter_number,
                                           source_lines=source_lines)
            except Exception as e:
                self.logger.error(f"New-chapter module events skipped for chapter {chapter_number}: {e}")

            return (chapter_id, timestamp) if return_version else chapter_id

        except ChapterConflict:
            raise
        except Exception as e:
            if before_commit:
                raise
            self.logger.error(f"Error saving chapter: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return None

    def get_chapter(self, chapter_id=None, book_id=None, chapter_number=None, published_only=False) -> FullChapter | None:
        """
        Get chapter data from the database.

        Args:
            chapter_id: Chapter ID (optional if book_id and chapter_number are provided)
            book_id: Book ID (required if chapter_id is not provided)
            chapter_number: Chapter number (required if chapter_id is not provided)
            published_only: Only return the chapter if it's publicly visible
                (published_at set and not in the future) — the public API gate

        Returns:
            dict: Chapter data dictionary or None if not found
        """
        if not chapter_id and (not book_id or not chapter_number):
            self.logger.error("Either chapter_id or both book_id and chapter_number must be provided")
            return None

        try:
            pub_clause, pub_param = self._published_filter("c.")
            gate = f" AND {pub_clause}" if published_only else ""
            gate_params = (pub_param,) if published_only else ()
            with self._conn() as conn:
                cursor = conn.cursor()

                if chapter_id:
                    cursor.execute(f'''
                SELECT c.id, c.book_id, c.chapter_number, c.title, c.untranslated_content,
                    c.translated_content, c.summary, c.translation_date, c.translation_model,
                    b.title as book_title, c.is_proofread, c.published_at
                FROM chapters c
                JOIN books b ON c.book_id = b.id
                WHERE c.id = ?{gate}
                ''', (chapter_id,) + gate_params)
                else:
                    cursor.execute(f'''
                SELECT c.id, c.book_id, c.chapter_number, c.title, c.untranslated_content,
                    c.translated_content, c.summary, c.translation_date, c.translation_model,
                    b.title as book_title, c.is_proofread, c.published_at
                FROM chapters c
                JOIN books b ON c.book_id = b.id
                WHERE c.book_id = ? AND c.chapter_number = ?{gate}
                ''', (book_id, chapter_number) + gate_params)

                row = cursor.fetchone()
            
            if not row:
                return None
                
            # Deserialize JSON content
            try:
                untranslated_content = json.loads(row[4])
            except json.JSONDecodeError:
                untranslated_content = row[4].split('\n')
                
            try:
                translated_content = json.loads(row[5])
            except json.JSONDecodeError:
                translated_content = row[5].split('\n')
                
            chapter_data = {
                "id": row[0],
                "book_id": row[1],
                "chapter": row[2],
                "title": row[3],
                "untranslated": untranslated_content,
                "content": translated_content,
                "summary": row[6],
                "translation_date": row[7],
                "model": row[8],
                "book_title": row[9],
                "is_proofread": row[10],
                "published_at": row[11],
            }

            return chapter_data
            
        except Exception as e:
            self.logger.error(f"Error retrieving chapter data: {e}")
            if self.strict_writes:
                raise
            return None

    def get_chapters_bulk(self, book_id, chapter_numbers=None, include_untranslated=False,
                          published_only=False):
        """
        Fetch many chapters in one query (replaces per-chapter get_chapter loops
        in book export, EPUB generation and WordPress publishing).

        Args:
            book_id: Book ID
            chapter_numbers: Iterable of chapter numbers, or None for all chapters
            include_untranslated: Also decode + include the source text
            published_only: Only publicly-visible chapters (public API / EPUB gate)

        Returns:
            list: Chapter dicts shaped like get_chapter() (minus "untranslated"
                  unless requested), ordered by chapter_number. A row whose JSON
                  content is corrupt falls back to newline-splitting like
                  get_chapter(); a row that fails entirely is skipped, not fatal.
        """
        try:
            pub_clause, pub_param = self._published_filter("c.")
            gate = f" AND {pub_clause}" if published_only else ""
            gate_params = [pub_param] if published_only else []
            with self._conn() as conn:
                cursor = conn.cursor()

                src_col = ", c.untranslated_content" if include_untranslated else ""
                base = f'''
            SELECT c.id, c.book_id, c.chapter_number, c.title,
                c.translated_content, c.summary, c.translation_date,
                c.translation_model, b.title as book_title, c.is_proofread,
                c.published_at{src_col}
            FROM chapters c
            JOIN books b ON c.book_id = b.id
            WHERE c.book_id = ?{gate}'''

                rows = []
                if chapter_numbers is None:
                    cursor.execute(base + " ORDER BY c.chapter_number", [book_id] + gate_params)
                    rows = cursor.fetchall()
                else:
                    nums = list(chapter_numbers)
                    # Chunk the IN list to stay well under parameter limits
                    for i in range(0, len(nums), 500):
                        chunk = nums[i:i + 500]
                        placeholders = ",".join("?" * len(chunk))
                        cursor.execute(
                            base + f" AND c.chapter_number IN ({placeholders})"
                            " ORDER BY c.chapter_number",
                            [book_id] + gate_params + chunk)
                        rows.extend(cursor.fetchall())

            def _decode(raw):
                try:
                    return json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    return raw.split('\n') if isinstance(raw, str) else []

            result = []
            for row in rows:
                try:
                    chapter = {
                        "id": row[0],
                        "book_id": row[1],
                        "chapter": row[2],
                        "title": row[3],
                        "content": _decode(row[4]),
                        "summary": row[5],
                        "translation_date": row[6],
                        "model": row[7],
                        "book_title": row[8],
                        "is_proofread": row[9],
                        "published_at": row[10],
                    }
                    if include_untranslated:
                        chapter["untranslated"] = _decode(row[11])
                    result.append(chapter)
                except Exception as e:
                    self.logger.error(f"Skipping corrupt chapter row in bulk fetch: {e}")
            if chapter_numbers is not None:
                result.sort(key=lambda c: c["chapter"])
            return result

        except Exception as e:
            self.logger.error(f"Error bulk-fetching chapters: {e}")
            if self.strict_writes:
                raise
            return []

    def list_chapters(self, book_id, limit=None, offset=0, published_only=False) -> list[ChapterSummary]:
        """
        List chapters for a specific book (all of them unless limit is given).

        Args:
            book_id: Book ID
            limit: Optional max rows to return (None = all, legacy behavior)
            offset: Rows to skip when limit is given
            published_only: Only publicly-visible chapters (public API gate)

        Returns:
            list: List of chapter metadata dictionaries
        """
        try:
            # Verify book exists
            book = self.get_book(book_id=book_id)
            if not book:
                self.logger.warning(f"Book with ID {book_id} not found")
                return []
            pub_clause, pub_param = self._published_filter()
            with self._conn() as conn:
                cursor = conn.cursor()

                query = f'''
            SELECT id, chapter_number, title, translation_date, translation_model, is_proofread,
                published_at
            FROM chapters
            WHERE book_id = ?{f" AND {pub_clause}" if published_only else ""}
            ORDER BY chapter_number
            '''
                params = [book_id] + ([pub_param] if published_only else [])
                if limit is not None:
                    query += ' LIMIT ? OFFSET ?'
                    params.extend([int(limit), int(offset)])

                cursor.execute(query, params)

                rows = cursor.fetchall()

            result = []
            for row in rows:
                chapter_id, chapter_number, title, translation_date, model, is_proofread, published_at = row
                result.append({
                    "id": chapter_id,
                    "chapter": chapter_number,
                    "title": title,
                    "translation_date": translation_date,
                    "model": model,
                    "is_proofread": is_proofread,
                    "published_at": published_at,
                })

            return result

        except Exception as e:
            self.logger.error(f"Error listing chapters: {e}")
            if self.strict_writes:
                raise
            return []

    def list_chapter_titles(self, book_id, limit=None, offset=0, published_only=False, include_ids=False):
        """Lightweight (chapter, title) list for public book pages and API.

        Avoids the redundant get_book() check and selects only columns present
        in idx_chapters_book_num_pub_title so SQLite answers purely from the
        covering index without touching prose pages."""
        try:
            pub_clause, pub_param = self._published_filter()
            with self._conn() as conn:
                cursor = conn.cursor()
                query = f'''
            SELECT chapter_number, title, id
            FROM chapters
            WHERE book_id = ?{f" AND {pub_clause}" if published_only else ""}
            ORDER BY chapter_number
            '''
                params = [book_id] + ([pub_param] if published_only else [])
                if limit is not None:
                    query += ' LIMIT ? OFFSET ?'
                    params.extend([int(limit), int(offset)])
                cursor.execute(query, params)
                rows = cursor.fetchall()
            return [dict(chapter=num, title=title, **({"id": cid} if include_ids else {}))
                    for num, title, cid in rows]
        except Exception as e:
            self.logger.error(f"Error listing chapter titles: {e}")
            return []

    def get_adjacent_chapters(self, book_id, chapter_number, published_only=False):
        """Return (prev_ch, next_ch) metadata dicts around ``chapter_number``.

        Each side is ``{"chapter": int, "title": str | None}`` or ``None`` at
        the book's boundary. Uses two single-row indexed lookups instead of
        scanning every chapter of a multi-thousand-chapter book.
        """
        try:
            pub_clause, pub_param = self._published_filter()
            extra = f" AND {pub_clause}" if published_only else ""
            params = [book_id, chapter_number] + ([pub_param] if published_only else [])
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f'''
                    SELECT chapter_number, title
                    FROM chapters
                    WHERE book_id = ? AND chapter_number < ?{extra}
                    ORDER BY chapter_number DESC
                    LIMIT 1
                    ''',
                    params,
                )
                prev_row = cursor.fetchone()
                cursor.execute(
                    f'''
                    SELECT chapter_number, title
                    FROM chapters
                    WHERE book_id = ? AND chapter_number > ?{extra}
                    ORDER BY chapter_number ASC
                    LIMIT 1
                    ''',
                    params,
                )
                next_row = cursor.fetchone()
            prev_ch = {"chapter": prev_row[0], "title": prev_row[1]} if prev_row else None
            next_ch = {"chapter": next_row[0], "title": next_row[1]} if next_row else None
            return prev_ch, next_ch
        except Exception as e:
            self.logger.error(f"Error fetching adjacent chapters: {e}")
            return None, None

    def get_recent_chapter_summaries(self, book_id, before_chapter, limit=3):
        """Return up to ``limit`` most recent non-empty chapter summaries strictly
        before ``before_chapter``, ordered chronologically ascending.

        Used to inject immediate continuity context into the translation prompt
        so models do not need an MCP round-trip just to read the preceding 2-3
        chapters' summaries. Strictly ``chapter_number < before_chapter`` so
        retranslating an earlier chapter never leaks future events.
        """
        if (not book_id or isinstance(before_chapter, bool)
                or not isinstance(before_chapter, int) or before_chapter <= 1
                or not limit or limit <= 0):
            return []
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute('''
                SELECT chapter_number, title, summary
                FROM chapters
                WHERE book_id = ?
                  AND chapter_number >= 1
                  AND chapter_number < ?
                  AND summary IS NOT NULL
                  AND TRIM(summary) != ''
                ORDER BY chapter_number DESC
                LIMIT ?
                ''', (book_id, before_chapter, int(limit)))
                rows = cursor.fetchall()
            rows.reverse()
            return [
                {
                    "chapter": row[0],
                    "title": row[1],
                    "summary": row[2].strip(),
                }
                for row in rows
            ]
        except Exception as e:
            self.logger.error(f"Error fetching recent chapter summaries: {e}")
            return []

    def list_recent_translated_chapters(self, limit=50, book_id=None,
                                        chapter_min=None, chapter_max=None):
        """Return recently translated chapters from public books, joined with book info.

        Ordered by translation_date DESC. If book_id is given, restricted to that book
        (is_public gate still enforced). chapter_min/chapter_max bound chapter_number
        (inclusive) for windowed feeds. translation_date is ISO 8601, so lexicographic
        DESC matches chronological DESC.
        """
        try:
            pub_clause, pub_param = self._published_filter("c.")
            # Site-wide, MySQL's planner drives from `books` (tiny), gathers
            # every public chapter into a temp table and filesorts ~30k rows to
            # keep `limit` — 5.7s per /feed.rss hit. STRAIGHT_JOIN makes it
            # walk idx_chapters_translation_date DESC and stop early (5ms).
            # A per-book query already plans well off the book_id indexes.
            join = ('STRAIGHT_JOIN' if book_id is None and self.backend.name == 'mysql'
                    else 'JOIN')
            with self._conn() as conn:
                cursor = conn.cursor()
                sql = f'''
                SELECT c.id, c.book_id, c.chapter_number, c.title, c.summary,
                       c.translation_date, b.title AS book_title, b.author AS book_author,
                       b.nu_title AS book_nu_title
                FROM chapters c
                {join} books b ON c.book_id = b.id
                WHERE b.is_public = 1
                  AND c.translation_date IS NOT NULL
                  AND {pub_clause}
            '''
                params = [pub_param]
                if book_id is not None:
                    sql += ' AND c.book_id = ?'
                    params.append(book_id)
                if chapter_min is not None:
                    sql += ' AND c.chapter_number >= ?'
                    params.append(chapter_min)
                if chapter_max is not None:
                    sql += ' AND c.chapter_number <= ?'
                    params.append(chapter_max)
                sql += ' ORDER BY c.translation_date DESC LIMIT ?'
                params.append(limit)
                cursor.execute(sql, tuple(params))
                rows = cursor.fetchall()
            return [
                {
                    "id": row[0],
                    "book_id": row[1],
                    "chapter": row[2],
                    "title": row[3],
                    "summary": row[4],
                    "translation_date": row[5],
                    "book_title": row[6],
                    "book_author": row[7],
                    "book_nu_title": row[8],
                }
                for row in rows
            ]
        except Exception as e:
            self.logger.error(f"Error listing recent translated chapters: {e}")
            return []

    # Caps to prevent runaway memory use on common-substring queries.
    # match_count stays accurate; only the stored matches list is bounded.
    SEARCH_MAX_MATCHES_PER_CHAPTER = 200

    SEARCH_MAX_TOTAL_MATCHES = 2000

    SEARCH_MAX_TEXT_LEN = 500

    def search_book_chapters(self, book_id, query, scope='both', is_regex=False,
                             published_only=False, max_chapter=None):
        """Search all chapters of a book for a query string.

        Args:
            book_id: Book ID
            query: Search string or regex pattern
            scope: 'translated', 'untranslated', or 'both'
            is_regex: Whether query is a regex pattern
            published_only: Only search publicly-visible chapters (public API gate)
            max_chapter: Optional inclusive boundary for translation research

        Returns:
            list of dicts with chapter_number, title, match_count, matches.
            match_count is the true count; matches may be truncated to bound
            response size (truncated=True is set on the chapter dict in that case).
        """
        try:
            pub_clause, pub_param = self._published_filter()
            gate = f" AND {pub_clause}" if published_only else ""
            gate_params = (pub_param,) if published_only else ()
            if max_chapter is not None:
                gate += " AND chapter_number >= 1 AND chapter_number <= ?"
                gate_params += (max_chapter,)
            source = "NULL" if scope == "translated" else "untranslated_content"
            target = "NULL" if scope == "untranslated" else "translated_content"
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(f'''
                SELECT chapter_number, title, {source}, {target}
                FROM chapters WHERE book_id = ?{gate} ORDER BY chapter_number
            ''', (book_id,) + gate_params)
                rows = cursor.fetchall()

            if not query:
                return []
            # Match against the original string. Lowercasing can change its length.
            pattern = re.compile(query if is_regex else re.escape(query), re.IGNORECASE)

            per_ch_cap = self.SEARCH_MAX_MATCHES_PER_CHAPTER
            total_cap = self.SEARCH_MAX_TOTAL_MATCHES
            text_cap = self.SEARCH_MAX_TEXT_LEN

            results = []
            total_collected = 0

            def _clip(line):
                if len(line) <= text_cap:
                    return line
                return line[:text_cap] + '…'

            for chapter_number, title, raw_untrans, raw_trans in rows:
                try:
                    untrans_lines = json.loads(raw_untrans) if raw_untrans else []
                except (json.JSONDecodeError, TypeError):
                    untrans_lines = raw_untrans.split('\n') if raw_untrans else []
                try:
                    trans_lines = json.loads(raw_trans) if raw_trans else []
                except (json.JSONDecodeError, TypeError):
                    trans_lines = raw_trans.split('\n') if raw_trans else []

                matches = []
                ch_match_count = 0

                def add_match(line_idx, col, length, field, line):
                    nonlocal ch_match_count, total_collected
                    ch_match_count += 1
                    if len(matches) >= per_ch_cap or total_collected >= total_cap:
                        return
                    matches.append({
                        'line': line_idx, 'col': col,
                        'length': length, 'field': field,
                        'text': _clip(line),
                    })
                    total_collected += 1

                for field, lines in (('untranslated', untrans_lines), ('translated', trans_lines)):
                    if scope in (field, 'both'):
                        for line_idx, line in enumerate(lines):
                            for m in pattern.finditer(line):
                                add_match(line_idx, m.start(), m.end() - m.start(), field, line)

                if ch_match_count > 0:
                    entry = {
                        'chapter_number': chapter_number,
                        'title': title or f'Chapter {chapter_number}',
                        'match_count': ch_match_count,
                        'matches': matches,
                    }
                    if len(matches) < ch_match_count:
                        entry['truncated'] = True
                    results.append(entry)

            return results
        except Exception as e:
            self.logger.error(f"Error searching chapters: {e}")
            return []

    # One level of undo per book, bounded because a snapshot can hold a whole book.
    _REPLACE_UNDO_MAX = 3

    def _replace_rows(self, cursor, book_id, chapter_numbers, *, lock):
        sql = ("SELECT id, chapter_number, translated_content, title, translation_date "
               "FROM chapters WHERE book_id = ?")
        suffix = " ORDER BY chapter_number"
        if lock and self.backend.name != "sqlite":
            suffix += " FOR UPDATE"
        if chapter_numbers is None:
            cursor.execute(sql + suffix, (book_id,))
            yield from cursor.fetchall()
            return

        numbers = sorted(set(chapter_numbers))
        for i in range(0, len(numbers), 500):
            chunk = numbers[i:i + 500]
            placeholders = ','.join('?' * len(chunk))
            cursor.execute(sql + f" AND chapter_number IN ({placeholders})" + suffix,
                           [book_id, *chunk])
            yield from cursor.fetchall()

    @staticmethod
    def _replace_digest(*values):
        return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).digest()

    def replace_in_chapters(self, book_id, query, replacement, chapter_numbers=None,
                            is_regex=False, include_titles=True, *, preview=False, plan_id=None,
                            max_samples=0):
        """Count or apply the same edits, including title-only hits and uncapped totals."""
        empty = {'affected_chapters': 0, 'total_replacements': 0,
                 'title_replacements': 0, 'can_undo': False}
        if not query:
            return empty
        try:
            pattern = re.compile(query if is_regex else re.escape(query), re.IGNORECASE)
            repl = replacement if is_regex else lambda _: replacement
            plan = hashlib.sha256(self._replace_digest(book_id, query, replacement,
                                                       is_regex, include_titles))
            snapshots = {}
            samples, details = [], []
            total = title_total = 0
            with self._replace_undo_lock:
                with self._conn() as conn:
                    cursor = conn.cursor()
                    stamp = datetime.datetime.now().isoformat()
                    token = uuid.uuid4().hex
                    if self.backend.name == "sqlite":
                        cursor.execute("BEGIN" if preview else "BEGIN IMMEDIATE")
                    with (nullcontext() if preview else operation(self, cursor, "Replace " + query[:60], token)):
                        for row in self._replace_rows(cursor, book_id, chapter_numbers, lock=not preview):
                            ch_id, num, raw, title, version = row
                            try:
                                lines = json.loads(raw) if raw else []
                            except (json.JSONDecodeError, TypeError):
                                lines = raw.split('\n')
                            new_lines = []
                            count = 0
                            for i, line in enumerate(lines):
                                new_line, n = pattern.subn(repl, line)
                                if n and len(samples) < max_samples:
                                    samples.append(dict(chapter=num, line=i, before=line, after=new_line))
                                new_lines.append(new_line)
                                count += n
                            new_title, hits = pattern.subn(repl, title) if include_titles else (title, 0)
                            if not count and not hits:
                                continue
                            plan.update(self._replace_digest(ch_id, num, raw, title, version))
                            total += count
                            title_total += hits
                            if preview:
                                if max_samples:
                                    if hits and len(samples) < max_samples:
                                        samples.append(dict(chapter=num, line="title", before=title, after=new_title))
                                    cursor.execute(
                                        "SELECT anchor, occurrence FROM footnotes WHERE chapter_id=? AND is_source=0",
                                        (ch_id,))
                                    notes = cursor.fetchall()
                                    prose = "\n".join(new_lines)
                                    details.append(dict(
                                        chapter=num, replacements=count, title_replacements=hits,
                                        title_change=[title, new_title] if hits else None,
                                        orphan_risk=[anchor for anchor, occurrence in notes
                                                     if prose.count(anchor) < occurrence]))
                                snapshots[num] = None
                                continue
                            body = json.dumps(new_lines, ensure_ascii=False) if count else raw
                            snapshots[num] = (raw, title, self._replace_digest(ch_id, num, body, new_title, stamp))
                            cursor.execute("UPDATE chapters SET translated_content = ?, title = ?, "
                                           "translation_date = ? WHERE id = ?", (body, new_title, stamp, ch_id))

                        # A mismatch rolls back all rows, even if the last hit changed.
                        if plan_id is not None and plan_id != plan.hexdigest():
                            raise ChapterConflict("Chapters changed. Preview the replacement again.")

                result = {'affected_chapters': len(snapshots), 'total_replacements': total,
                          'title_replacements': title_total, 'can_undo': False}
                if preview:
                    if max_samples:
                        result.update(chapters=details, samples=samples)
                    return dict(result, plan_id=plan.hexdigest())
                if snapshots:
                    self._replace_undo.pop(book_id, None)
                    self._replace_undo[book_id] = (token, snapshots)
                    while len(self._replace_undo) > self._REPLACE_UNDO_MAX:
                        del self._replace_undo[next(iter(self._replace_undo))]
                    result.update(operation_id=token, can_undo=True)
            if snapshots:
                self.invalidate_epub_cache(book_id)
            return result
        except Exception as e:
            if self.strict_writes or isinstance(e, ChapterConflict):
                raise
            self.logger.error(f"Error replacing in chapters: {e}\n{traceback.format_exc()}")
            return empty

    def undo_replace(self, book_id, operation_id=None):
        """Restore the entire operation only if all its edited rows are unchanged."""
        try:
            with self._replace_undo_lock:
                undo = self._replace_undo.get(book_id)
                if not undo:
                    return None
                token, snapshots = undo
                if operation_id is not None and token != operation_id:
                    raise ChapterConflict("A newer replacement has superseded this undo.")
                with self._conn() as conn:
                    cursor = conn.cursor()
                    stamp = datetime.datetime.now().isoformat()
                    restored = 0
                    if self.backend.name == "sqlite":
                        cursor.execute("BEGIN IMMEDIATE")
                    with operation(self, cursor, "Undo replacement"):
                        for row in self._replace_rows(cursor, book_id, snapshots, lock=True):
                            ch_id, num = row[:2]
                            raw, title, expected = snapshots[num]
                            if self._replace_digest(*row) != expected:
                                raise ChapterConflict(f"Chapter {num} has changed. Undo cancelled.")
                            cursor.execute("UPDATE chapters SET translated_content = ?, title = ?, "
                                           "translation_date = ? WHERE id = ?", (raw, title, stamp, ch_id))
                            restored += 1
                        if restored != len(snapshots):
                            raise ChapterConflict("A chapter was removed or moved. Undo cancelled.")
                del self._replace_undo[book_id]
            self.invalidate_epub_cache(book_id)
            return {'restored_chapters': restored}
        except Exception as e:
            if self.strict_writes or isinstance(e, ChapterConflict):
                raise
            self.logger.error(f"Error undoing replace: {e}")
            return None

    def has_replace_undo(self, book_id):
        with self._replace_undo_lock:
            return book_id in self._replace_undo

    def delete_chapter(self, chapter_id=None, book_id=None, chapter_number=None):
        """
        Delete a chapter from the database.
        
        Args:
            chapter_id: Chapter ID (optional if book_id and chapter_number are provided)
            book_id: Book ID (required if chapter_id is not provided)
            chapter_number: Chapter number (required if chapter_id is not provided)
            
        Returns:
            bool: True if successful, False otherwise
        """
        if not chapter_id and (not book_id or chapter_number is None):
            self.logger.error("Either chapter_id or both book_id and chapter_number must be provided")
            return False
            
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                # Enable FK constraints so the footnotes ON DELETE CASCADE
                # actually fires on SQLite (off by default per connection;
                # delete_book already does this — without it every chapter
                # delete orphaned its footnotes rows).
                self.backend.enable_foreign_keys(conn)

                # Get chapter details first (for logging)
                if chapter_id:
                    cursor.execute('''
                SELECT book_id, chapter_number, title FROM chapters WHERE id = ?
                ''', (chapter_id,))
                else:
                    cursor.execute('''
                SELECT id, title FROM chapters WHERE book_id = ? AND chapter_number = ?
                ''', (book_id, chapter_number))
                    
                chapter = cursor.fetchone()
                
                if not chapter:
                    self.logger.warning("Chapter not found")
                    return False
                    
                # Delete the chapter
                if chapter_id:
                    cursor.execute("DELETE FROM chapters WHERE id = ?", (chapter_id,))
                else:
                    cursor.execute('''
                DELETE FROM chapters WHERE book_id = ? AND chapter_number = ?
                ''', (book_id, chapter_number))
                
                # Update book modified date
                timestamp = datetime.datetime.now().isoformat()
                
                if chapter_id:
                    book_id = chapter[0]
                
                cursor.execute('''
            UPDATE books
            SET modified_date = ?
            WHERE id = ?
            ''', (timestamp, book_id))
            # A removal: a stale ebook would keep handing the chapter out.
            self.invalidate_epub_cache(book_id, purge=True)

            if chapter_id:
                self.logger.info(f"Deleted chapter {chapter[1]}: '{chapter[2]}' from book ID {chapter[0]}")
            else:
                self.logger.info(f"Deleted chapter {chapter_number} (ID: {chapter[0]}): '{chapter[1]}' from book ID {book_id}")

            return True

        except Exception as e:
            self.logger.error(f"Error deleting chapter: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def renumber_chapter(self, book_id, chapter_number, new_chapter_number):
        """
        Move a chapter to a new chapter_number, updating all related tables.

        Returns:
            (True, None) on success, (False, reason) on failure. Reasons:
              - "not_found": source chapter doesn't exist
              - "target_exists": target chapter_number already in use
              - "invalid": new_chapter_number invalid (<1)
        """
        if not isinstance(new_chapter_number, int) or new_chapter_number < 1:
            return False, "invalid"
        if new_chapter_number == chapter_number:
            return True, None

        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id FROM chapters WHERE book_id = ? AND chapter_number = ?",
                    (book_id, chapter_number),
                )
                if not cursor.fetchone():
                    return False, "not_found"

                cursor.execute(
                    "SELECT id FROM chapters WHERE book_id = ? AND chapter_number = ?",
                    (book_id, new_chapter_number),
                )
                if cursor.fetchone():
                    return False, "target_exists"

                cursor.execute(
                    "UPDATE chapters SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                # UNIQUE(book_id, chapter_number): drop any stale orphan row at the free target.
                cursor.execute(
                    "DELETE FROM wp_publish_state WHERE book_id = ? AND chapter_number = ?",
                    (book_id, new_chapter_number),
                )
                cursor.execute(
                    "UPDATE wp_publish_state SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "UPDATE comments SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "UPDATE api_calls SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "UPDATE reader_log SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "UPDATE chapter_revisions SET chapter_number = ? WHERE book_id = ? AND chapter_number = ? "
                    "AND chapter_id = (SELECT id FROM chapters WHERE book_id = ? AND chapter_number = ?)",
                    (new_chapter_number, book_id, chapter_number, book_id, new_chapter_number),
                )
                cursor.execute(
                    "UPDATE polish_jobs SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "DELETE FROM nu_releases WHERE book_id = ? AND chapter_number = ?",
                    (book_id, new_chapter_number),
                )
                cursor.execute(
                    "UPDATE nu_releases SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                # Chapter-stamped glossary history: notes_as_of() rewinds by
                # these stamps, so a stamp left behind reads as a revision
                # made in whatever chapter later takes the old number.
                for table in ("entity_note_revisions", "entity_gender_revisions",
                              "error_reports", "footnote_candidates"):
                    cursor.execute(
                        f"UPDATE {table} SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                        (new_chapter_number, book_id, chapter_number),
                    )
                # PK (book_id, chapter_number): a row already at the target
                # belongs to no chapter (the target is free) and would block
                # the move.
                cursor.execute(
                    "DELETE FROM footnote_scans WHERE book_id = ? AND chapter_number = ?",
                    (book_id, new_chapter_number),
                )
                cursor.execute(
                    "UPDATE footnote_scans SET chapter_number = ? WHERE book_id = ? AND chapter_number = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                cursor.execute(
                    "UPDATE entities SET origin_chapter = ? WHERE book_id = ? AND origin_chapter = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
                # last_chapter is VARCHAR(255) on MySQL; bind strings so strict
                # mode never casts '' to DOUBLE (Error 1292).
                cursor.execute(
                    "UPDATE entities SET last_chapter = ? WHERE book_id = ? AND last_chapter = ?",
                    (str(new_chapter_number), book_id, str(chapter_number)),
                )
                # activity_log uses column name `chapter`, not `chapter_number`
                cursor.execute(
                    "UPDATE activity_log SET chapter = ? WHERE book_id = ? AND chapter = ?",
                    (new_chapter_number, book_id, chapter_number),
                )
        except Exception as e:
            self.logger.error(f"Error renumbering chapter {chapter_number} -> {new_chapter_number}: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False, str(e)
        self.invalidate_epub_cache(book_id)
        self.logger.info(f"Renumbered chapter {chapter_number} -> {new_chapter_number} for book ID {book_id}")
        return True, None

    # ------------------------------------------------------------------
    # Proofread flag (added in B4 for the web layer; additive only)
    # ------------------------------------------------------------------

    def _proofread_timestamp(self, is_proofread):
        """Timestamp to store in chapters.is_proofread — owns the MySQL
        (DATETIME literal) vs SQLite (ISO-8601 Z suffix) format branch."""
        if not is_proofread:
            return None
        fmt = '%Y-%m-%d %H:%M:%S' if self.backend.name == 'mysql' else '%Y-%m-%dT%H:%M:%SZ'
        return datetime.datetime.utcnow().strftime(fmt)

    def set_chapter_proofread(self, book_id, chapter_number, is_proofread):
        """Set (True) or clear (False) a chapter's proofread timestamp.

        Returns the stored timestamp string, or None when clearing.
        Raises LookupError when the chapter doesn't exist.
        """
        now = self._proofread_timestamp(is_proofread)
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE chapters SET is_proofread = ? WHERE book_id = ? AND chapter_number = ?",
                (now, book_id, chapter_number),
            )
            if cursor.rowcount == 0:
                raise LookupError(
                    f"Chapter {chapter_number} not found for book {book_id}")
        return now

    def set_chapters_proofread(self, book_id, chapter_numbers, is_proofread):
        """Bulk variant of set_chapter_proofread (single transaction).

        Chapters that don't exist contribute 0 to the count (no error).
        Returns (updated_count, timestamp_or_None).
        """
        now = self._proofread_timestamp(is_proofread)
        updated = 0
        with self._conn() as conn:
            cursor = conn.cursor()
            for num in chapter_numbers:
                cursor.execute(
                    "UPDATE chapters SET is_proofread = ? WHERE book_id = ? AND chapter_number = ?",
                    (now, book_id, num),
                )
                updated += cursor.rowcount
        return updated, now

    # ------------------------------------------------------------------
    # Publishing (published_at: NULL = draft, future = scheduled, past = live)
    # ------------------------------------------------------------------

    def _post_publish_change(self, book_id, withdrew_live=False):
        """Publish-state changes alter the public artifact set: bump the book's
        modified_date (feeds the ebook version basis) and mark the ebooks
        stale. Publishing more chapters leaves the old ebook servable until
        prewarm rebuilds it; withdrawing a live chapter purges it, because the
        stale copy would keep handing that chapter out."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE books SET modified_date = ? WHERE id = ?",
                           (datetime.datetime.now().isoformat(), book_id))
        self.invalidate_epub_cache(book_id, purge=withdrew_live)

    def _withdraws_live(self, cursor, book_id, schedule):
        """True when applying `schedule` ([(chapter_number, published_at_or_None)])
        takes any currently-live chapter out of public view (back to draft, or
        rescheduled into the future)."""
        pub_clause, now = self._published_filter()
        hidden = [num for num, published_at in schedule
                  if published_at is None or published_at > now]
        for i in range(0, len(hidden), 500):
            batch = hidden[i:i + 500]
            marks = ",".join("?" * len(batch))
            cursor.execute(
                f"SELECT COUNT(*) FROM chapters WHERE book_id = ? "
                f"AND chapter_number IN ({marks}) AND {pub_clause}",
                (book_id, *batch, now))
            if cursor.fetchone()[0]:
                return True
        return False

    def set_chapter_published(self, book_id, chapter_number, published_at):
        """Set (ISO timestamp — now or scheduled) or clear (None = back to
        draft) a chapter's publish time. Returns the stored value.
        Raises LookupError when the chapter doesn't exist."""
        with self._conn() as conn:
            cursor = conn.cursor()
            withdrew = self._withdraws_live(cursor, book_id, [(chapter_number, published_at)])
            cursor.execute(
                "UPDATE chapters SET published_at = ? WHERE book_id = ? AND chapter_number = ?",
                (published_at, book_id, chapter_number),
            )
            if cursor.rowcount == 0:
                raise LookupError(
                    f"Chapter {chapter_number} not found for book {book_id}")
        self._post_publish_change(book_id, withdrew_live=withdrew)
        return published_at

    def set_chapters_published(self, book_id, schedule):
        """Bulk publish/schedule: `schedule` is [(chapter_number, published_at_or_None), ...]
        (staggered drip-release sets a different time per chapter). Chapters
        that don't exist contribute 0 to the count. Returns updated_count."""
        updated = 0
        with self._conn() as conn:
            cursor = conn.cursor()
            withdrew = self._withdraws_live(cursor, book_id, schedule)
            for num, published_at in schedule:
                cursor.execute(
                    "UPDATE chapters SET published_at = ? WHERE book_id = ? AND chapter_number = ?",
                    (published_at, book_id, num),
                )
                updated += cursor.rowcount
        if updated:
            self._post_publish_change(book_id, withdrew_live=withdrew)
        return updated

    def latest_published_at(self, book_id):
        """Most recent publish time that has already passed, or None.
        Used to detect when a scheduled chapter has crossed its publish time
        so cached public artifacts (EPUB) regenerate."""
        try:
            pub_clause, pub_param = self._published_filter()
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT MAX(published_at) FROM chapters WHERE book_id = ? AND {pub_clause}",
                    (book_id, pub_param))
                row = cursor.fetchone()
            return row[0] if row else None
        except Exception as e:
            self.logger.error(f"Error getting latest published time: {e}")
            return None

    def latest_published_chapters(self):
        """{book_id: {"chapter": n, "title": str}} — each book's highest-numbered
        publicly-visible chapter. By number, not translation_date: retranslating
        an early chapter restamps its date but doesn't make it the latest."""
        try:
            # Correlated per book so each lookup walks uq_chapter(book_id,
            # chapter_number) backwards from the top — a GROUP BY over the
            # published filter scanned every chapter row (~5.5s vs ~10ms).
            pub_clause, pub_param = self._published_filter("c2.")
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(f'''
                    SELECT b.id, c.chapter_number, c.title
                    FROM books b
                    JOIN chapters c ON c.book_id = b.id AND c.chapter_number = (
                        SELECT c2.chapter_number FROM chapters c2
                        WHERE c2.book_id = b.id AND {pub_clause}
                        ORDER BY c2.chapter_number DESC LIMIT 1)
                ''', (pub_param,))
                rows = cursor.fetchall()
            return {book_id: {"chapter": num, "title": title}
                    for book_id, num, title in rows}
        except Exception as e:
            self.logger.error(f"Error getting latest published chapters: {e}")
            return {}
