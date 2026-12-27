import json
import os
import datetime
import traceback
from modules import (start_book_module_events, resolve_module_ids,
                     module_task_runner)
from db.core import normalize_categories, DEFAULT_CATEGORIES


class BooksRepo:
    """Book CRUD, categories/tags, prompt templates, module settings, EPUB cache, token ratios."""

    # Book management section 
    def create_book(self, title, author=None, language='en', description=None,
                    source_language='zh', target_language='en', is_original=False,
                    allow_existing=True):
        """
        Create a new book in the database.

        Args:
            title: Book title
            author: Book author (optional)
            language: Target language code (default: en)
            description: Book description (optional)
            source_language: Source language code (default: zh)
            target_language: Target language code (default: en)
            is_original: True for original works written in the web editor
                (no source text / translation pipeline)
            allow_existing: If True (CLI default), return existing book ID on
                title collision. If False (web API), raise ValueError on collision.

        Returns:
            int: Book ID if successful, None otherwise
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                # Check if book already exists
                cursor.execute("SELECT id FROM books WHERE title = ?", (title,))
                existing = cursor.fetchone()

                if existing:
                    if not allow_existing:
                        raise ValueError(f"A book titled '{title}' already exists (ID {existing[0]}).")
                    self.logger.info(f"Book '{title}' already exists with ID {existing[0]}")
                    return existing[0]

                # Current timestamp
                timestamp = datetime.datetime.now().isoformat()

                cursor.execute('''
            INSERT INTO books
            (title, author, language, description, created_date, modified_date, source_language, target_language, is_original)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (title, author, language, description, timestamp, timestamp, source_language, target_language, int(bool(is_original))))
                
                book_id = cursor.lastrowid
            
            self.logger.info(f"Created new book: '{title}' with ID {book_id}")
            return book_id
            
        except ValueError:
            raise
        except Exception as e:
            self.logger.error(f"Error creating book: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return None

    def get_book_prompt_template(self, book_id):
        """
        Get the prompt template for a specific book.
        Returns None if no custom template is set.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                
                cursor.execute('''
            SELECT prompt_template FROM books
            WHERE id = ?
            ''', (book_id,))
                
                result = cursor.fetchone()
            
            if result and result[0]:
                return result[0]
            return None
        except Exception as e:
            self.logger.error(f"Error retrieving book prompt template: {e}")
            return None

    def set_book_prompt_template(self, book_id, prompt_template):
        """
        Set the prompt template for a specific book.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                
                cursor.execute('''
            UPDATE books
            SET prompt_template = ?
            WHERE id = ?
            ''', (prompt_template, book_id))
            
            return True
        except Exception as e:
            self.logger.error(f"Error setting book prompt template: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def _get_raw_book_categories(self, book_id):
        """Return the raw stored categories value (parsed JSON) or None if unset."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT categories FROM books WHERE id = ?", (book_id,))
            row = cursor.fetchone()
        if row and row[0]:
            return json.loads(row[0])
        return None

    def get_book_categories_meta(self, book_id):
        """Get entity categories with per-category attributes for a book.

        Returns a list of {"name": str, "attributes": [str, ...]} dicts,
        falling back to DEFAULT_CATEGORIES (characters gendered) when unset.
        """
        try:
            return normalize_categories(self._get_raw_book_categories(book_id))
        except Exception as e:
            self.logger.error(f"Error getting book category metadata: {e}")
            return normalize_categories(None)

    def get_book_categories(self, book_id):
        """Get entity category names for a book. Returns DEFAULT_CATEGORIES if none set.

        Backward-compatible: returns a plain list of names regardless of whether the
        book stores legacy string lists or the newer attribute-carrying objects.
        """
        return [c['name'] for c in self.get_book_categories_meta(book_id)]

    def get_book_gendered_categories(self, book_id):
        """Return the names of categories that carry the 'gender' attribute for a book."""
        return [c['name'] for c in self.get_book_categories_meta(book_id)
                if 'gender' in c['attributes']]

    def is_gendered_category(self, book_id, category):
        """True if `category` is gender-tracked for this book."""
        if not category:
            return False
        return category in self.get_book_gendered_categories(book_id)

    def set_book_categories(self, book_id, categories):
        """Set entity categories for a book. Pass None to reset to defaults.

        Accepts either a list of names or a list of {"name", "attributes"} dicts;
        the value is normalized to the attribute-carrying form before storage.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                if categories is None:
                    value = None
                else:
                    value = json.dumps(normalize_categories(categories))
                cursor.execute("UPDATE books SET categories = ? WHERE id = ?", (value, book_id))
            return True
        except Exception as e:
            self.logger.error(f"Error setting book categories: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def get_book_tags(self, book_id):
        """Get the tag list for a book. Returns [] if unset."""
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT tags FROM books WHERE id = ?", (book_id,))
                row = cursor.fetchone()
            if row and row[0]:
                return json.loads(row[0])
            return []
        except Exception as e:
            self.logger.error(f"Error getting book tags: {e}")
            return []

    def set_book_tags(self, book_id, tags):
        """Set tags for a book. Pass None or [] to clear."""
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                value = json.dumps(tags) if tags else None
                cursor.execute("UPDATE books SET tags = ? WHERE id = ?", (value, book_id))
            return True
        except Exception as e:
            self.logger.error(f"Error setting book tags: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def get_all_tags(self):
        """Return the deduped, sorted union of tags across all books."""
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT tags FROM books WHERE tags IS NOT NULL")
                seen = set()
                for row in cursor.fetchall():
                    raw = row[0]
                    if not raw:
                        continue
                    try:
                        for tag in json.loads(raw):
                            if isinstance(tag, str) and tag.strip():
                                seen.add(tag)
                    except (ValueError, TypeError):
                        continue
            return sorted(seen)
        except Exception as e:
            self.logger.error(f"Error listing all tags: {e}")
            return []

    def get_book(self, book_id=None, title=None):
        """
        Get book information from the database.
        
        Args:
            book_id: Book ID (optional if title is provided)
            title: Book title (optional if book_id is provided)
            
        Returns:
            dict: Book information dictionary or None if not found
        """
        if not book_id and not title:
            self.logger.error("Either book_id or title must be provided")
            return None
            
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                
                if book_id:
                    cursor.execute('''
                SELECT id, title, author, language, description, created_date, modified_date,
                    source_language, target_language, cover_image, categories, is_public,
                    total_source_chapters, status, comments_enabled, source_url, notes,
                    view_count, trad_to_simp, tags, modules, is_original, source_title, nu_title,
                    original_url
                FROM books
                WHERE id = ?
                ''', (book_id,))
                else:
                    cursor.execute('''
                SELECT id, title, author, language, description, created_date, modified_date,
                    source_language, target_language, cover_image, categories, is_public,
                    total_source_chapters, status, comments_enabled, source_url, notes,
                    view_count, trad_to_simp, tags, modules, is_original, source_title, nu_title,
                    original_url
                FROM books
                WHERE title = ?
                ''', (title,))

                row = cursor.fetchone()

            if not row:
                return None

            raw_cats = row[10] if len(row) > 10 else None
            raw_tags = row[19] if len(row) > 19 else None
            raw_modules = row[20] if len(row) > 20 else None
            try:
                modules = json.loads(raw_modules) if raw_modules else None
            except (json.JSONDecodeError, TypeError):
                modules = None
            book_info = {
                "id": row[0],
                "title": row[1],
                "author": row[2],
                "language": row[3],
                "description": row[4],
                "created_date": row[5],
                "modified_date": row[6],
                "source_language": row[7],
                "target_language": row[8],
                "cover_image": row[9] if len(row) > 9 else None,
                "categories": json.loads(raw_cats) if raw_cats else None,
                "is_public": bool(row[11]) if len(row) > 11 else True,
                "total_source_chapters": row[12] if len(row) > 12 else None,
                "status": row[13] if len(row) > 13 else "ongoing",
                "comments_enabled": bool(row[14]) if len(row) > 14 and row[14] is not None else True,
                "source_url": row[15] if len(row) > 15 else None,
                "notes": row[16] if len(row) > 16 else None,
                "view_count": row[17] if len(row) > 17 and row[17] is not None else 0,
                "trad_to_simp": row[18] if len(row) > 18 else None,
                "tags": json.loads(raw_tags) if raw_tags else [],
                "modules": modules,
                "is_original": bool(row[21]) if len(row) > 21 and row[21] is not None else False,
                "source_title": row[22] if len(row) > 22 else None,
                "nu_title": row[23] if len(row) > 23 else None,
                "original_url": row[24] if len(row) > 24 else None,
            }
            # Confirmed sources, primary first. A book whose source_url has no
            # book_sources row yet (written before migration 47 reached this
            # copy) still reports it as its primary.
            try:
                urls = self.book_source_urls(book_info["id"])
            except Exception:
                urls = []
            primary = (book_info["source_url"] or "").strip()
            if primary:
                from scrape_sync import url_key
                if not urls or url_key(urls[0]) != url_key(primary):
                    urls = [primary] + [u for u in urls if url_key(u) != url_key(primary)]
            book_info["source_urls"] = urls

            return book_info
            
        except Exception as e:
            self.logger.error(f"Error getting book information: {e}")
            return None

    def update_book(self, book_id, **kwargs):
        """
        Update book information.
        
        Args:
            book_id: Book ID to update
            **kwargs: Fields to update (title, author, language, description, etc.)
            
        Returns:
            bool: True if successful, False otherwise

        Raises:
            ModuleTaskBusyError: when the update could change which modules are
            enabled (touches ``modules``/``source_url``) but a module backfill
            task is already pending/running for this book. The claim is taken
            BEFORE any write so the enabled set can never change under a
            running backfill.
        """
        # If this update can change which modules are enabled, reserve the
        # book's module-task slot up front (raises ModuleTaskBusyError if
        # taken) and snapshot the enabled set so we can fire add/remove events
        # on the diff. The claim is released below unless a backfill starts.
        # source_urls = the whole confirmed list, primary first (book_sources);
        # its first entry is mirrored into books.source_url like a plain
        # source_url update, which is what scraping and most readers follow.
        source_list = None
        if 'source_urls' in kwargs:
            from db.sources_repo import clean_source_urls
            source_list = clean_source_urls(kwargs.pop('source_urls'))
            kwargs['source_url'] = source_list[0] if source_list else None
        if 'original_url' in kwargs or 'source_url' in kwargs:
            self._check_original_not_a_source(book_id, kwargs, source_list)
        module_trigger = ('modules' in kwargs) or ('source_url' in kwargs)
        if module_trigger:
            module_task_runner.claim(book_id, "module change")
        events_started = False
        try:
            book_before = self.get_book(book_id=book_id) if module_trigger else None
            before_ids = resolve_module_ids(book_before) if module_trigger else set()
            with self._conn() as conn:
                cursor = conn.cursor()

                # Check if book exists
                cursor.execute("SELECT 1 FROM books WHERE id = ?", (book_id,))
                if not cursor.fetchone():
                    self.logger.warning(f"Book with ID {book_id} not found")
                    return False

                # Build the SET clause dynamically based on provided kwargs
                set_clause = []
                values = []

                # Update modified_date automatically
                kwargs["modified_date"] = datetime.datetime.now().isoformat()

                for key, value in kwargs.items():
                    if key in ['title', 'author', 'language', 'description', 'source_language',
                            'target_language', 'modified_date', 'cover_image', 'is_public',
                            'total_source_chapters', 'status', 'comments_enabled',
                            'source_url', 'notes', 'trad_to_simp', 'tags', 'modules',
                            'is_original', 'source_title', 'nu_title', 'original_url']:
                        set_clause.append(f"{key} = ?")
                        if key in ('is_public', 'comments_enabled', 'is_original'):
                            values.append(int(bool(value)))
                        elif key == 'total_source_chapters':
                            values.append(int(value) if value is not None else None)
                        elif key == 'trad_to_simp':
                            if value is None:
                                values.append(None)
                            else:
                                values.append(int(bool(value)))
                        elif key in ('tags', 'modules'):
                            values.append(json.dumps(value) if value else None)
                        elif key in ('source_title', 'nu_title'):
                            values.append((value or '').strip() or None)
                        elif key == 'original_url':
                            from scrape_sync import normalize_book_url
                            values.append(normalize_book_url(value) or None)
                        else:
                            values.append(value)

                if not set_clause:
                    self.logger.warning("No valid fields to update")
                    return False

                # Complete the parameter list with book_id
                values.append(book_id)

                # Execute the update
                cursor.execute(f'''
            UPDATE books
            SET {', '.join(set_clause)}
            WHERE id = ?
            ''', values)

                # Keep book_sources in step with the mirror, in the same transaction.
                if source_list is not None:
                    self._write_source_list(cursor, book_id, source_list)
                elif 'source_url' in kwargs:
                    self._sync_primary_source(cursor, book_id, kwargs.get('source_url'))

            # Invalidate cached EPUB if metadata that affects it changed
            epub_fields = {'title', 'author', 'language', 'description', 'cover_image'}
            if epub_fields & set(kwargs):
                self.invalidate_epub_cache(book_id)   # also purges the edge copies
            elif set(kwargs) & {'is_public', 'status', 'tags', 'source_title', 'nu_title',
                                'total_source_chapters', 'comments_enabled', 'source_language',
                                'original_url', 'source_url'}:
                # Shown on the book/chapter pages and the Library (is_public
                # above all: a book made private must leave the edge now).
                self.enqueue_book_purge(book_id)

            # Start module add/remove lifecycle events (background task) if
            # the enabled set changed — backfills can rewrite every chapter.
            if module_trigger:
                book_after = self.get_book(book_id=book_id)
                after_ids = resolve_module_ids(book_after)
                if before_ids != after_ids:
                    start_book_module_events(self, book_after, before_ids, after_ids,
                                             self.config, self.logger)
                    events_started = True

            # A new source URL invalidates the stored TOC and the cursor into
            # it; scraping books get a fresh TOC check of the new source.
            if 'source_url' in kwargs and book_before:
                try:
                    import scrape_sync
                    reset = scrape_sync.on_source_url_changed(
                        self, book_id, book_before.get('source_url'), kwargs.get('source_url'))
                    if reset is not None:
                        self.logger.info(
                            f"Book {book_id}: source URL changed — scrape TOC and link reset"
                            + (f", cancelled task(s) {reset['cancelled']}" if reset['cancelled'] else "")
                            + (f", TOC check queued as task {reset['check_task']}" if reset['check_task'] else ""))
                except Exception as e:
                    self.logger.error(f"Book {book_id}: scrape reset after source URL change failed: "
                                      f"{e}\n{traceback.format_exc()}")

            self.logger.info(f"Updated book with ID {book_id}")
            return True

        except Exception as e:
            self.logger.error(f"Error updating book: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False
        finally:
            # Nothing was handed to the background thread — free the slot
            # (no-op when a backfill did start; release() is pending-only).
            if module_trigger and not events_started:
                module_task_runner.release(book_id)

    def _check_original_not_a_source(self, book_id, kwargs, source_list):
        """The original publication (books.original_url) is shown to readers
        and never scraped, so it may not also be a confirmed source URL: those
        are what scraping and the gap checker fetch. Raises ValueError, before
        anything is written, when this update would make the two overlap."""
        from scrape_sync import normalize_book_url, url_key
        current = None
        if 'original_url' in kwargs:
            original = normalize_book_url(kwargs.get('original_url'))
        else:
            current = self.get_book(book_id=book_id) or {}
            original = current.get('original_url')
        if not original:
            return
        if source_list is not None:
            sources = source_list
        else:
            if current is None:
                current = self.get_book(book_id=book_id) or {}
            sources = list(current.get('source_urls') or [])
            if 'source_url' in kwargs:          # the single-URL path replaces the primary
                sources = ([kwargs['source_url']] if kwargs.get('source_url') else []) + sources[1:]
        okey = url_key(original)
        if any(url_key(u) == okey for u in sources if u):
            raise ValueError(f"{original} is the original publication; it can't also be a "
                             f"source URL (sources are scraped, the original never is)")

    def set_book_source_title(self, book_id, source_title):
        """Write source_title alone. Unlike update_book it leaves modified_date
        untouched — the field reaches no ebook, so a bulk backfill must not
        mark every book's EPUB/AZW3 stale."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE books SET source_title = ? WHERE id = ?",
                           ((source_title or '').strip() or None, book_id))

    def set_book_nu_title(self, book_id, nu_title):
        """Write nu_title alone (same reason as set_book_source_title)."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("UPDATE books SET nu_title = ? WHERE id = ?",
                           ((nu_title or '').strip() or None, book_id))

    def get_module_settings(self, book_id, module_id=None):
        """Return stored per-book module settings.

        With ``module_id``: returns ``{setting_key: value}`` for that one module.
        Without it: returns ``{module_id: {setting_key: value}}`` for the whole
        book (used to attach all module settings to the run ``ctx`` in one query).
        Values are JSON-decoded; malformed rows are skipped. Only *stored* values
        are returned — callers merge schema defaults via
        ``TranslationModule.resolve_settings``.
        """
        result = {}
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                if module_id is not None:
                    cursor.execute(
                        "SELECT setting_key, value_json FROM book_module_settings "
                        "WHERE book_id = ? AND module_id = ?",
                        (book_id, module_id))
                    for skey, raw in cursor.fetchall():
                        try:
                            result[skey] = json.loads(raw) if raw is not None else None
                        except (json.JSONDecodeError, TypeError):
                            continue
                else:
                    cursor.execute(
                        "SELECT module_id, setting_key, value_json FROM book_module_settings "
                        "WHERE book_id = ?",
                        (book_id,))
                    for mid, skey, raw in cursor.fetchall():
                        try:
                            val = json.loads(raw) if raw is not None else None
                        except (json.JSONDecodeError, TypeError):
                            continue
                        result.setdefault(mid, {})[skey] = val
        except Exception as e:
            self.logger.error(f"Error loading module settings for book {book_id}: {e}")
        return result

    def set_module_settings(self, book_id, module_id, settings):
        """Authoritatively replace the stored settings for one book+module.

        ``settings`` is a ``{setting_key: value}`` dict; values are JSON-encoded.
        All prior rows for this (book, module) are deleted first, so the passed
        dict is the complete new state (omitted keys are cleared). Dual-backend
        safe (plain ``?`` placeholders via ``self.backend``).
        """
        if settings is None:
            settings = {}
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM book_module_settings WHERE book_id = ? AND module_id = ?",
                    (book_id, module_id))
                for skey, value in settings.items():
                    cursor.execute(
                        "INSERT INTO book_module_settings "
                        "(book_id, module_id, setting_key, value_json) VALUES (?, ?, ?, ?)",
                        (book_id, module_id, skey, json.dumps(value)))
            return True
        except Exception as e:
            self.logger.error(
                f"Error saving module settings for book {book_id}/{module_id}: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    def book_catalog(self, *, search, scope, status, language, sort, page, limit):
        """Small admin directory. Search aliases and tags only on demand.

        Keep the inventory narrow for Unicode casefolding and scope counts.
        Only fetch row controls and chapter counts for the requested page
        (unless the count itself determines the order).
        """
        term = search.strip().casefold()
        count_sql = "(SELECT COUNT(*) FROM chapters WHERE book_id = books.id)"
        columns = "id, title, COALESCE(is_public, 1) AS is_public, is_original, status, source_language"
        if term:
            columns += ", author, source_title, nu_title, tags"
        if sort == "chapters":
            columns += f", {count_sql} AS chapter_count"
        if sort in ("created", "modified"):
            columns += f", {sort}_date"

        with self._conn(dict_rows=True) as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT {columns} FROM books")
            rows = [dict(row) for row in cursor.fetchall()]
            languages = sorted({b["source_language"] for b in rows if b["source_language"]})
            counts = dict(all=len(rows), public=0, private=0, originals=0)
            matches = []
            for b in rows:
                visibility = "public" if b["is_public"] else "private"
                counts[visibility] += 1
                counts["originals"] += int(bool(b["is_original"]))
                if scope == "originals" and not b["is_original"]:
                    continue
                if scope in ("public", "private") and scope != visibility:
                    continue
                if status and b["status"] != status:
                    continue
                if language and b["source_language"] != language:
                    continue
                if term and term not in (str(b["id"]), f"#{b['id']}"):
                    fields = ("title", "author", "source_title", "nu_title")
                    if not any(term in (b[key] or "").casefold() for key in fields):
                        try:
                            tags = json.loads(b["tags"] or "[]")
                        except (ValueError, TypeError):
                            tags = []
                        if not isinstance(tags, list) or not any(term in str(t).casefold() for t in tags):
                            continue
                matches.append(b)

            matches.sort(key=lambda b: (b["title"].casefold(), b["id"]))
            if sort != "title":
                key = "chapter_count" if sort == "chapters" else sort + "_date"
                matches.sort(key=lambda b: b[key] or (0 if sort == "chapters" else ""), reverse=True)
            total = len(matches)
            page = min(page, max(1, (total + limit - 1) // limit))
            ids = [b["id"] for b in matches[(page - 1) * limit:page * limit]]
            by_id = {}
            if ids:
                placeholders = ", ".join("?" for _ in ids)
                cursor.execute(f"""
                    SELECT id, title, author, language, source_language, status, is_original,
                        COALESCE(is_public, 1) AS is_public, COALESCE(comments_enabled, 1) AS comments_enabled,
                        total_source_chapters,
                        CASE WHEN source_url IS NULL OR source_url = '' THEN 0 ELSE 1 END AS has_source,
                        CASE WHEN cover_image IS NULL OR cover_image = '' THEN 0 ELSE 1 END AS has_cover,
                        {count_sql} AS chapter_count
                    FROM books WHERE id IN ({placeholders})
                """, ids)
                for row in cursor.fetchall():
                    book = dict(row)
                    for field in ("is_public", "is_original", "has_source", "has_cover", "comments_enabled"):
                        book[field] = bool(book[field])
                    by_id[book["id"]] = book
        return dict(books=[by_id[i] for i in ids if i in by_id], page=page, total=total,
                    counts=counts, languages=languages)

    def list_books_minimal(self):
        """
        id + title for every book, ordered by title.

        For the book pickers (Queue / Entities / Dashboard / API-log filters),
        which render `id: title` options and read nothing else. list_books()
        carries ~60KB of descriptions and four per-book chapter rollups those
        callers throw away; this is a single indexed scan of `books` with no
        touch of the chapters table.
        """
        title_clause = 'title COLLATE NOCASE ASC' if self.backend.name == 'sqlite' else 'title ASC'
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute(f'SELECT id, title FROM books ORDER BY {title_clause}')
                return [{"id": r[0], "title": r[1]} for r in cursor.fetchall()]
        except Exception as e:
            self.logger.error(f"Error listing books (minimal): {e}")
            return []

    def list_books(self, order_by: str = 'title'):
        """
        List all books in the database.

        Args:
            order_by: One of 'title' (default), 'popular', 'updated', or
                'newly_added'. Unknown values fall back to 'title'.

        Returns:
            list: List of book information dictionaries
        """
        if self.backend.name == 'sqlite':
            title_clause = 'title COLLATE NOCASE ASC'
        else:
            title_clause = 'title ASC'
        ORDER_CLAUSES = {
            'title':   title_clause,
            'popular': 'view_count DESC, ' + title_clause,
            'updated': "COALESCE(modified_date, created_date, '') DESC, " + title_clause,
            'newly_added': 'id DESC',
            # Newest *published* chapter first — what the public Library means
            # by "recently updated". 'updated' follows modified_date, which
            # every substitution sweep and footnote re-render bumps too.
            'published': 'last_published_date DESC, ' + title_clause,
        }
        clause = ORDER_CLAUSES.get(order_by, ORDER_CLAUSES['title'])
        try:
            # Publicly-visible chapters only (drafts/scheduled excluded) — the
            # public Library uses these instead of the raw admin counts.
            now = datetime.datetime.now().isoformat()
            pub = "published_at IS NOT NULL AND published_at <= ?"
            with self._conn() as conn:
                cursor = conn.cursor()

                cursor.execute(f'''
            SELECT id, title, author, language, created_date, cover_image, categories,
                (SELECT COUNT(*) FROM chapters WHERE book_id = books.id) as chapter_count,
                description, is_public, total_source_chapters, status, comments_enabled,
                source_url, notes, view_count, modified_date, trad_to_simp, tags, modules,
                (SELECT MAX(translation_date) FROM chapters WHERE book_id = books.id) as last_chapter_date,
                is_original,
                (SELECT COUNT(*) FROM chapters WHERE book_id = books.id AND {pub}) as published_chapter_count,
                (SELECT MAX(CASE WHEN published_at > COALESCE(translation_date, '') THEN published_at ELSE COALESCE(translation_date, published_at) END) FROM chapters WHERE book_id = books.id AND {pub}) as last_published_date,
                source_language, source_title, nu_title
            FROM books
            ORDER BY {clause}
            ''', (now, now))

                rows = cursor.fetchall()

            result = []
            for row in rows:
                (book_id, title, author, language, created_date, cover_image, raw_cats,
                 chapter_count, description, is_public, total_source_chapters, status,
                 comments_enabled, source_url, notes, view_count, modified_date,
                 trad_to_simp, raw_tags, raw_modules, last_chapter_date, is_original,
                 published_chapter_count, last_published_date, source_language,
                 source_title, nu_title) = row
                try:
                    modules = json.loads(raw_modules) if raw_modules else None
                except (json.JSONDecodeError, TypeError):
                    modules = None
                try:
                    categories = json.loads(raw_cats) if raw_cats else None
                except (json.JSONDecodeError, TypeError):
                    categories = None
                try:
                    tags = json.loads(raw_tags) if raw_tags else []
                except (json.JSONDecodeError, TypeError):
                    tags = []
                result.append({
                    "id": book_id,
                    "title": title,
                    "source_title": source_title,
                    "nu_title": nu_title,
                    "author": author,
                    "language": language,
                    "source_language": source_language,
                    "created_date": created_date,
                    "modified_date": modified_date,
                    "last_chapter_date": last_chapter_date,
                    "cover_image": cover_image,
                    "categories": categories,
                    "chapter_count": chapter_count,
                    "description": description,
                    "is_public": bool(is_public) if is_public is not None else True,
                    "total_source_chapters": total_source_chapters,
                    "status": status or "ongoing",
                    "comments_enabled": bool(comments_enabled) if comments_enabled is not None else True,
                    "source_url": source_url,
                    "notes": notes,
                    "view_count": view_count or 0,
                    "trad_to_simp": trad_to_simp,
                    "tags": tags,
                    "modules": modules,
                    "is_original": bool(is_original) if is_original is not None else False,
                    "published_chapter_count": published_chapter_count or 0,
                    "last_published_date": last_published_date,
                })

            return result

        except Exception as e:
            self.logger.error(f"Error listing books: {e}")
            return []

    def delete_book(self, book_id):
        """
        Delete a book and all its chapters from the database.
        
        Args:
            book_id: Book ID to delete
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                
                # Check if book exists
                cursor.execute("SELECT title FROM books WHERE id = ?", (book_id,))
                book = cursor.fetchone()
                
                if not book:
                    self.logger.warning(f"Book with ID {book_id} not found")
                    return False
                
                book_title = book[0]
                
                # Enable foreign key constraints
                self.backend.enable_foreign_keys(conn)
                
                # Forum posts belong to topics, not chapters. Remove them
                # before deleting the book cascades to its topics.
                cursor.execute("DELETE FROM comments WHERE topic_id IN "
                               "(SELECT id FROM discussion_topics WHERE book_id=?)", (book_id,))
                # Delete book (will cascade to chapters)
                cursor.execute("DELETE FROM books WHERE id = ?", (book_id,))
                
                # Also delete book-specific entities
                cursor.execute("DELETE FROM entities WHERE book_id = ?", (book_id,))
            self.invalidate_epub_cache(book_id, purge=True)

            self.logger.info(f"Deleted book '{book_title}' (ID: {book_id}) and all its chapters")
            return True

        except Exception as e:
            self.logger.error(f"Error deleting book: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
            return False

    # EPUB cache management
    def _epub_cache_dir(self):
        """Return the path to the EPUB cache directory."""
        return os.path.join(self.config.script_dir, "epub_cache")

    def invalidate_epub_cache(self, book_id, purge=False, cdn="book"):
        """Mark a book's cached EPUB/AZW3 stale so prewarm rebuilds them.

        Soft by default: stamps ``books.ebook_invalidated_at``, which
        ``ebook_version_basis`` folds into the artifact version token. The
        files themselves stay put and the public endpoints keep serving them
        (a chapter or two behind) until prewarm_ebooks.py replaces them — an
        AZW3 takes minutes to build, longer than Cloudflare will hold a
        download request open.

        ``purge=True`` also deletes the files, locally and in Spaces, for
        changes that REMOVE content a stale copy must not keep handing out
        (chapter deleted or unpublished, book deleted, the admin's explicit
        Invalidate button). The next download then builds on demand.

        Every caller is a change to public content, so this is also where the
        Cloudflare edge copies are purged: ``cdn="book"`` (default) queues the
        whole book's Cache-Tag. A caller that knows exactly which chapter
        changed (save_chapter, a footnote re-render) passes ``cdn=None`` and
        queues the narrow tags itself, so translating one chapter doesn't
        evict every other chapter of the book.
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()
                cursor.execute("UPDATE books SET ebook_invalidated_at = ? WHERE id = ?",
                               (datetime.datetime.now().isoformat(), book_id))
        except Exception as e:
            self.logger.warning(f"Failed to mark ebooks stale for book {book_id}: {e}")
        if cdn == "book":
            self.enqueue_book_purge(book_id)
        if purge:
            self._purge_ebook_artifacts(book_id)

    def ebook_version_basis(self, book_id, book=None):
        """Content-version basis for a book's ebook artifacts.

        The newest of modified_date (every chapter save and publish change),
        ebook_invalidated_at (edits that don't touch modified_date: footnote
        re-renders, replace-all, entity substitution, module rewrites) and the
        latest publish time already passed (a scheduled chapter going live,
        with no cron). The same token keys the Spaces objects and the local
        ``.ver`` stamps, so a mismatch is what marks an artifact stale.

        Returns (version_basis, latest_published)."""
        modified = invalidated = None
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT modified_date, ebook_invalidated_at FROM books WHERE id = ?",
                           (book_id,))
            row = cursor.fetchone()
        if row:
            modified, invalidated = row[0], row[1]
        elif book:
            modified = book.get("modified_date")
        latest_published = self.latest_published_at(book_id)
        basis = max(filter(None, [modified, invalidated, latest_published]), default=None)
        return basis, latest_published

    def _purge_ebook_artifacts(self, book_id):
        """Delete a book's EPUB/AZW3 artifacts: local cache files (public and
        admin "-full", with their stamps) and every Spaces object under the
        book's ``epub/{book_id}`` and ``azw3/{book_id}`` prefixes.

        Acquires per-book ebook locks in EPUB -> AZW3 order so an in-flight
        build cannot race with the purge or upload stale artifacts after it.
        """
        import ebook_build
        cache_dir = self._epub_cache_dir()
        os.makedirs(cache_dir, exist_ok=True)
        with ebook_build.book_lock(cache_dir, book_id), \
             ebook_build.book_lock(cache_dir, f"{book_id}-azw3"), \
             ebook_build.book_lock(cache_dir, f"{book_id}-full"), \
             ebook_build.book_lock(cache_dir, f"{book_id}-full-azw3"):
            for stem in (str(book_id), f"{book_id}-full"):
                for ext in ("epub", "azw3"):
                    cache_path = os.path.join(cache_dir, f"{stem}.{ext}")
                    removed = False
                    for path in (cache_path, cache_path + ".ver"):
                        if os.path.exists(path):
                            try:
                                os.remove(path)
                                removed = removed or path == cache_path
                            except OSError as e:
                                self.logger.warning(f"Failed to remove cached {ext.upper()} for book {book_id}: {e}")
                    if removed:
                        self.logger.info(f"Invalidated {ext.upper()} cache for book {book_id} ({stem})")

            # Best-effort purge of this book's EPUB/AZW3 objects from Spaces/CDN.
            try:
                import spaces
                if spaces.is_enabled(self.config):
                    spaces.delete_prefix(self.config, f"epub/{book_id}")
                    spaces.delete_prefix(self.config, f"azw3/{book_id}")
            except Exception as e:
                self.logger.warning(f"Failed to purge Spaces EPUB/AZW3 objects for book {book_id}: {e}")

    def get_book_comments_enabled(self, book_id: int) -> bool:
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT comments_enabled FROM books WHERE id = ?', (book_id,))
            row = cursor.fetchone()
        if row is None:
            return False
        return bool(row[0])

    def set_book_comments_enabled(self, book_id: int, enabled: bool):
        from web.cdn_cache import meta_tag
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute('UPDATE books SET comments_enabled = ? WHERE id = ?', (1 if enabled else 0, book_id))

        self.enqueue_cdn_purge([meta_tag(book_id)])

    def get_token_ratio(self, book_id=None):
        """Return the average output-tokens-per-input-char ratio for progress estimation.

        Prefers book-specific data when book_id is provided; falls back to the
        global aggregate (book_id=0).  Returns 1.2 when no data is available
        (deliberately conservative so first-run progress estimates overshoot
        rather than stall).
        """
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                if book_id:
                    cursor.execute(
                        'SELECT total_input_chars, total_output_tokens FROM token_ratios WHERE book_id = ?',
                        (book_id,)
                    )
                    row = cursor.fetchone()
                    if row and row[0] > 0:
                        return row[1] / row[0]

                # Fall back to global row
                cursor.execute(
                    'SELECT total_input_chars, total_output_tokens FROM token_ratios WHERE book_id = 0'
                )
                row = cursor.fetchone()

            if row and row[0] > 0:
                return row[1] / row[0]

            return 1.2
        except Exception as e:
            self.logger.warning(f"Could not load token ratio: {e}")
            return 1.2

    def update_token_ratio(self, book_id, input_chars, output_tokens):
        """Add a chapter's char/token counts to the running totals for book and global stats."""
        try:
            with self._conn() as conn:
                cursor = conn.cursor()

                upsert_sql = self.backend.upsert_token_ratio_sql()

                if book_id:
                    cursor.execute(upsert_sql, (book_id, input_chars, output_tokens))

                # Always update global aggregate
                cursor.execute(upsert_sql, (0, input_chars, output_tokens))

                # Log updated stats
                lookup_id = book_id if book_id else 0
                cursor.execute(
                    'SELECT total_input_chars, total_output_tokens, sample_count FROM token_ratios WHERE book_id = ?',
                    (lookup_id,)
                )
                row = cursor.fetchone()

            if row and row[0] > 0:
                avg = row[1] / row[0]
                self.logger.info(f"Updated token ratio - average: {avg:.2f} over {row[2]} chapter(s)")
        except Exception as e:
            self.logger.error(f"Failed to update token ratio: {e}\n{traceback.format_exc()}")
            if self.strict_writes:
                raise
