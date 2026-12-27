"""
Public (unauthenticated) read-only API endpoints for the book reader.

Protected by:
  - Origin/Referer header validation (requests must come from this site)
  - Per-IP rate limiting
"""
import time
import os
import threading
import re
import json
import hashlib
import logging
from datetime import datetime, timezone
from email.utils import format_datetime
from xml.etree import ElementTree as ET
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import Optional

import azw3
import ebook_build
from web import cdn_cache
from web.services import media_urls, public_guard
from web.services.ip import client_ip

_log = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Cache durations (seconds)
# ------------------------------------------------------------------

_CACHE_SHORT   = 5 * 60       # 5 min  — book list, chapter list, book metadata
_CACHE_CONTENT = 60           # 1 min  — chapter content (revalidated, see _chapter_cache)
_CACHE_STATIC  = 24 * 60 * 60 * 30  # 30 day  — cover images


def _cache(response: Response, max_age: int, edge_ttl: int = 0, tags=()):
    # Text/content responses (chapter content, lists, metadata, rss, site info).
    # The admin-controlled "disable content cache" toggle lets corrections to
    # translated chapters reach readers immediately instead of waiting out the TTL.
    # edge_ttl > 0 opts the response into Cloudflare's edge cache (web/cdn_cache.py);
    # without it the public app's middleware marks it no-store at the edge.
    import settings_store
    if settings_store.get("disable_content_cache", False):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    else:
        response.headers["Cache-Control"] = f"public, max-age={max_age}"
    if edge_ttl:
        cdn_cache.apply(response.headers, edge_ttl, tags)


_ETAG_ENCODING_SUFFIX_RE = re.compile(r"[-;](?:gzip|br|zstd|deflate)$")


def _etag_core(tag: str) -> str:
    tag = tag.strip()
    if tag.startswith("W/"):
        tag = tag[2:]
    return _ETAG_ENCODING_SUFFIX_RE.sub("", tag.strip('"'))


def etag_matches(if_none_match: str, etag: str) -> bool:
    """Weak comparison of an If-None-Match header against our ETag.

    Apache's mod_deflate rewrites the ETag of a response it compresses
    ("abc" -> "abc-gzip") and hands the request's If-None-Match to us as the
    client sent it, so a client that got a compressed copy — every browser
    and crawler — echoed a tag that an exact comparison never matched: no
    304 was ever served to them. The encoding suffix is ignored here."""
    if not if_none_match:
        return False
    core = _etag_core(etag)
    return any(t.strip() == "*" or _etag_core(t) == core
               for t in if_none_match.split(",") if t.strip())


def _chapter_cache(request: Request, response: Response, payload: dict,
                   max_age: int = _CACHE_CONTENT, edge_ttl: int = 0, tags=()):
    """Chapter content: a short browser max-age plus an ETag, and — with
    edge_ttl — an age-based Cloudflare edge TTL that edits purge by tag
    (web/cdn_cache.py, db/cdn_repo.py).

    Browsers revalidate after max_age and get a 304 for an unchanged chapter.
    The edge keeps its copy until the TTL runs out or a save purges it. The
    /chapters/batch?nums= URLs can't be purged by tag reliably enough to
    trust (their keys are unbounded), so the batch endpoint passes no
    edge_ttl and stays out of the edge cache.
    """
    import settings_store
    if settings_store.get("disable_content_cache", False):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        return payload

    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    etag = '"%s"' % hashlib.md5(body.encode("utf-8")).hexdigest()
    edge = cdn_cache.edge_headers(edge_ttl, tags) if edge_ttl else {}
    # must-revalidate keeps a shared cache from serving stale. At the edge,
    # stale-while-revalidate is the point, and Cloudflare turns it off when
    # must-revalidate is present — so it is dropped once the edge caches.
    edge_on = edge.get(cdn_cache.HEADER, cdn_cache.NO_STORE) != cdn_cache.NO_STORE
    cc = f"public, max-age={max_age}" + ("" if edge_on else ", must-revalidate")

    if etag_matches(request.headers.get("if-none-match", ""), etag):
        return Response(status_code=304,
                        headers={"ETag": etag, "Cache-Control": cc, **edge})

    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = cc
    for k, v in edge.items():
        response.headers[k] = v
    return payload


def _media_cache_headers(max_age: int) -> dict:
    """Cache-Control headers for high-byte media (covers, illustrations, EPUBs).
    Gated by a separate toggle from text content so flipping the content cache
    doesn't force readers to re-download media that rarely changes."""
    import settings_store
    if settings_store.get("disable_media_cache", False):
        return {"Cache-Control": "no-store, max-age=0"}
    return {"Cache-Control": f"public, max-age={max_age}"}


# Belt-and-braces with robots.txt (see web/app_factory.py): a crawler that
# ignores the Disallow rules, or follows a link from somewhere else, still
# gets told not to index the ebook. Sent on the CDN redirect too, since the
# Spaces response carries no header of ours.
_EBOOK_NO_INDEX = {"X-Robots-Tag": "noindex, nofollow"}


def _ebook_headers(max_age: int) -> dict:
    return {**_media_cache_headers(max_age), **_EBOOK_NO_INDEX}

router = APIRouter(prefix="/api/public")

_db = None
_config = None
_view_logger = None


def init(db_manager, config=None, view_logger=None):
    global _db, _config, _view_logger
    _db = db_manager
    _config = config
    _view_logger = view_logger


def _log_view(book_id: int, chapter_number: int, ip: str):
    """Buffered when the ViewLogger is wired (production), direct otherwise."""
    if _view_logger:
        _view_logger.log_view(book_id, chapter_number, ip)
    else:
        _db.log_reader_view(book_id, chapter_number, ip)


def _bump_book_view(book_id: int):
    if _view_logger:
        _view_logger.bump_book(book_id)
    else:
        _db.increment_book_view_count(book_id)


# ------------------------------------------------------------------
# Spaces / CDN helpers — shared with the admin router
# (web/services/media_urls.py); thin delegates keep call sites unchanged.
# ------------------------------------------------------------------

def _cdn_url(rel_path):
    return media_urls.cdn_url(_db, rel_path)


def _cover_urls(book):
    return media_urls.cover_urls(_db, book)


def _cover_high_url(book):
    return media_urls.cover_high_url(_db, book)


def _illustration_map(book_id, *line_lists):
    return media_urls.illustration_map(_db, book_id, *line_lists)


def _cdn_redirect_or_file(rel_path, local_filepath, headers=None):
    return media_urls.cdn_redirect_or_file(_db, rel_path, local_filepath,
                                           headers=headers or {})


def _public_site_name() -> str:
    import settings_store
    default = _config.public_site_name if _config else "Boonnovels"
    return settings_store.get("public_site_name", default) or default


def _admin_site_name() -> str:
    import settings_store
    default = _config.site_name if _config else "T9"
    return settings_store.get("site_name", default) or default


def public_site_info() -> dict:
    """Branding + public feature flags shared by GET /api/public/site_info and
    inlined #site-data on SSR pages so first paint needs no extra XHR."""
    import settings_store
    from web import seo_html as _seo_html
    return {
        "site_name": _admin_site_name(),
        "public_site_name": _public_site_name(),
        "library_title": _seo_html.library_title(
            _public_site_name(), settings_store.get("library_title", "") or ""),
        "azw3_available": azw3.is_available(),
        # Read live: a Settings change reaches the public process without a restart.
        "nu_forum_username": settings_store.get("nu_forum_username", "") or "",
        "error_reports_enabled": bool(settings_store.get("error_reports_enabled", True)),
        # The reader's old domain, for the "bring your progress over" offer.
        "previous_site_url": settings_store.get("previous_site_url", "") or "",
        # About page contact lines (blank = hidden).
        "contact_email": settings_store.get("contact_email", "") or "",
        "abuse_email": settings_store.get("abuse_email", "") or "",
    }


@router.get("/site_info")
def site_info(response: Response):
    _cache(response, _CACHE_SHORT, cdn_cache.SITE_TTL)
    return public_site_info()


@router.get("/nu-tags.json")
def nu_tags(request: Request):
    """NovelUpdates' genres and tags as of the NU lane's last vocabulary fetch
    (logs/nu_vocabulary.json, refreshed weekly by the scrape worker)."""
    import nu_sync
    text = nu_sync.public_vocab_json()
    if text is None:
        raise HTTPException(status_code=404, detail="NovelUpdates vocabulary not fetched yet")
    etag = '"%s"' % hashlib.md5(text.encode("utf-8")).hexdigest()
    headers = {"ETag": etag,
               "Content-Disposition": 'inline; filename="nu_tags.json"'}
    if etag_matches(request.headers.get("if-none-match", ""), etag):
        resp = Response(status_code=304, headers=headers)
    else:
        resp = Response(text, media_type="application/json", headers=headers)
    _cache(resp, _CACHE_SHORT, cdn_cache.SITE_TTL)
    return resp


# ------------------------------------------------------------------
# Rate limiting + Origin/Referer guard (shared, web/services/public_guard.py)
# ------------------------------------------------------------------

# Rate limiting on public reader endpoints is disabled for now (limit=0) so
# crawlers (e.g. Googlebot) never hit 429s during rendering; origin_check still
# runs, and setting a positive limit re-enables the sliding window immediately.
_public_limiter = public_guard.SlidingWindowLimiter(60, 0)
_expensive_limiter = public_guard.SlidingWindowLimiter(60, 0)


_BOT_UA_RE = re.compile(
    r"bot|crawl|spider|slurp|inspectiontool|googleother|mediapartners|"
    r"apis-google|adsbot|bingpreview|applebot|facebookexternalhit|"
    r"discordbot|twitterbot|whatsapp|telegrambot|headlesschrome|lighthouse",
    re.IGNORECASE,
)


def _is_crawler(request: Request) -> bool:
    ua = request.headers.get("user-agent") or ""
    return bool(_BOT_UA_RE.search(ua))


def _guard(request: Request):
    public_guard.guard(request, _public_limiter)


def _guard_open(request: Request):
    """Rate-limit hook without Origin/Referer rejection: for feeds and public
    images that external readers, search engines, and cross-site links fetch."""
    _public_limiter.check(client_ip(request))


def _guard_expensive(request: Request):
    _guard(request)
    _expensive_limiter.check(client_ip(request))


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

_VALID_SORTS = {'popular', 'trending', 'title', 'updated', 'newly_added'}
# Public 'updated' means "newest published chapter", not books.modified_date
# (which every substitution sweep bumps). 'trending' is sorted here, after the
# fetch, from the recent-views map.
_REPO_SORT = {'updated': 'published', 'trending': 'popular'}

TRENDING_DAYS = 30
_TRENDING_TTL = 300  # seconds; matches _CACHE_SHORT
_TRENDING_RETRY_BACKOFF = 30  # seconds before retrying after a DB failure
_trending_memo = {"at": 0.0, "views": None}
_trending_refreshing = threading.Lock()


def _refresh_recent_views():
    try:
        try:
            views = _db.recent_book_views(TRENDING_DAYS, raise_on_error=True)
        except TypeError:
            views = _db.recent_book_views(TRENDING_DAYS)
        _trending_memo["views"] = views
        _trending_memo["at"] = time.monotonic()
    except Exception:
        # Preserve the last good counts and back off so a flaky DB doesn't
        # spawn a refresh thread on every single request.
        _trending_memo["at"] = time.monotonic() - _TRENDING_TTL + _TRENDING_RETRY_BACKOFF
    finally:
        _trending_refreshing.release()


def _recent_views():
    """{book_id: views in the last TRENDING_DAYS}, memoised per process.

    Stale-while-revalidate: once a value exists, an expired memo is returned
    as-is and refreshed on a background thread, so no Library request waits
    on the GROUP BY. Only the process's very first call computes inline
    (~50ms with idx_reader_log_viewed_book; it was ~1s without).
    """
    views = _trending_memo["views"]
    if views is None:
        with _trending_refreshing:
            views = _trending_memo["views"]
            if views is None:
                views = _db.recent_book_views(TRENDING_DAYS)
                _trending_memo["views"] = views
                _trending_memo["at"] = time.monotonic()
        return views
    if (time.monotonic() - _trending_memo["at"] > _TRENDING_TTL
            and _trending_refreshing.acquire(blocking=False)):
        try:
            threading.Thread(target=_refresh_recent_views, daemon=True,
                             name="trending-refresh").start()
        except Exception:
            _trending_refreshing.release()
    return _trending_memo["views"]


@router.get("/books")
def list_books(request: Request, response: Response, sort: str = 'popular'):
    _guard(request)
    _cache(response, _CACHE_SHORT, cdn_cache.LIBRARY_TTL, [cdn_cache.LIBRARY_TAG])
    return public_book_list(sort)


_LIST_DESCRIPTION_MAX = 320


def _truncate_blurb(text, limit: int = _LIST_DESCRIPTION_MAX):
    """Shorten book synopses for the Library list payload (~165 KB saved across
    ~170 books); full descriptions stay on /api/public/books/{id}."""
    if not text or len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return (cut or text[: limit - 1]).rstrip(" ,;:-") + "…"


def _nu_alias(book) -> str | None:
    """books.nu_title when it differs from our title (case-insensitive), else None."""
    nu = (book.get("nu_title") or "").strip()
    if not nu or nu.casefold() == (book.get("title") or "").strip().casefold():
        return None
    return nu


def _unfinished_books(book_id: int = None) -> set:
    """Book ids whose translation isn't done: new chapters still queued, or
    (completed books) a source TOC that runs well past our last chapter."""
    return _db.books_awaiting_translation(book_id) | _db.completed_books_short_of_source(book_id)


def public_status(book: dict, unfinished) -> str:
    """The status readers see. books.status describes the original, so a
    completed book shows as ongoing while its translation is `unfinished`
    (a set from _unfinished_books)."""
    status = book.get("status") or "ongoing"
    return "ongoing" if status == "completed" and book["id"] in unfinished else status


def public_book_list(sort: str = 'popular') -> dict:
    """The Library payload, `{"books": [...]}` — public books, public fields.

    Shared by GET /api/public/books and the /library shell, which inlines the
    default sort's payload so the page renders without a second round trip.
    """
    if sort not in _VALID_SORTS:
        sort = 'popular'
    books = _db.list_books(order_by=_REPO_SORT.get(sort, sort))
    latest = _db.latest_published_chapters()
    recent = _recent_views()
    unfinished = _unfinished_books()
    # Return only public-facing fields, filtered to public books
    out = []
    for b in books:
        if not b.get("is_public", True):
            continue
        cover_url, cover_medium_url, cover_thumb_url = _cover_urls(b)
        cover_high_url = _cover_high_url(b)
        latest_ch = latest.get(b["id"])
        out.append({
            "id": b["id"],
            "title": b["title"],
            "source_title": b.get("source_title"),
            # NU's name for the series, only where it isn't ours — the Library
            # search box matches it (readers arrive knowing NU's title).
            "nu_title": _nu_alias(b),
            "author": b.get("author"),
            "description": _truncate_blurb(b.get("description")),
            "cover_image": b.get("cover_image"),
            "cover_url": cover_url,
            "cover_high_url": cover_high_url,
            "cover_medium_url": cover_medium_url,
            "cover_thumb_url": cover_thumb_url,
            # Public counts/dates exclude drafts and not-yet-due scheduled chapters
            "chapter_count": b.get("published_chapter_count", 0),
            "total_source_chapters": b.get("total_source_chapters"),
            "status": public_status(b, unfinished),
            "source_language": b.get("source_language"),
            "tags": b.get("tags") or [],
            "created_date": b.get("created_date"),
            "last_chapter_date": b.get("last_published_date"),
            "latest_chapter": latest_ch["chapter"] if latest_ch else None,
            "latest_chapter_title": latest_ch["title"] if latest_ch else None,
            "recent_views": recent.get(b["id"], 0),
        })
    if sort == 'trending':
        out.sort(key=lambda b: (-b["recent_views"], (b["title"] or "").lower()))
    return {"books": out}


def _get_public_book(book_id: int):
    """Fetch a book and verify it's public, or raise 404."""
    book = _db.get_book(book_id=book_id)
    if not book or not book.get("is_public", True):
        raise HTTPException(status_code=404, detail="Book not found")
    return book


def shape_public_book(book: dict) -> dict:
    """Public book detail payload, shared by GET /api/public/books/{id} and
    inlined shell data (#book-data / #chapter-data)."""
    cover_url, cover_medium_url, cover_thumb_url = _cover_urls(book)
    cover_high_url = _cover_high_url(book)
    return {
        "id": book["id"],
        "comments_enabled": bool(book.get("comments_enabled", True)),
        "title": book["title"],
        "source_title": book.get("source_title"),
        # NU's name for the series, where it isn't ours ("also known as").
        "nu_title": book.get("nu_title"),
        "author": book.get("author"),
        "description": book.get("description"),
        "cover_image": book.get("cover_image"),
        "cover_url": cover_url,
        "cover_high_url": cover_high_url,
        "cover_medium_url": cover_medium_url,
        "cover_thumb_url": cover_thumb_url,
        "source_language": book.get("source_language"),
        "total_source_chapters": book.get("total_source_chapters"),
        "status": public_status(book, _unfinished_books(book["id"])),
        "view_count": book.get("view_count", 0),
        "tags": book.get("tags") or [],
        **public_sources(book),
    }


def public_sources(book: dict) -> dict:
    """Where the book comes from, for the book page's Source panel: the
    original publication (books.original_url) and the confirmed sources we
    translate from, primary first. Candidates and rejected sources never
    leave the admin; neither list exists for an original work."""
    from scrape_sync import site_of
    if book.get("is_original"):
        return {"original_url": None, "original_site": None, "sources": []}
    original = (book.get("original_url") or "").strip() or None
    # update_book keeps the original out of the source list (never scraped).
    sources = [{"url": u, "site": site_of(u)} for u in (book.get("source_urls") or []) if u]
    return {"original_url": original,
            "original_site": site_of(original) if original else None,
            "sources": sources}


def book_edge(book: dict):
    """Edge TTL + tags for a book's metadata (book JSON, chapter list, book
    page): by how recently the book changed. Every chapter save and publish
    purges the book's meta tag, so this only bounds a missed purge."""
    ttl = cdn_cache.ttl_for_age(cdn_cache.content_age(book.get("modified_date")))
    return ttl, [cdn_cache.book_tag(book["id"]), cdn_cache.meta_tag(book["id"])]


@router.get("/books/{book_id}")
def get_book(book_id: int, request: Request, response: Response):
    _guard(request)
    book = _get_public_book(book_id)
    _cache(response, _CACHE_SHORT, *book_edge(book))
    # Views are counted by the POST beacon below, not here: this GET is
    # edge-cached, and the book page usually arrives with its data inlined
    # and never calls it at all.
    return shape_public_book(book)


@router.post("/books/{book_id}/view", status_code=204)
def record_book_view(book_id: int, request: Request):
    """A visit to a book's page (BookDetail beacons on mount). A POST, so it
    is never answered from a cache; repeat visits are the ViewLogger's
    business. Known crawlers are not counted."""
    _guard(request)
    _get_public_book(book_id)
    if not _is_crawler(request):
        _bump_book_view(book_id)


@router.get("/books/{book_id}/chapters")
def list_chapters(book_id: int, request: Request, response: Response,
                        limit: Optional[int] = None, offset: int = 0, include_ids: bool = False):
    _guard(request)
    book = _get_public_book(book_id)
    _cache(response, _CACHE_SHORT, *book_edge(book))
    if limit is not None:
        limit = max(1, min(int(limit), 5000))
    if hasattr(_db, "list_chapter_titles"):
        chapters = _db.list_chapter_titles(book_id, limit=limit, offset=max(0, int(offset)),
                                           published_only=True, **({"include_ids": True} if include_ids else {}))
        return {"chapters": chapters}
    chapters = _db.list_chapters(book_id, limit=limit, offset=max(0, int(offset)),
                                 published_only=True)
    return {"chapters": [
        {"chapter": c["chapter"], "title": c.get("title")}
        for c in chapters
    ]}


def shape_public_chapter(ch: dict, book_id: int = None,
                         include_untranslated: bool = True) -> dict:
    from web.seo_html import strip_leading_heading
    content = strip_leading_heading(ch.get("content", []))
    result = {
        "chapter": ch["chapter"],
        "title": ch.get("title"),
        "content": content,
    }
    if ch.get("id") is not None:
        result["id"] = ch["id"]
    src_lines = None
    if ch.get("untranslated"):
        # Strip only a LEADING heading line, mirroring the translated side —
        # filtering every '#' line shifted the 1:1 line pairing that the
        # reader's "Both" display mode depends on.
        lines = list(ch["untranslated"])
        from source_heading import is_source_heading
        if lines and is_source_heading(lines[0]) and len(content) < len(ch.get("content") or []):
            lines = lines[1:]
        if lines:
            src_lines = lines
            result["has_source"] = True
            if include_untranslated:
                result["untranslated"] = lines
    # CDN URLs for any in-chapter illustrations (omitted when Spaces disabled).
    if book_id is not None:
        imap = _illustration_map(book_id, content, src_lines)
        if imap:
            result["illustrations"] = imap
    return result


_shape_public_chapter = shape_public_chapter


_BATCH_MAX = 10


@router.get("/books/{book_id}/chapters/batch")
def get_chapters_batch(book_id: int, nums: str, request: Request, response: Response):
    _guard(request)
    _get_public_book(book_id)
    try:
        wanted = [int(n) for n in nums.split(",") if n.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="nums must be comma-separated integers")
    if not wanted:
        return _chapter_cache(request, response, {"chapters": []})
    if len(wanted) > _BATCH_MAX:
        raise HTTPException(status_code=400, detail=f"At most {_BATCH_MAX} chapters per batch")
    out = []
    for ch in _db.get_chapters_bulk(book_id, wanted, include_untranslated=True,
                                    published_only=True):
        out.append(_shape_public_chapter(ch, book_id))
    return _chapter_cache(request, response, {"chapters": out})


@router.get("/books/{book_id}/chapters/{chapter_number}")
def get_chapter(book_id: int, chapter_number: int, request: Request, response: Response):
    _guard(request)
    _get_public_book(book_id)
    ch = _db.get_chapter(book_id=book_id, chapter_number=chapter_number,
                         published_only=True)
    if not ch:
        # Without an explicit header, Apache's CacheDefaultExpire would cache
        # this 404 — so a chapter would stay "missing" after it goes live.
        raise HTTPException(status_code=404, detail="Chapter not found",
                            headers={"Cache-Control": "no-store",
                                     cdn_cache.HEADER: cdn_cache.NO_STORE})
    return _chapter_cache(request, response, _shape_public_chapter(ch, book_id),
                          edge_ttl=cdn_cache.chapter_ttl(ch.get("translation_date"),
                                                         ch.get("published_at")),
                          tags=[cdn_cache.book_tag(book_id),
                                cdn_cache.chapter_tag(book_id, chapter_number)])


@router.get("/books/{book_id}/chapters/{chapter_number}/terms")
def get_chapter_terms(book_id: int, chapter_number: int, request: Request, response: Response):
    """The glossary for one chapter — what the reader's "Terms this chapter" panel shows.

    A pure read of the chapter_entities index (written at save time), joined to
    the live entity rows, so a corrected rendering reaches readers as soon as
    the cache expires without anything being reindexed. Notes are point-in-time:
    what the note said at THIS chapter, never what it says now — see
    get_chapter_terms.

    An unindexed chapter returns an empty list rather than 404: the panel is a
    bonus, and a book still waiting on the backfill must not look broken.
    """
    _guard(request)
    _get_public_book(book_id)
    # The glossary rows are joined live (a corrected rendering or note must
    # reach readers), so the edge holds this at most TERMS_MAX_TTL; a save of
    # the chapter purges it with the chapter's tag.
    _cache(response, _CACHE_SHORT, cdn_cache.TERMS_MAX_TTL,
           [cdn_cache.book_tag(book_id), cdn_cache.chapter_tag(book_id, chapter_number)])
    terms = _db.get_chapter_terms(book_id, chapter_number, published_only=True)
    # gendered_categories, not just the per-term gender value: the reader's
    # "characters only" highlight scope is a question about the CATEGORY (does
    # this book track gender for it), and a character whose gender was never
    # filled in carries no gender field to infer it from.
    return {"terms": terms,
            "gendered_categories": _db.get_book_gendered_categories(book_id)}


@router.post("/books/{book_id}/chapters/{chapter_number}/view", status_code=204)
def record_chapter_view(book_id: int, chapter_number: int, request: Request):
    """Record that a reader actually read this chapter.

    Views are NOT logged when chapter content is fetched: the reader prefetches
    the next two chapters (Reader.jsx), so a fetch means "might be read soon",
    and chapter GETs are cacheable, so a cache hit means a real
    read never reaches us at all. The reader beacons this endpoint instead,
    after a dwell on a visible chapter. Uncacheable by virtue of being a POST.

    Repeat views are collapsed by ViewLogger's dedupe window, not here.
    """
    _guard(request)
    _get_public_book(book_id)   # 404s unless the book is publicly visible
    # Reject non-positive sentinels (0/-1 are reserved for EPUB/AZW3 downloads)
    # and verify the chapter exists and is published so bogus chapter numbers
    # cannot forge stats or bypass ViewLogger's per-chapter deduplication.
    if chapter_number <= 0:
        raise HTTPException(status_code=400, detail="Invalid chapter number")
    if not _db.chapter_published_at(book_id, chapter_number):
        raise HTTPException(status_code=404, detail="Chapter not found")
    if not _is_crawler(request):
        _log_view(book_id, chapter_number, client_ip(request))


@router.get("/books/{book_id}/cover")
def get_cover(book_id: int, request: Request):
    _guard_open(request)
    book = _get_public_book(book_id)
    if not book.get("cover_image"):
        raise HTTPException(status_code=404, detail="No cover image")
    filepath = os.path.join(_db.config.script_dir, book["cover_image"])
    return _cdn_redirect_or_file(book["cover_image"], filepath, _media_cache_headers(_CACHE_STATIC))


def _serve_cover_derivative(book_id, kind):
    """Serve a cover derivative (thumb|medium), generating on the fly if missing,
    with CDN redirect + full-cover fallback."""
    import cover_images
    book = _get_public_book(book_id)
    if not book.get("cover_image"):
        raise HTTPException(status_code=404, detail="No cover image")
    path = cover_images.ensure_derivative(_db.config, book, kind)
    if not path:
        filepath = os.path.join(_db.config.script_dir, book["cover_image"])
        return _cdn_redirect_or_file(book["cover_image"], filepath, _media_cache_headers(_CACHE_STATIC))
    return _cdn_redirect_or_file(
        cover_images.derivative_relpath(book_id, kind), path, _media_cache_headers(_CACHE_STATIC)
    )


@router.get("/books/{book_id}/cover/thumb")
def get_cover_thumb(book_id: int, request: Request):
    _guard_open(request)
    return _serve_cover_derivative(book_id, "thumb")


@router.get("/books/{book_id}/cover/medium")
def get_cover_medium(book_id: int, request: Request):
    _guard_open(request)
    return _serve_cover_derivative(book_id, "medium")


@router.get("/books/{book_id}/cover/high")
def get_cover_high(book_id: int, request: Request):
    _guard_open(request)
    return _serve_cover_derivative(book_id, "high")


@router.get("/books/{book_id}/illustration/{marker_id}")
def get_illustration(book_id: int, marker_id: str, request: Request):
    """Serve an in-chapter illustration referenced by ⟦IMG:<marker_id>⟧."""
    _guard_open(request)
    if not re.fullmatch(r"[0-9a-f]{4,}", marker_id or ""):
        raise HTTPException(status_code=400, detail="Invalid illustration id")
    _get_public_book(book_id)  # 404s if book missing / not public
    row = _db.get_book_illustration(book_id, marker_id, published_only=True)
    if not row or not row.get("filename"):
        raise HTTPException(status_code=404, detail="Illustration not found")
    filepath = os.path.join(_db.config.script_dir, row["filename"])
    return _cdn_redirect_or_file(row["filename"], filepath, _media_cache_headers(_CACHE_STATIC))


def _epub_version_basis(book_id: int, book: dict):
    """Version basis for cached artifacts (see DatabaseManager.ebook_version_basis):
    the newest of modified_date, ebook_invalidated_at and the latest publish
    time already passed. Returns (version_basis, latest_published)."""
    return _db.ebook_version_basis(book_id, book)


# Per format: (cache-file extension, Spaces key builder, media type, view-log chapter
# number — 0 = EPUB download, -1 = AZW3, distinct so stats can tell them apart).
_EBOOK_FORMATS = {
    "epub": ("epub", "epub_key", "application/epub+zip", 0),
    "azw3": ("azw3", "azw3_key", "application/x-mobi8-ebook", -1),
}


def _ebook_cache_path(book_id: int, fmt: str) -> str:
    return os.path.join(_db._epub_cache_dir(), f"{book_id}.{_EBOOK_FORMATS[fmt][0]}")


def _cdn_key_if_present(book_id: int, fmt: str, version_basis):
    """Spaces key holding this format at `version_basis`, or None (Spaces off,
    not uploaded, or the check failed — a failed check must not block serving)."""
    if version_basis is None:
        return None
    try:
        import spaces
        if not spaces.is_enabled(_db.config):
            return None
        key = ebook_build.spaces_key(_db.config, book_id, fmt, version_basis)
        return key if spaces.exists(_db.config, key) else None
    except Exception:
        return None


def _servable_ebook(book_id: int, fmt: str, version_basis):
    """Where the newest artifact we already have lives, without building.

    Returns (kind, target, stale) — kind "cdn" (target = Spaces key) or "file"
    (target = local path) — or None when nothing exists yet. Ladder:
      1. the current version on the CDN;
      2. the version the local stamp records, on the CDN — a stale copy that
         prewarm hasn't replaced yet (its prune only runs after the new upload,
         so the old key outlives the window);
      3. the local file, whatever its stamp says (Spaces off, a legacy unstamped
         file, or an upload that failed). With Spaces on the local copy is
         deleted once its upload is confirmed (ebook_build.offload), so this
         rung is normally empty there; the stamp survives to drive rung 2.
    """
    key = _cdn_key_if_present(book_id, fmt, version_basis)
    if key:
        return "cdn", key, False
    path = _ebook_cache_path(book_id, fmt)
    served = ebook_build.served_version(path)
    stale = served != str(version_basis or "")
    if served is not None and stale:
        key = _cdn_key_if_present(book_id, fmt, served)
        if key:
            return "cdn", key, True
    if os.path.exists(path):
        return "file", path, stale
    return None


def _ebook_response(book_id: int, book: dict, fmt: str, kind: str, target: str, ip):
    _log_view(book_id, _EBOOK_FORMATS[fmt][3], ip)
    if kind == "cdn":
        import spaces
        from fastapi.responses import RedirectResponse
        url = spaces.public_url(_db.config, target)
        if not url:
            raise HTTPException(status_code=503, detail="CDN URL not configured")
        return RedirectResponse(url, status_code=302, headers=_EBOOK_NO_INDEX)
    return FileResponse(
        target,
        media_type=_EBOOK_FORMATS[fmt][2],
        filename=ebook_build.download_name(book, book_id, _EBOOK_FORMATS[fmt][0]),
        headers=_ebook_headers(_CACHE_SHORT),
    )


def _build_public_epub_locked(book_id: int, book: dict, version_basis) -> str:
    """Build the book's published-only EPUB onto its cache path unless the file
    there is already current, and return the path. Caller holds the book's EPUB
    lock. Raises HTTPException on generation failure / no chapters."""
    cached_path = _ebook_cache_path(book_id, "epub")
    if ebook_build.is_current(cached_path, version_basis):
        return cached_path

    from output_formatter import OutputFormatter

    # Need translator config for OutputFormatter — get it from the init-time db manager
    formatter = OutputFormatter(_db.config, _db.logger)
    book_info = {
        "id": book_id,
        "title": book.get("title", "Unknown"),
        "author": book.get("author") or "Translator",
        "language": book.get("language") or "en",
    }
    if book.get("cover_image"):
        cover_full = os.path.join(_db.config.script_dir, book["cover_image"])
        if os.path.exists(cover_full):
            book_info["cover_image"] = cover_full

    all_chapters = [
        {
            "chapter": ch["chapter"],
            "title": ch.get("title") or f"Chapter {ch['chapter']}",
            "content": ch.get("content", []),
        }
        for ch in _db.get_chapters_bulk(book_id, published_only=True)
    ]
    if not all_chapters:
        raise HTTPException(status_code=404, detail="No chapters available")

    # Build directly onto the cache path (atomic tmp+replace inside).
    output_path = formatter.save_book_as_epub(all_chapters, book_info,
                                              output_path=cached_path)
    if not output_path or not os.path.exists(cached_path):
        raise HTTPException(status_code=500, detail="Failed to generate EPUB")
    ebook_build.write_stamp(cached_path, version_basis)
    from db.releases import record_epub
    record_epub(_db, book_id, all_chapters, version_basis)
    return cached_path


def _build_and_offload(book_id: int, book: dict, fmt: str, version_basis):
    """Last-resort on-demand build, for a book with no servable copy at all.
    Returns (kind, target) for _ebook_response: the CDN key once the artifact
    is uploaded and confirmed (the local file is then deleted — Spaces holds
    the only copy), else the local file (Spaces off, or the upload failed).

    Locks: the per-book EPUB lock, then (AZW3) the AZW3 lock inside it — the
    conversion reads the EPUB from disk, and holding the EPUB lock is what
    stops a concurrent build from offloading it mid-conversion. The loser of a
    build race re-checks the CDN first and redirects to the winner's upload
    instead of building again.
    """
    cache_dir = _db._epub_cache_dir()
    with ebook_build.book_lock(cache_dir, book_id):
        key = _cdn_key_if_present(book_id, fmt, version_basis)
        if key:
            return "cdn", key
        epub_path = _build_public_epub_locked(book_id, book, version_basis)
        if fmt == "epub":
            key = ebook_build.offload(_db.config, book_id, "epub", epub_path,
                                      version_basis, logger=_db.logger, book=book)
            return ("cdn", key) if key else ("file", epub_path)

        # AZW3: the EPUB is mirrored too (it's current and already built) but
        # kept on disk until the conversion is done (always dropped in finally).
        epub_key = ebook_build.offload(_db.config, book_id, "epub", epub_path,
                                       version_basis, drop=False, logger=_db.logger,
                                       book=book)
        azw3_path = _ebook_cache_path(book_id, "azw3")
        try:
            with ebook_build.book_lock(cache_dir, f"{book_id}-azw3"):
                if not ebook_build.is_current(azw3_path, version_basis):
                    if not azw3.convert_epub_to_azw3(epub_path, azw3_path, _db.logger):
                        raise HTTPException(status_code=500, detail="Failed to generate AZW3")
                    ebook_build.write_stamp(azw3_path, version_basis)
                key = ebook_build.offload(_db.config, book_id, "azw3", azw3_path,
                                          version_basis, logger=_db.logger, book=book)
        finally:
            if epub_key:
                ebook_build.drop_local(epub_path)
        return ("cdn", key) if key else ("file", azw3_path)


@router.get("/books/{book_id}/epub")
def download_epub(book_id: int, request: Request):
    """Download the public book's EPUB: the current version if it's built, else
    the newest stale copy (prewarm_ebooks.py replaces it once the book settles,
    or within its staleness ceiling while it keeps changing). Generated on
    demand only when no copy exists at all."""
    _guard_expensive(request)
    book = _get_public_book(book_id)

    ip = client_ip(request)
    version_basis, _latest_published = _epub_version_basis(book_id, book)

    found = _servable_ebook(book_id, "epub", version_basis)
    if found:
        kind, target, _stale = found
        return _ebook_response(book_id, book, "epub", kind, target, ip)

    kind, target = _build_and_offload(book_id, book, "epub", version_basis)
    return _ebook_response(book_id, book, "epub", kind, target, ip)


@router.get("/books/{book_id}/azw3")
def download_azw3(book_id: int, request: Request):
    """Download the public book's AZW3 (Kindle) file.

    Served exactly like the EPUB — current version, else the newest stale copy.
    A conversion takes minutes on a big book (longer than Cloudflare holds the
    request), so building here is the last resort for a book that has never
    had one; prewarm owns keeping it current."""
    _guard_expensive(request)
    book = _get_public_book(book_id)

    if not azw3.is_available():
        raise HTTPException(status_code=503, detail="AZW3 conversion not available")

    ip = client_ip(request)
    version_basis, _latest_published = _epub_version_basis(book_id, book)

    found = _servable_ebook(book_id, "azw3", version_basis)
    if found:
        kind, target, _stale = found
        return _ebook_response(book_id, book, "azw3", kind, target, ip)

    kind, target = _build_and_offload(book_id, book, "azw3", version_basis)
    return _ebook_response(book_id, book, "azw3", kind, target, ip)


@router.get("/books/{book_id}/azw3/status")
def azw3_status(book_id: int, request: Request, response: Response):
    """Whether an AZW3 can be served right away (`cached`) or would be generated
    on demand (slow). `stale` means the copy served is a version behind — still
    instant, just missing the latest edits until prewarm catches up. Never
    triggers a build — lets the reader warn the user before a multi-minute wait.
    `available` is False when conversion isn't installed at all."""
    _guard(request)
    response.headers["Cache-Control"] = "no-store"  # must reflect live cache state
    book = _get_public_book(book_id)
    if not azw3.is_available():
        return {"available": False, "cached": False, "stale": False}
    version_basis, _ = _epub_version_basis(book_id, book)
    found = _servable_ebook(book_id, "azw3", version_basis)
    return {"available": True, "cached": bool(found), "stale": bool(found and found[2])}


class PublicSearchRequest(BaseModel):
    query: str


@router.post("/books/{book_id}/search")
def search_book(book_id: int, req: PublicSearchRequest, request: Request):
    _guard_expensive(request)
    _get_public_book(book_id)
    if not req.query or len(req.query) < 2:
        return {"results": [], "total_matches": 0}
    results = _db.search_book_chapters(book_id, req.query, scope="translated", is_regex=False,
                                       published_only=True)
    total = sum(r["match_count"] for r in results)
    return {"results": results, "total_matches": total}


# ------------------------------------------------------------------
# RSS feed — recently translated chapters
# ------------------------------------------------------------------

_FEED_DEFAULT_LIMIT = 100
_FEED_MAX_LIMIT = 400
# ?around=N window for the per-book feed: chapters N-50 .. N+100. Wide on
# purpose — feed readers (e.g. Novel Updates) discover the feed from a
# chapter URL, and a recency-only feed may already have scrolled past the
# chapters the reader still needs to pick up.
_FEED_AROUND_BEFORE = 50
_FEED_AROUND_AFTER = 100
_ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", _ATOM_NS)


_XML10_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _xml_safe(text) -> str:
    return _XML10_ILLEGAL_RE.sub("", str(text or ""))


def _reader_base_url(request: Request) -> str:
    """Base URL for links pointing at the reader SPA.

    READER_BASE_URL wins if set, then SITE_BASE_URL / config (same as sitemap),
    falling back to the request scheme+host for local dev."""
    env = os.getenv("READER_BASE_URL")
    if env:
        return env.rstrip("/")
    try:
        import sitemap as sitemap_builder
        configured = sitemap_builder.resolve_base_url(_config)
        if configured:
            return configured.rstrip("/")
    except Exception:
        pass
    return f"{request.url.scheme}://{request.url.netloc}".rstrip("/")


def _chapter_link(base: str, book_id: int, chapter_number: int) -> str:
    return f"{base}/library/read/{book_id}/{chapter_number}"


def _rfc822(iso_str: Optional[str]) -> str:
    """Convert an ISO-8601-ish translation_date to an RFC 822 string.

    translation_date in the DB looks like '2026-04-23T20:19:46.844657' (naive).
    We treat naive timestamps as UTC for feed purposes. Falls back to 'now'
    on parse failure rather than 500-ing the whole feed."""
    if iso_str:
        try:
            s = iso_str.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return format_datetime(dt)
        except (ValueError, TypeError) as e:
            _log.warning("Could not parse translation_date %r: %s", iso_str, e)
    return format_datetime(datetime.now(timezone.utc))


def _item_description(row: dict) -> str:
    parts = [f"{row['book_title']} — Chapter {row['chapter']}"]
    if row.get("title"):
        parts[0] += f": {row['title']}"
    if row.get("summary"):
        parts.append(row["summary"].strip())
    return "\n\n".join(parts)


def _build_rss(channel_title: str,
               channel_link: str,
               channel_desc: str,
               self_href: str,
               items: list[dict]) -> bytes:
    """Assemble an RSS 2.0 document. items is a list of dicts from
    list_recent_translated_chapters + a precomputed 'link' key."""
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = _xml_safe(channel_title)
    ET.SubElement(channel, "link").text = _xml_safe(channel_link)
    ET.SubElement(channel, "description").text = _xml_safe(channel_desc)
    ET.SubElement(channel, "language").text = "en"
    # The newest item's date, not "now": a feed that changes on every request
    # can never be answered with a 304 and looks new to every poller.
    ET.SubElement(channel, "lastBuildDate").text = (
        _rfc822(items[0].get("translation_date")) if items
        else format_datetime(datetime.now(timezone.utc)))
    ET.SubElement(channel, f"{{{_ATOM_NS}}}link", {
        "rel": "self",
        "type": "application/rss+xml",
        "href": _xml_safe(self_href),
    })

    for row in items:
        item = ET.SubElement(channel, "item")
        title = f"{row['book_title']} — Chapter {row['chapter']}"
        if row.get("title"):
            title += f": {row['title']}"
        ET.SubElement(item, "title").text = _xml_safe(title)
        ET.SubElement(item, "link").text = _xml_safe(row["link"])
        ET.SubElement(item, "guid", {"isPermaLink": "true"}).text = _xml_safe(row["link"])
        ET.SubElement(item, "pubDate").text = _rfc822(row.get("translation_date"))
        ET.SubElement(item, "description").text = _xml_safe(_item_description(row))
        if row.get("book_title"):
            ET.SubElement(item, "category").text = _xml_safe(row["book_title"])
        # NovelUpdates auto-approves a release when a feed item names the
        # series as NU knows it, by category or title. Where NU's name differs
        # from ours, carry it as a second category so the match can happen.
        nu = (row.get("book_nu_title") or "").strip()
        if nu and nu.casefold() != (row.get("book_title") or "").strip().casefold():
            ET.SubElement(item, "category").text = _xml_safe(nu)

    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8")


def _feed_response(xml_bytes: bytes, tags=()) -> Response:
    resp = Response(content=xml_bytes, media_type="application/rss+xml; charset=utf-8")
    _cache(resp, _CACHE_SHORT, cdn_cache.FEED_TTL, tags)
    return resp


def _clamp_limit(limit: int) -> int:
    return max(1, min(limit, _FEED_MAX_LIMIT))


@router.get("/feed.rss")
def global_feed(request: Request, limit: int = _FEED_DEFAULT_LIMIT):
    _guard_open(request)
    limit = _clamp_limit(limit)
    rows = _db.list_recent_translated_chapters(limit=limit)
    base = _reader_base_url(request)
    for r in rows:
        r["link"] = _chapter_link(base, r["book_id"], r["chapter"])
    site = _public_site_name()
    self_href = f"{base}{request.url.path}"
    if limit != _FEED_DEFAULT_LIMIT:
        self_href += f"?limit={limit}"
    xml = _build_rss(
        channel_title=f"{site} — Recently Translated Chapters",
        channel_link=base,
        channel_desc=f"Latest chapters translated on {site}.",
        self_href=self_href,
        items=rows,
    )
    return _feed_response(xml, [cdn_cache.LIBRARY_TAG])


@router.get("/books/{book_id}/feed.rss")
def book_feed(book_id: int, request: Request, limit: int = _FEED_DEFAULT_LIMIT,
              around: Optional[int] = None):
    _guard_open(request)
    book = _get_public_book(book_id)
    limit = _clamp_limit(limit)
    chapter_min = chapter_max = None
    if around is not None:
        chapter_min = around - _FEED_AROUND_BEFORE
        chapter_max = around + _FEED_AROUND_AFTER
        # A recency limit would defeat the window: make sure the whole
        # window fits (still capped by _FEED_MAX_LIMIT).
        limit = _clamp_limit(max(limit, _FEED_AROUND_BEFORE + _FEED_AROUND_AFTER + 1))
    rows = _db.list_recent_translated_chapters(limit=limit, book_id=book_id,
                                               chapter_min=chapter_min,
                                               chapter_max=chapter_max)
    base = _reader_base_url(request)
    for r in rows:
        r["link"] = _chapter_link(base, r["book_id"], r["chapter"])
    site = _public_site_name()
    q = []
    if around is not None:
        q.append(f"around={around}")
    elif limit != _FEED_DEFAULT_LIMIT:
        q.append(f"limit={limit}")
    self_href = f"{base}{request.url.path}" + (f"?{'&'.join(q)}" if q else "")
    xml = _build_rss(
        channel_title=f"{site} — {book['title']}",
        channel_link=f"{base}/library/book/{book_id}",
        channel_desc=f"Latest translated chapters of {book['title']}.",
        self_href=self_href,
        items=rows,
    )
    return _feed_response(xml, [cdn_cache.book_tag(book_id), cdn_cache.meta_tag(book_id)])
