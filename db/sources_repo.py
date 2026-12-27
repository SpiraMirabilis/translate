"""A book's source URLs as an ordered list (migration 47, `book_sources`).

Position 0 is the primary, the source scraping follows. `books.source_url`
mirrors it and stays what most code reads. Confirmed alternates follow at
positions 1.., and are where gap_check.py looks for a chapter the primary lacks
or only has as a placeholder. Candidates (found by the scraper's title search,
not yet verified against the primary's TOC) and rejected rows have no position.

The confirmed list is written only through `update_book(source_urls=[…])`,
which also mirrors the primary, fires module events (a module auto-enables on
any confirmed source's URL) and resets scraping when the primary changes.
`update_book(source_url=…)` (the older single-URL path) replaces the primary.
"""

import datetime
import json

_SOURCE_FIELDS = {"site", "status", "found_via", "match_score", "last_toc", "toc_count",
                  "detail", "checked_at"}
_SOURCE_JSON = {"last_toc", "detail"}
_LIGHT_COLS = ("id, book_id, position, url, url_key, site, status, found_via, match_score, "
               "toc_count, detail, checked_at, created_at")


# A finding needs a look when its real text is ready to Replace, or when a
# placeholder or duplicate chapter is still waiting for one.
_ATTENTION = "(status = 'ready' OR (status = 'open' AND kind IN ('tiny', 'duplicate', 'source_mismatch')))"


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def clean_source_urls(urls):
    """Normalized URLs, first occurrence kept by url_key, empties dropped."""
    from scrape_sync import normalize_book_url, url_key
    out, seen = [], set()
    for u in urls or []:
        u = normalize_book_url(str(u or "").strip()) if str(u or "").strip() else ""
        k = url_key(u)
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(u)
    return out


def _row(names, row):
    d = dict(zip(names, row))
    for k in _SOURCE_JSON:
        if isinstance(d.get(k), str) and d[k]:
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


class SourcesRepo:

    # -- reads ---------------------------------------------------------------

    def list_book_sources(self, book_id: int, include_toc: bool = False) -> list:
        """Every source row of a book: confirmed ones by position (primary
        first), then candidates, then rejected."""
        cols = "*" if include_toc else _LIGHT_COLS
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT {cols} FROM book_sources WHERE book_id = ?", (book_id,))
            names = [d[0] for d in cursor.description]
            rows = [_row(names, r) for r in cursor.fetchall()]
        rank = {"confirmed": 0, "candidate": 1, "rejected": 2}
        rows.sort(key=lambda r: (rank.get(r["status"], 3),
                                 r["position"] if r["position"] is not None else 10 ** 6, r["id"]))
        for r in rows:
            r["primary"] = r["position"] == 0
        return rows

    def book_source_urls(self, book_id: int) -> list:
        """Confirmed source URLs, primary first."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT url FROM book_sources WHERE book_id = ? AND status = 'confirmed' "
                           "AND position IS NOT NULL ORDER BY position, id", (book_id,))
            return [r[0] for r in cursor.fetchall()]

    def get_book_source(self, source_id: int, include_toc: bool = False):
        cols = "*" if include_toc else _LIGHT_COLS
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT {cols} FROM book_sources WHERE id = ?", (source_id,))
            row = cursor.fetchone()
            names = [d[0] for d in cursor.description]
        if not row:
            return None
        r = _row(names, row)
        r["primary"] = r["position"] == 0
        return r

    # -- candidates and per-row state ----------------------------------------

    def add_book_source(self, book_id: int, url: str, *, status: str = "candidate",
                        found_via: str = "search", match_score=None, detail=None):
        """Record a source that isn't (yet) in the confirmed list. A URL the
        book already has is left as it is. Returns the row id. Confirming one
        goes through update_book(source_urls=…), never here."""
        from scrape_sync import site_of, url_key
        if status == "confirmed":
            raise ValueError("confirm a source with update_book(source_urls=…)")
        urls = clean_source_urls([url])
        if not urls:
            raise ValueError(f"not a URL: {url!r}")
        url = urls[0]
        key = url_key(url)
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM book_sources WHERE book_id = ? AND url_key = ?", (book_id, key))
            row = cursor.fetchone()
            if row:
                return row[0]
            cursor.execute(
                "INSERT INTO book_sources (book_id, position, url, url_key, site, status, found_via, "
                "match_score, detail, created_at) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
                (book_id, url, key, site_of(url), status, found_via, match_score,
                 json.dumps(detail, ensure_ascii=False) if detail is not None else None, _now()))
            return cursor.lastrowid

    def update_book_source(self, source_id: int, **fields):
        """Per-row state: TOC read, score, detail, candidate↔rejected. Not the
        confirmed list (position/confirmation)."""
        if fields.get("status") == "confirmed":
            raise ValueError("confirm a source with update_book(source_urls=…)")
        vals = {}
        for k, v in fields.items():
            if k not in _SOURCE_FIELDS:
                continue
            if k in _SOURCE_JSON and v is not None and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            vals[k] = v
        if not vals:
            return False
        with self._conn() as conn:
            cursor = conn.cursor()
            if vals.get("status") in ("candidate", "rejected"):
                cursor.execute("SELECT position FROM book_sources WHERE id = ?", (source_id,))
                row = cursor.fetchone()
                if row and row[0] == 0:
                    raise ValueError("the primary source can't be made a candidate or rejected")
                vals["position"] = None
            sets = ", ".join(f"{k} = ?" for k in vals)
            cursor.execute(f"UPDATE book_sources SET {sets} WHERE id = ?", list(vals.values()) + [source_id])
            return cursor.rowcount > 0

    def delete_book_source(self, source_id: int):
        """Forget a candidate or rejected row (a confirmed one leaves the list
        through update_book(source_urls=…))."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM book_sources WHERE id = ? AND position IS NULL", (source_id,))
            return cursor.rowcount > 0

    # -- the confirmed list (called from update_book, inside its connection) --

    def _write_source_list(self, cursor, book_id, urls):
        """Make `urls` (cleaned, primary first) the book's confirmed list.
        Rows already held keep their TOC/score; a confirmed row left out is
        deleted; candidates and rejected rows not named stay as they are."""
        from scrape_sync import site_of, url_key
        cursor.execute("SELECT id, url_key, position FROM book_sources WHERE book_id = ?", (book_id,))
        existing = {k: (sid, pos) for sid, k, pos in cursor.fetchall()}
        keys = [url_key(u) for u in urls]
        # Free the positions first: a confirmed row dropped or moved must not
        # collide with the order being written.
        for k, (sid, pos) in existing.items():
            if pos is not None and k not in keys:
                cursor.execute("DELETE FROM book_sources WHERE id = ?", (sid,))
        now = _now()
        for i, (u, k) in enumerate(zip(urls, keys)):
            if k in existing:
                cursor.execute("UPDATE book_sources SET position = ?, url = ?, site = ?, status = 'confirmed' "
                               "WHERE id = ?", (i, u, site_of(u), existing[k][0]))
            else:
                cursor.execute(
                    "INSERT INTO book_sources (book_id, position, url, url_key, site, status, found_via, "
                    "created_at) VALUES (?, ?, ?, ?, ?, 'confirmed', 'manual', ?)",
                    (book_id, i, u, k, site_of(u), now))

    def _sync_primary_source(self, cursor, book_id, url):
        """update_book(source_url=…) without a list: `url` replaces the primary
        (the old one is dropped, as the single field always meant); alternates
        keep their order. Blank = no primary."""
        from scrape_sync import url_key
        cursor.execute("SELECT url, position FROM book_sources WHERE book_id = ? AND status = 'confirmed' "
                       "AND position IS NOT NULL ORDER BY position, id", (book_id,))
        rows = cursor.fetchall()
        alternates = [u for u, pos in rows if pos != 0]
        new = clean_source_urls([url] if url else [])
        if not new:
            cursor.execute("DELETE FROM book_sources WHERE book_id = ? AND position = 0", (book_id,))
            return
        nk = url_key(new[0])
        self._write_source_list(cursor, book_id,
                                new + [u for u in alternates if url_key(u) != nk])

    # -- gap findings (gap_check.py audits, alt_sources.py fills them in) -----
    #
    # status: open (actionable, nothing found yet) · ready (replacement text
    # attached, waiting for the admin's Replace) · fixed · dismissed (stays
    # dismissed across audits) · resolved (no longer detected) · info (kept
    # only so an audit can reuse the verdict, e.g. Jev's, without asking again).

    def upsert_gap_finding(self, book_id, chapter_number, kind, detail, *, actionable=True):
        """Record what an audit found. A new finding starts open (or info);
        an existing one keeps its status and attached replacement text, except
        that a fixed or resolved finding detected again reopens."""
        now = _now()
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, status, detail FROM gap_findings WHERE book_id = ? "
                           "AND chapter_number = ? AND kind = ?", (book_id, chapter_number, kind))
            row = cursor.fetchone()
            if not row:
                cursor.execute(
                    "INSERT INTO gap_findings (book_id, chapter_number, kind, status, detail, created_at, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (book_id, chapter_number, kind, "open" if actionable else "info",
                     json.dumps(detail, ensure_ascii=False), now, now))
                return cursor.lastrowid
            fid, status, old = row
            try:
                old = json.loads(old) if old else {}
            except ValueError:
                old = {}
            # What the audit doesn't know about stays: replacement text, attempts.
            merged = {**detail, **{k: v for k, v in old.items()
                                   if k in ("alt", "tried", "rejected_alts")}}
            if status == "dismissed":
                new_status = "dismissed"
            elif not actionable:
                new_status = "info"
            elif status in ("fixed", "resolved", "info"):
                new_status = "open"
            else:
                new_status = status
            if new_status == "open" and status in ("fixed", "resolved"):
                merged.pop("alt", None)       # the old replacement didn't hold
            cursor.execute("UPDATE gap_findings SET status = ?, detail = ?, updated_at = ? WHERE id = ?",
                           (new_status, json.dumps(merged, ensure_ascii=False), now, fid))
            return fid

    def resolve_missing_findings(self, book_id, seen_ids):
        """Open/ready/info findings the latest audit didn't produce: resolved."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM gap_findings WHERE book_id = ? "
                           "AND status IN ('open', 'ready', 'info')", (book_id,))
            stale = [r[0] for r in cursor.fetchall() if r[0] not in set(seen_ids)]
            for fid in stale:
                cursor.execute("UPDATE gap_findings SET status = 'resolved', updated_at = ? WHERE id = ?",
                               (_now(), fid))
            return len(stale)

    def list_gap_findings(self, book_id=None, statuses=None, kinds=None):
        where, params = ["1=1"], []
        if book_id is not None:
            where.append("book_id = ?")
            params.append(book_id)
        if statuses:
            where.append(f"status IN ({', '.join('?' * len(statuses))})")
            params += list(statuses)
        if kinds:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            params += list(kinds)
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT * FROM gap_findings WHERE {' AND '.join(where)} "
                           f"ORDER BY book_id, chapter_number, kind", params)
            names = [d[0] for d in cursor.description]
            return [_row(names, r) for r in cursor.fetchall()]

    def get_gap_finding(self, finding_id):
        if finding_id is None:
            return None
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM gap_findings WHERE id = ?", (finding_id,))
            row = cursor.fetchone()
            names = [d[0] for d in cursor.description]
        return _row(names, row) if row else None

    def update_gap_finding(self, finding_id, **fields):
        vals = {}
        for k in ("status", "detail", "source_id"):
            if k in fields:
                v = fields[k]
                vals[k] = json.dumps(v, ensure_ascii=False) if k == "detail" and v is not None else v
        if not vals:
            return False
        vals["updated_at"] = _now()
        with self._conn() as conn:
            cursor = conn.cursor()
            sets = ", ".join(f"{k} = ?" for k in vals)
            cursor.execute(f"UPDATE gap_findings SET {sets} WHERE id = ?", list(vals.values()) + [finding_id])
            return cursor.rowcount > 0

    def gap_attention_by_book(self):
        """{book_id: findings needing a look} — the same rule as count_gap_attention."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT book_id, COUNT(*) FROM gap_findings WHERE {_ATTENTION} GROUP BY book_id")
            return {r[0]: r[1] for r in cursor.fetchall()}

    def count_gap_attention(self):
        """Books with ready replacements or open placeholder/duplicate findings."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT COUNT(DISTINCT book_id) FROM gap_findings WHERE {_ATTENTION}")
            return cursor.fetchone()[0]

    def count_gap_findings_attention(self):
        """Findings (not books) needing a look — the Gaps page's badge."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT COUNT(*) FROM gap_findings WHERE {_ATTENTION}")
            return cursor.fetchone()[0]
