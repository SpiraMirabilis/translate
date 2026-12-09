"""
Cover / illustration CDN URL helpers, shared by the admin (web/api/books.py)
and public (web/api/public.py) routers — previously two drifting copies.

All functions take the DatabaseManager explicitly (its .config carries the
Spaces settings); no module globals, so tests can call these directly.
Spaces failures degrade to None/local-file serving, never to a 500.
"""
import os

from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse


def cdn_url(db, rel_path):
    """Versioned CDN URL (…?v=<token>) for a local relative media path, or None
    when Spaces is disabled. The token changes whenever the file is rewritten,
    so a replaced cover is a new URL to every browser and edge cache."""
    if not rel_path:
        return None
    try:
        import spaces
        return spaces.url_for_relpath(db.config, rel_path, versioned=True)
    except Exception:
        return None


def cover_urls(db, book):
    """(cover_url, cover_medium_url, cover_thumb_url) CDN urls, or Nones."""
    if not book.get("cover_image"):
        return None, None, None
    return (
        cdn_url(db, book["cover_image"]),
        cdn_url(db, f"covers/{book['id']}_medium.webp"),
        cdn_url(db, f"covers/{book['id']}_thumb.webp"),
    )


def cover_high_url(db, book):
    """High-res (512x768) cover CDN URL, or None when Spaces is disabled."""
    if not book.get("cover_image"):
        return None
    return cdn_url(db, f"covers/{book['id']}_high.webp")


def attach_cover_urls(db, book):
    """Add cover_url / cover_high_url / cover_medium_url / cover_thumb_url CDN fields in place."""
    if isinstance(book, dict) and book.get("cover_image"):
        book["cover_url"], book["cover_medium_url"], book["cover_thumb_url"] = \
            cover_urls(db, book)
        book["cover_high_url"] = cover_high_url(db, book)
    return book


def illustration_map(db, book_id, *line_lists, fallback_local: bool = False):
    """Map {marker_id: url} for markers in the given content arrays.

    Returns None when Spaces is disabled unless `fallback_local=True` (used by
    SSR chapter pages so crawlers and non-JS clients still see illustrations
    even on local-only deployments).
    """
    try:
        import spaces
        spaces_on = spaces.is_enabled(db.config)
        if not spaces_on and not fallback_local:
            return None
        from illustrations import markers_in
        out = {}
        for lines in line_lists:
            for mid in markers_in(lines or []):
                if mid in out:
                    continue
                row = db.get_book_illustration(book_id, mid)
                if row and row.get("filename"):
                    if spaces_on:
                        out[mid] = spaces.url_for_relpath(db.config, row["filename"],
                                                          versioned=True)
                    else:
                        out[mid] = f"/api/public/books/{book_id}/illustration/{mid}"
        return out or None
    except Exception:
        return None


def attach_illustrations(db, book_id, ch):
    """Add an {marker_id: cdn_url} map to a chapter dict in place (Spaces only)."""
    if isinstance(ch, dict):
        imap = illustration_map(db, book_id, ch.get("content"), ch.get("untranslated"))
        if imap:
            ch["illustrations"] = imap
    return ch


_ALLOWED_MEDIA_DIRS = ("covers", "illustrations")


def _allowed_media_roots(script_dir: str) -> tuple[str, ...]:
    base = os.path.realpath(script_dir)
    return tuple(os.path.realpath(os.path.join(base, d)) for d in _ALLOWED_MEDIA_DIRS)


def _is_within_media_roots(resolved_path: str, script_dir: str) -> bool:
    for root in _allowed_media_roots(script_dir):
        if resolved_path.startswith(root + os.sep):
            return True
    return False


def safe_media_path(script_dir, rel_path):
    """Resolve rel_path strictly under covers/ or illustrations/; raise 404 otherwise.

    Defense-in-depth against a poisoned cover_image / illustrations.filename
    (e.g. '../../.env' or '.env') reaching FileResponse or os.remove.
    """
    if not rel_path or not isinstance(rel_path, str):
        raise HTTPException(status_code=404, detail="File missing.")
    # Reject absolute paths and null bytes up front.
    if os.path.isabs(rel_path) or "\x00" in rel_path:
        raise HTTPException(status_code=404, detail="File missing.")
    try:
        root = os.path.realpath(script_dir)
        candidate = os.path.realpath(os.path.join(root, rel_path))
    except OSError:
        raise HTTPException(status_code=404, detail="File missing.")
    if not _is_within_media_roots(candidate, script_dir):
        raise HTTPException(status_code=404, detail="File missing.")
    return candidate


def cdn_redirect_or_file(db, rel_path, local_filepath, media_type=None, headers=None):
    """Redirect to the CDN object if present, else serve the local file."""
    try:
        import spaces
        cfg = db.config
        if spaces.is_enabled(cfg):
            key = spaces.key_for(cfg, rel_path)
            if spaces.exists(cfg, key):
                url = spaces.public_url(cfg, key)
                if url:
                    redir_headers = {}
                    if headers and "no-store" in str(headers.get("Cache-Control", "")).lower():
                        redir_headers["Cache-Control"] = headers["Cache-Control"]
                    return RedirectResponse(url, status_code=302, headers=redir_headers or None)
    except Exception:
        pass
    # Strict containment check under covers/ or illustrations/ — fail closed on any error.
    try:
        if not local_filepath or "\x00" in str(local_filepath):
            raise HTTPException(status_code=404, detail="File missing.")
        resolved = os.path.realpath(local_filepath)
        if not _is_within_media_roots(resolved, db.config.script_dir):
            raise HTTPException(status_code=404, detail="File missing.")
        local_filepath = resolved
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=404, detail="File missing.")
    if not os.path.exists(local_filepath):
        raise HTTPException(status_code=404, detail="File missing.")
    kwargs = {}
    if media_type:
        kwargs["media_type"] = media_type
    if headers:
        kwargs["headers"] = dict(headers)
    if local_filepath.lower().endswith(".svg"):
        # SVG can carry <script>. <img> embedding still renders with these
        # headers, but direct navigation downloads instead of executing on
        # this origin, and the CSP sandbox kills scripts even if rendered.
        hdrs = kwargs.setdefault("headers", {})
        hdrs["Content-Security-Policy"] = "sandbox; script-src 'none'"
        hdrs["Content-Disposition"] = "attachment"
        hdrs["X-Content-Type-Options"] = "nosniff"
    return FileResponse(local_filepath, **kwargs)
