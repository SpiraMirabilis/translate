"""Cloudflare edge-cache policy for the public reader.

Origin headers decide everything; the zone's "reader" Cache Rule only makes
paths eligible, with Edge TTL = "use cache-control header if present, bypass
cache if not". Three headers carry the policy:

- ``Cloudflare-CDN-Cache-Control`` — the edge TTL. Cloudflare reads it ahead
  of Cache-Control and strips it before the response reaches the browser, so
  browsers keep their own short max-age and revalidate with the ETag (which
  the edge answers with a 304).
- ``Cache-Tag`` — what a purge can name (db/cdn_repo.py enqueues, the admin
  process sends: web/services/cdn_purge.py). Also stripped by Cloudflare.
- Anything under the eligible paths that does not opt in gets
  ``Cloudflare-CDN-Cache-Control: no-store`` (``default_no_store``), so a new
  endpoint is never edge-cached by accident — the EPUB/AZW3 redirects log a
  view per request, comments are per-reader, a 404 must not outlive the
  chapter going live.

TTL by age: a chapter is most likely to be edited right after it is posted,
so the edge TTL grows with the time since it last changed. Every edit also
purges by tag; the ceiling (``cdn_edge_ceiling_seconds``) bounds what a
*missed* purge can cost — an UPDATE in a script that bypasses the repo.

``stale-while-revalidate`` keeps readers from waiting on the origin when a
TTL runs out; ``stale-if-error`` keeps pages up through a public restart
(~20 s of 503s) and a watchdog reboot. Neither may be combined with
``must-revalidate``/``s-maxage``, which turn stale serving off at Cloudflare.

Switches (read live): ``cdn_edge_cache`` (default off) and
``disable_content_cache`` (forces it off).
"""
import datetime

HEADER = "Cloudflare-CDN-Cache-Control"
TAG_HEADER = "Cache-Tag"
NO_STORE = "no-store"

LIBRARY_TAG = "lib"
HTML_TAG = "html"

STALE_WHILE_REVALIDATE = 86400        # 1 day
STALE_IF_ERROR = 7 * 86400            # 1 week

# (younger than N seconds, edge TTL). Older than the last step → the ceiling.
LADDER = (
    (3600, 120),            # < 1 h   → 2 min
    (86400, 900),           # < 1 day → 15 min
    (7 * 86400, 7200),      # < 1 week → 2 h
)
DEFAULT_CEILING = 86400
LIBRARY_TTL = 60            # the Library list and `/`: changes with every chapter anywhere
FEED_TTL = 300
SITE_TTL = 300              # site_info, nu-tags
TERMS_MAX_TTL = 3600        # the glossary is joined live; membership is cached
ABOUT_TTL = 3600

# Paths the zone's Cache Rule makes eligible. Only these get the no-store
# default: elsewhere Cloudflare's extension-based caching (favicon, robots,
# /assets/) must keep working untouched.
ELIGIBLE_PREFIXES = ("/api/public/", "/library/", "/feed")


def book_tag(book_id) -> str:
    return f"b{int(book_id)}"


def chapter_tag(book_id, chapter_number) -> str:
    return f"b{int(book_id)}-c{int(chapter_number)}"


def meta_tag(book_id) -> str:
    return f"b{int(book_id)}-meta"


def enabled() -> bool:
    import settings_store
    return (bool(settings_store.get("cdn_edge_cache", False))
            and not settings_store.get("disable_content_cache", False))


def ceiling() -> int:
    import settings_store
    try:
        value = int(settings_store.get("cdn_edge_ceiling_seconds", DEFAULT_CEILING))
    except (TypeError, ValueError):
        value = DEFAULT_CEILING
    return max(60, value)


def parse_ts(value):
    """A stored timestamp (naive server-local ISO, or tz-aware) as a naive
    local datetime; None when absent or unreadable."""
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        dt = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def content_age(*timestamps, now=None):
    """Seconds since the newest of these timestamps (0 for one in the
    future); None when none is readable."""
    stamps = [t for t in (parse_ts(v) for v in timestamps) if t is not None]
    if not stamps:
        return None
    now = now or datetime.datetime.now()
    return max(0.0, (now - max(stamps)).total_seconds())


def ttl_for_age(age_seconds) -> int:
    """Edge TTL for content last changed `age_seconds` ago. Unknown age gets
    the second step: short enough to be safe, long enough to help."""
    cap = ceiling()
    if age_seconds is None:
        return min(LADDER[1][1], cap)
    for younger_than, ttl in LADDER:
        if age_seconds < younger_than:
            return min(ttl, cap)
    return cap


def edge_value(ttl: int) -> str:
    return (f"max-age={int(ttl)}, stale-while-revalidate={STALE_WHILE_REVALIDATE}, "
            f"stale-if-error={STALE_IF_ERROR}")


def edge_headers(ttl, tags=()) -> dict:
    """The headers that make a response edge-cacheable for `ttl` seconds,
    or the explicit no-store when edge caching is off."""
    if not enabled() or not ttl:
        return {HEADER: NO_STORE}
    out = {HEADER: edge_value(ttl)}
    tags = [t for t in dict.fromkeys(tags) if t]
    if tags:
        out[TAG_HEADER] = ",".join(tags)
    return out


def apply(headers, ttl, tags=()) -> None:
    """Set edge headers on a response's header mapping."""
    for k, v in edge_headers(ttl, tags).items():
        headers[k] = v


def copy_edge_headers(src_headers, dst_headers) -> None:
    """A 304 refreshes the edge's stored copy, and its headers replace the
    stored ones: it must carry the 200's edge policy, or the middleware's
    no-store default would evict the entry on revalidation."""
    for name in (HEADER, TAG_HEADER):
        value = src_headers.get(name)
        if value:
            dst_headers[name] = value


def chapter_ttl(translation_date=None, published_at=None, *, latest=False) -> int:
    """A chapter's edge TTL: by the newer of its last save and its publish
    time. The book's newest published chapter counts as new whatever its age
    — its page gains a "next" link the moment the next chapter goes live."""
    if latest:
        return ttl_for_age(0)
    return ttl_for_age(content_age(translation_date, published_at))


def is_eligible_path(path: str) -> bool:
    return path == "/" or path.startswith(ELIGIBLE_PREFIXES)


def default_no_store(path: str, headers) -> None:
    """Opt-in by default: an eligible response that set no edge policy is
    not stored at the edge."""
    if is_eligible_path(path) and not any(k.lower() == HEADER.lower() for k in headers.keys()):
        headers[HEADER] = NO_STORE
