"""Send queued Cloudflare Cache-Tag purges (admin process only).

Everything that changes public content queues tags in ``cdn_purge_queue``
(db/cdn_repo.py); this thread turns them into purge requests. One sender per
zone matters on the Free plan: tag purges are capped at 5 requests a minute
(bucket 25), 100 tags each. Every ``INTERVAL`` seconds it sends at most one
request holding up to 100 distinct tags — 4 a minute at most — and a 429 or
any failure holds the queue for ``BACKOFF`` seconds. A row is deleted only
after Cloudflare accepted the purge.

It also notices scheduled chapters going live, which no write announces: every
``PUBLISH_POLL`` seconds the chapters whose publish time passed since the last
check get the same tags a save would.

Credentials: ``CF_API_EMAIL`` / ``CF_API_KEY`` (.env, re-read per call) and the
zone in ``CF_ZONE_ID``, else ``R2_ZONE_ID`` (media.boonnovels.org lives in the
same zone as the reader). Without them the queue is discarded, with a warning
at most hourly, so it cannot grow without bound.
"""
import datetime
import logging
import os
import threading
import time

_log = logging.getLogger(__name__)

INTERVAL = 15
BACKOFF = 60
PUBLISH_POLL = 60
MAX_TAGS = 100
TIMEOUT = 10.0
API = "https://api.cloudflare.com/client/v4"


def credentials():
    """(zone, email, key) or None."""
    zone = (os.getenv("CF_ZONE_ID") or os.getenv("R2_ZONE_ID") or "").strip()
    email = os.getenv("CF_API_EMAIL", "").strip()
    key = os.getenv("CF_API_KEY", "").strip()
    if not (zone and email and key):
        return None
    return zone, email, key


def send_purge(body: dict, creds=None, client=None):
    """POST one purge request. Returns (ok, status_code, message)."""
    creds = creds or credentials()
    if not creds:
        return False, 0, "CF_API_EMAIL / CF_API_KEY / zone id not set"
    zone, email, key = creds
    try:
        import httpx
        post = client.post if client is not None else httpx.post
        r = post(f"{API}/zones/{zone}/purge_cache", json=body,
                 headers={"X-Auth-Email": email, "X-Auth-Key": key}, timeout=TIMEOUT)
        try:
            data = r.json()
        except Exception:
            data = {}
        if r.status_code == 200 and data.get("success"):
            return True, 200, ""
        return False, r.status_code, (r.text or "")[:300]
    except Exception as e:
        return False, 0, str(e)


def take_batch(rows, limit=MAX_TAGS):
    """From queued [(id, tag), ...] (oldest first): up to `limit` distinct
    tags, and the highest row id they were read up to."""
    tags = []
    seen = set()
    max_id = 0
    for row_id, tag in rows:
        if tag not in seen:
            if len(tags) >= limit:
                break
            seen.add(tag)
            tags.append(tag)
        max_id = max(max_id, row_id)
    return tags, max_id


class CdnPurger:
    def __init__(self, db, *, interval=INTERVAL, backoff=BACKOFF,
                 publish_poll=PUBLISH_POLL, sender=send_purge, clock=time.monotonic):
        self.db = db
        self.interval = interval
        self.backoff = backoff
        self.publish_poll = publish_poll
        self.sender = sender
        self.clock = clock
        self._hold_until = 0.0
        self._next_publish_check = 0.0
        # A restart may have slept through some publish times; look back.
        self._last_published_scan = (datetime.datetime.now()
                                     - datetime.timedelta(hours=1)).isoformat()
        self._last_creds_warning = 0.0
        self._stop = threading.Event()
        self._thread = None

    # -- lifecycle --------------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="cdn-purge", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception as e:   # never let the thread die
                _log.warning(f"CDN purge tick failed: {e}")

    # -- work -------------------------------------------------------------
    def tick(self):
        self.scan_published()
        return self.drain_once()

    def scan_published(self):
        now_m = self.clock()
        if now_m < self._next_publish_check:
            return 0
        self._next_publish_check = now_m + self.publish_poll
        end = datetime.datetime.now().isoformat()
        live = self.db.chapters_published_between(self._last_published_scan, end)
        self._last_published_scan = end
        by_book = {}
        for book_id, n in live:
            by_book.setdefault(book_id, []).append(n)
        for book_id, nums in by_book.items():
            self.db.enqueue_chapter_purge(book_id, *nums)
        if live:
            _log.info(f"CDN purge: {len(live)} scheduled chapter(s) went live")
        return len(live)

    def drain_once(self):
        """Send at most one purge request. Returns the number of tags purged."""
        if self.clock() < self._hold_until:
            return 0
        rows = self.db.pending_cdn_purges(limit=MAX_TAGS * 20)
        if not rows:
            return 0
        tags, max_id = take_batch(rows)
        creds = credentials()
        if not creds:
            now_m = self.clock()
            if now_m - self._last_creds_warning > 3600 or not self._last_creds_warning:
                _log.warning("CDN purge: no Cloudflare credentials (CF_API_EMAIL/CF_API_KEY/"
                             "CF_ZONE_ID or R2_ZONE_ID) — discarding queued tags")
                self._last_creds_warning = now_m
            self.db.clear_cdn_purges(tags, max_id)
            return 0
        ok, status, message = self.sender({"tags": tags}, creds)
        if ok:
            self.db.clear_cdn_purges(tags, max_id)
            _log.info(f"CDN purge: {len(tags)} tag(s): {', '.join(tags[:8])}"
                      + (" …" if len(tags) > 8 else ""))
            return len(tags)
        self._hold_until = self.clock() + self.backoff
        _log.warning(f"CDN purge failed ({status or 'error'}), retrying in {self.backoff}s: {message}")
        return 0


_purger = None


def start(db):
    """Start the process-wide purger (admin lifespan)."""
    global _purger
    if _purger is None:
        _purger = CdnPurger(db)
    _purger.start()
    return _purger


def stop():
    if _purger:
        _purger.stop()
