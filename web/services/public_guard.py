"""
Shared guards for the public (unauthenticated) API surface.

Consolidates what were three per-module copies of the same machinery in
web/api/public.py, comments_public.py and recommendations_public.py:

- sliding-window rate limiting, now with stale-key eviction (the old
  copies grew their per-IP dicts without bound for the process lifetime)
- the Origin/Referer speed-bump check
- the TTL'd "human verified" cache used to skip repeat Turnstile prompts

None of this is a security boundary — it blocks casual scripted abuse
while staying transparent to normal visitors.
"""
from collections import OrderedDict
import threading
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from web.services.ip import client_ip


class SlidingWindowLimiter:
    """Per-key sliding-window rate limiter.

    check() raises HTTPException(429) when `key` has made `limit` calls in
    the last `window_seconds`. Stale keys are evicted periodically, and an
    LRU ceiling (`max_keys`) prevents unbounded memory growth or O(N) scan
    storms if >max_keys distinct keys arrive within one window.
    """

    def __init__(self, window_seconds: int, limit: int,
                 detail: str = "Too many requests", prune_every: int = 1000,
                 max_keys: int = 50_000):
        self.window = window_seconds
        self.limit = limit
        self.detail = detail
        self._hits: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()
        self._prune_every = prune_every
        self._max_keys = max_keys
        self._checks = 0
        self._last_prune = 0.0

    def check(self, key: str) -> None:
        if not self.limit or self.limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            self._checks += 1
            if self._checks % self._prune_every == 0:
                self._prune_locked(cutoff, now)
            bucket = [t for t in self._hits.get(key, []) if t > cutoff]
            if len(bucket) >= self.limit:
                self._hits[key] = bucket
                self._hits.move_to_end(key)
                raise HTTPException(status_code=429, detail=self.detail)
            bucket.append(now)
            self._hits[key] = bucket
            self._hits.move_to_end(key)
            if len(self._hits) > self._max_keys:
                if now - self._last_prune >= 1.0:
                    self._prune_locked(cutoff, now)
                while len(self._hits) > self._max_keys:
                    self._hits.popitem(last=False)

    def _prune_locked(self, cutoff: float, now: float) -> None:
        self._last_prune = now
        stale = [k for k, bucket in self._hits.items()
                 if not bucket or bucket[-1] <= cutoff]
        for k in stale:
            del self._hits[k]

    def reset(self) -> None:
        """Clear all state (test hook)."""
        with self._lock:
            self._hits.clear()
            self._checks = 0
            self._last_prune = 0.0


class TTLSet:
    """Set membership that expires after `ttl_seconds`. Falsy keys are never members."""

    def __init__(self, ttl_seconds: int, max_keys: int = 10_000):
        self.ttl = ttl_seconds
        self._max_keys = max_keys
        self._expiry: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()
        self._last_prune = 0.0

    def add(self, key) -> None:
        if not key:
            return
        now = time.monotonic()
        with self._lock:
            self._expiry[key] = now + self.ttl
            self._expiry.move_to_end(key)
            if len(self._expiry) > self._max_keys:
                if now - self._last_prune >= 1.0:
                    self._prune_locked(now)
                while len(self._expiry) > self._max_keys:
                    self._expiry.popitem(last=False)

    def _prune_locked(self, now: float) -> None:
        self._last_prune = now
        stale = [k for k, exp in self._expiry.items() if exp <= now]
        for k in stale:
            del self._expiry[k]

    def __contains__(self, key) -> bool:
        if not key:
            return False
        now = time.monotonic()
        with self._lock:
            exp = self._expiry.get(key)
            if exp is not None and exp > now:
                self._expiry.move_to_end(key)
                return True
            self._expiry.pop(key, None)
            return False


def _origin_pair(url: str):
    """Return normalized (scheme, netloc) for an Origin/Referer header, or None."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme and parsed.netloc:
        return (parsed.scheme.lower(), parsed.netloc.lower())
    return None


def origin_check(request: Request) -> None:
    """
    Reject requests that don't originate from a browser viewing our site.
    This blocks casual scripted access while remaining transparent to
    normal page visitors.  Not a security boundary — just a speed bump.
    """
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    host = (request.headers.get("host") or "").strip().lower()

    # Build set of acceptable (scheme, netloc) pairs from the Host header.
    allowed = {
        ("http", "localhost:5173"),
        ("http", "127.0.0.1:5173"),
        ("http", "localhost:8000"),
        ("http", "127.0.0.1:8000"),
    }
    if host:
        allowed.add(("http", host))
        allowed.add(("https", host))

    # Accept if either Origin or Referer has an exact allowed (scheme, netloc).
    if origin and _origin_pair(origin) in allowed:
        return
    if referer and _origin_pair(referer) in allowed:
        return

    # Also allow if neither header is present (direct browser navigation
    # to JSON endpoint — uncommon but harmless for read-only data)
    if not origin and not referer:
        return

    raise HTTPException(status_code=403, detail="Forbidden")


def guard(request: Request, limiter: SlidingWindowLimiter) -> None:
    """Standard public-endpoint guard: rate limit by client IP, then origin check."""
    limiter.check(client_ip(request))
    origin_check(request)
