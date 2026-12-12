"""Cloudflare Cache-Tag purges waiting to be sent.

Any process that changes public content (the admin app, the public app,
scripts, the MCP server, the scrape worker) calls ``enqueue_cdn_purge``;
only the admin process talks to Cloudflare (web/services/cdn_purge.py),
so nothing else needs credentials and the zone's purge budget (Free plan:
5 tag-purge requests a minute, 100 tags each) is spent in one place.

The tags themselves are defined in web/cdn_cache.py, which stamps them on
responses. Enqueueing never raises: a lost purge costs at most one edge TTL
(``cdn_edge_ceiling_seconds``) of stale content, a failed save costs the edit.
"""
import datetime

from web.cdn_cache import book_tag, chapter_tag, meta_tag, LIBRARY_TAG


def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


class CdnPurgeRepo:

    def enqueue_cdn_purge(self, tags) -> int:
        """Queue Cache-Tags for purging. Duplicates are fine (the drainer
        dedups). Returns the number queued; 0 on any error."""
        tags = [t for t in dict.fromkeys(tags or ()) if t]
        if not tags:
            return 0
        try:
            now = _now_iso()
            with self._conn() as conn:
                cursor = conn.cursor()
                for tag in tags:
                    cursor.execute(
                        "INSERT INTO cdn_purge_queue (tag, enqueued_at) VALUES (?, ?)",
                        (tag, now))
            return len(tags)
        except Exception as e:
            self.logger.warning(f"CDN purge not queued ({', '.join(tags[:5])}): {e}")
            return 0

    def enqueue_chapter_purge(self, book_id, *chapter_numbers, neighbours=True) -> int:
        """Also purge both adjacent published pages whose links may change."""
        if neighbours and len(chapter_numbers) > 30:
            return self.enqueue_book_purge(book_id)
        tags = []
        for n in chapter_numbers:
            if n is None:
                continue
            n = int(n)
            tags.append(chapter_tag(book_id, n))
            if neighbours:
                for adjacent in self.get_adjacent_chapters(book_id, n, published_only=True):
                    if adjacent:
                        tags.append(chapter_tag(book_id, adjacent["chapter"]))
        tags.append(meta_tag(book_id))
        return self.enqueue_cdn_purge(tags)

    def enqueue_book_purge(self, book_id) -> int:
        """Anything for this book may have changed: every chapter, the book
        page, and the Library (a cover, a title, visibility)."""
        return self.enqueue_cdn_purge([book_tag(book_id), LIBRARY_TAG])

    def pending_cdn_purges(self, limit: int = 1000) -> list:
        """Queued rows, oldest first: [(id, tag), ...]."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, tag FROM cdn_purge_queue ORDER BY id LIMIT ?",
                           (int(limit),))
            return [(int(r[0]), r[1]) for r in cursor.fetchall()]

    def clear_cdn_purges(self, tags, max_id: int) -> int:
        """Remove rows for these tags up to ``max_id`` (a row queued after
        the purge request was built must stay for the next one)."""
        tags = list(dict.fromkeys(tags or ()))
        removed = 0
        with self._conn() as conn:
            cursor = conn.cursor()
            for i in range(0, len(tags), 200):
                batch = tags[i:i + 200]
                marks = ",".join("?" * len(batch))
                cursor.execute(
                    f"DELETE FROM cdn_purge_queue WHERE id <= ? AND tag IN ({marks})",
                    (int(max_id), *batch))
                removed += cursor.rowcount or 0
        return removed

    def chapters_published_between(self, start_iso: str, end_iso: str) -> list:
        """Chapters whose publish time passed in (start, end] — scheduled
        chapters going live, which no write announces: [(book_id, n), ...]."""
        with self._conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT book_id, chapter_number FROM chapters "
                "WHERE published_at > ? AND published_at <= ?",
                (start_iso, end_iso))
            return [(int(r[0]), int(r[1])) for r in cursor.fetchall()]
