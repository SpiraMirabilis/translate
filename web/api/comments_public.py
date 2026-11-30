"""
Public endpoints for chapter comments.

Visibility model (shadowban):
  - status='approved': visible to everyone
  - status='deleted':  visible to everyone, body replaced with '[removed]'
                       so thread structure survives moderation
  - status='pending' / 'blocked': visible only to the original commenter
                       (matched via X-Commenter-UUID header). Spammers
                       don't get retry signal; legitimate authors don't
                       see "pending review" pills on their own posts.

Protections on POST:
  - Origin/Referer guard (transparent to browsers, blocks casual scripting)
  - Per-IP and per-UUID sliding-window rate limits (5/min, 30/hour)
  - Cloudflare Turnstile token verification
  - Per-book comments_enabled toggle
  - Real client IP via CF-Connecting-IP (web/services/ip.py)
  - Optional async AI auto-moderation via BackgroundTasks

The `Vary: X-Commenter-UUID` header on the list response is mandatory —
without it, intermediate caches will leak one user's pending list to
another.
"""

import asyncio
import os
import re
import hmac
import hashlib
import logging
from html import escape as html_escape
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from web.services import automod, public_guard, turnstile
from web.services.email_tokens import verify_unsubscribe_token
from web.services.ip import client_ip
from web.services.notifications import notify_reply

_log = logging.getLogger(__name__)


router = APIRouter(prefix="/api/public/comments")

_db = None
_config = None


def init(db_manager, config=None):
    global _db, _config
    _db = db_manager
    _config = config


# ------------------------------------------------------------------
# Origin / rate-limit / captcha-skip guards (shared, web/services/public_guard.py)
# ------------------------------------------------------------------

_origin_check = public_guard.origin_check

_RATE_DETAIL = "Too many comments. Slow down."
_hits_ip_short   = public_guard.SlidingWindowLimiter(60,   5,  _RATE_DETAIL)
_hits_ip_long    = public_guard.SlidingWindowLimiter(3600, 30, _RATE_DETAIL)
_hits_uuid_short = public_guard.SlidingWindowLimiter(60,   5,  _RATE_DETAIL)
_hits_uuid_long  = public_guard.SlidingWindowLimiter(3600, 30, _RATE_DETAIL)


def _rate_check(ip: str, uuid: str):
    _hits_ip_short.check(ip)
    _hits_ip_long.check(ip)
    _hits_uuid_short.check(uuid)
    _hits_uuid_long.check(uuid)


# Captcha-skip cache: once a UUID has solved Turnstile successfully
# we don't re-prompt for an hour. Trusted UUIDs (those with at least
# one approved comment) skip Turnstile entirely.

_human_verified = public_guard.TTLSet(3600)


def _is_human_verified(uuid: Optional[str]) -> bool:
    return uuid in _human_verified


def _mark_human_verified(uuid: Optional[str]):
    _human_verified.add(uuid)


def _captcha_required_for(uuid: Optional[str]) -> bool:
    """True iff this UUID needs to solve Turnstile to POST."""
    if not uuid:
        return True
    if _db.is_commenter_trusted(uuid):
        return False
    return not _is_human_verified(uuid)


def _viewer_meta(uuid: Optional[str]) -> dict:
    if not uuid:
        return {"is_trusted": False, "captcha_required": True}
    trusted = bool(_db.is_commenter_trusted(uuid))
    return {
        "is_trusted": trusted,
        "captcha_required": False if trusted else not _is_human_verified(uuid),
    }


def _public_book_or_none(book_id: int):
    """Return the book if it exists and is publicly visible, else None.

    Private books must not surface comment threads (or even the fact that
    comments are enabled) on the unauthenticated API.
    """
    book = _db.get_book(book_id=book_id)
    if not book or not book.get("is_public", True):
        return None
    return book


def _chapter_visible_for_comments(book_id: int, chapter_number: int) -> bool:
    """True when the chapter is publicly readable (or is book-level discussion)."""
    # chapter_number 0 is the book-discussion pseudo-chapter; reject negatives.
    if chapter_number < 0:
        return False
    if chapter_number == 0:
        return True
    return bool(_db.get_chapter(book_id=book_id, chapter_number=chapter_number,
                                published_only=True))


# ------------------------------------------------------------------
# Validation
# ------------------------------------------------------------------

UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_uuid(uuid: str) -> str:
    if not uuid or not UUID_RE.match(uuid):
        raise HTTPException(status_code=400, detail="Invalid commenter UUID")
    return uuid.lower()


def _viewer_uuid(header_value: Optional[str]) -> Optional[str]:
    """Permissive: malformed header → None (read-only context)."""
    if not header_value:
        return None
    s = header_value.strip()
    if UUID_RE.match(s):
        return s.lower()
    return None


# ------------------------------------------------------------------
# Public response shaping
# ------------------------------------------------------------------

def _fingerprint(display_name: Optional[str], email: Optional[str]) -> str:
    """
    4-hex-char public tag derived from (display_name, email).

    Lets readers disambiguate impersonation: an impostor reusing
    someone else's display name will not know their email, so the
    tag will differ. Email is treated as a shared secret since it
    is never exposed in public responses. Tying the tag to the
    display name (instead of UUID) means it follows the user across
    devices, where the UUID would otherwise change.
    """
    name = (display_name or "").strip().casefold()
    mail = (email or "").strip().lower()
    if not name and not mail:
        return ""
    payload = f"{name}\x1f{mail}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:4]


def _shape_public(row: dict, viewer_uuid: Optional[str]) -> dict:
    """Strip admin-only fields; add is_own + fingerprint derived flags."""
    uuid = row.get("commenter_uuid")
    is_own = bool(viewer_uuid and uuid == viewer_uuid)
    return {
        "id": row["id"],
        "parent_id": row.get("parent_id"),
        "depth": row.get("depth", 0),
        "root_id": row.get("root_id"),
        "display_name": row.get("display_name"),
        "fingerprint": _fingerprint(row.get("display_name"), row.get("email")),
        "body": row.get("body"),
        "status": row.get("status"),
        "edited_at": row.get("edited_at"),
        "deleted_at": row.get("deleted_at"),
        "created_at": row.get("created_at"),
        "is_own": is_own,
    }


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

class CreateCommentReq(BaseModel):
    book_id: int
    chapter_number: int
    parent_id: Optional[int] = None
    commenter_uuid: str
    display_name: str = Field(min_length=1, max_length=40)
    email: str = Field(min_length=3, max_length=255)
    body: str = Field(min_length=1, max_length=4000)
    turnstile_token: str
    notify_replies: bool = False


class EditCommentReq(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    turnstile_token: Optional[str] = None


@router.get("/chapter/{book_id}/{chapter_number}")
def list_chapter_comments(
    book_id: int,
    chapter_number: int,
    request: Request,
    response: Response,
    x_commenter_uuid: Optional[str] = Header(default=None, alias="X-Commenter-UUID"),
):
    _origin_check(request)
    viewer = _viewer_uuid(x_commenter_uuid)
    response.headers["Cache-Control"] = "private, max-age=60"
    response.headers["Vary"] = "X-Commenter-UUID"

    # Private books: empty payload (not 404) so the reader badge stays quiet
    # without leaking that the book exists. Same shape as "comments disabled".
    if not _public_book_or_none(book_id):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}
    if not _db.get_book_comments_enabled(book_id):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}
    if not _chapter_visible_for_comments(book_id, chapter_number):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}

    rows = _db.list_comments_for_chapter(book_id, chapter_number, viewer)
    items = [_shape_public(r, viewer) for r in rows]
    return {
        "comments": items,
        "count": len([i for i in items if i["status"] != "deleted"]),
        "enabled": True,
        "viewer": _viewer_meta(viewer),
    }


@router.get("/chapter/{book_id}/{chapter_number}/count")
def count_chapter_comments(
    book_id: int,
    chapter_number: int,
    request: Request,
    response: Response,
    x_commenter_uuid: Optional[str] = Header(default=None, alias="X-Commenter-UUID"),
):
    _origin_check(request)
    viewer = _viewer_uuid(x_commenter_uuid)
    response.headers["Cache-Control"] = "private, max-age=60"
    response.headers["Vary"] = "X-Commenter-UUID"
    if not _public_book_or_none(book_id):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}
    if not _db.get_book_comments_enabled(book_id):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}
    if not _chapter_visible_for_comments(book_id, chapter_number):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer)}
    n = _db.count_comments_visible(book_id, chapter_number, viewer)
    return {"count": n, "enabled": True, "viewer": _viewer_meta(viewer)}


def _check_create_preconditions(book_id: int, chapter_number: int, uuid: str):
    if not _public_book_or_none(book_id):
        raise HTTPException(status_code=404, detail="Book not found.")
    if not _db.get_book_comments_enabled(book_id):
        raise HTTPException(status_code=403, detail="Comments are disabled for this book.")
    if not _chapter_visible_for_comments(book_id, chapter_number):
        raise HTTPException(status_code=404, detail="Chapter not found.")
    return _captcha_required_for(uuid)


def _persist_new_comment(payload: dict):
    new_id = _db.create_comment(payload)
    return new_id, _db.get_comment(new_id)


@router.post("")
async def create_comment(
    req: CreateCommentReq,
    request: Request,
    background: BackgroundTasks,
):
    _origin_check(request)

    # Validate inputs
    uuid = _validate_uuid(req.commenter_uuid)
    if not EMAIL_RE.match(req.email.strip()):
        raise HTTPException(status_code=400, detail="A valid email is required.")
    display_name = req.display_name.strip()
    body = req.body.strip()
    if not display_name:
        raise HTTPException(status_code=400, detail="Display name is required.")
    if not body:
        raise HTTPException(status_code=400, detail="Comment body is required.")

    # Real client IP + rate limits
    ip = client_ip(request)
    if not ip:
        ip = "unknown"
    _rate_check(ip, uuid)

    # Preconditions & trust check off the event loop
    needs_captcha = await asyncio.to_thread(
        _check_create_preconditions, req.book_id, req.chapter_number, uuid
    )

    # Turnstile — skipped for trusted UUIDs and for UUIDs that solved a
    # challenge in the last hour. Fail-closed for everyone else.
    if needs_captcha:
        ok, err = await turnstile.verify(req.turnstile_token, ip)
        if not ok:
            raise HTTPException(status_code=400, detail=f"CAPTCHA verification failed ({err}).")
        _mark_human_verified(uuid)

    user_agent = request.headers.get("user-agent", "")[:256]

    try:
        new_id, inserted = await asyncio.to_thread(_persist_new_comment, {
            "book_id": req.book_id,
            "chapter_number": req.chapter_number,
            "parent_id": req.parent_id,
            "commenter_uuid": uuid,
            "display_name": display_name,
            "email": req.email.strip(),
            "body": body,
            "ip": ip,
            "user_agent": user_agent,
            "notify_replies": req.notify_replies,
        })
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if inserted and inserted["status"] == "pending" and automod.is_enabled():
        # Automod will handle notification dispatch internally if it approves.
        background.add_task(automod.run_automod_for_comment, _db, new_id)
    elif inserted and inserted["status"] == "approved" and inserted.get("parent_id"):
        # Trusted UUID: skipped automod, went straight to approved. Notify
        # the parent commenter (if they opted in).
        background.add_task(notify_reply, _db, new_id)

    return {"comment": _shape_public(inserted, uuid), "status": "ok"}


@router.put("/{comment_id}")
def edit_comment(
    comment_id: int,
    req: EditCommentReq,
    request: Request,
    background: BackgroundTasks,
    x_commenter_uuid: Optional[str] = Header(default=None, alias="X-Commenter-UUID"),
):
    _origin_check(request)
    viewer = _viewer_uuid(x_commenter_uuid)
    if not viewer:
        raise HTTPException(status_code=400, detail="Missing or invalid X-Commenter-UUID header.")

    ip = client_ip(request) or "unknown"
    _rate_check(ip, viewer)

    existing = _db.get_comment(comment_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if not _public_book_or_none(existing["book_id"]):
        raise HTTPException(status_code=404, detail="Comment not found.")
    if not _db.get_book_comments_enabled(existing["book_id"]):
        raise HTTPException(status_code=403, detail="Comments are disabled for this book.")
    if existing["status"] == "deleted":
        raise HTTPException(status_code=410, detail="Comment has been removed.")
    # Constant-time UUID compare
    if not hmac.compare_digest(viewer, str(existing["commenter_uuid"]).lower()):
        raise HTTPException(status_code=403, detail="Not authorized to edit this comment.")

    body = req.body.strip()
    if not body:
        raise HTTPException(status_code=400, detail="Comment body is required.")

    # Banned commenters keep their edit shadow-blocked and never trigger
    # automod re-approval or trust re-escalation.
    banned = _db.is_banned(uuid=viewer, email=existing.get("email"), ip=ip)
    if banned:
        _db.update_comment(comment_id, body=body, status="blocked")
    else:
        _db.update_comment(comment_id, body=body)

    # Re-queue automod after edit (body changed → status demoted to pending)
    refreshed = _db.get_comment(comment_id)
    if not banned and automod.is_enabled() and refreshed and refreshed["status"] == "pending":
        background.add_task(automod.run_automod_for_comment, _db, comment_id)

    return {"comment": _shape_public(refreshed, viewer), "status": "ok"}


@router.delete("/{comment_id}")
def delete_comment(
    comment_id: int,
    request: Request,
    x_commenter_uuid: Optional[str] = Header(default=None, alias="X-Commenter-UUID"),
):
    _origin_check(request)
    viewer = _viewer_uuid(x_commenter_uuid)
    if not viewer:
        raise HTTPException(status_code=400, detail="Missing or invalid X-Commenter-UUID header.")

    ip = client_ip(request) or "unknown"
    _rate_check(ip, viewer)

    existing = _db.get_comment(comment_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Comment not found.")
    if not _public_book_or_none(existing["book_id"]):
        raise HTTPException(status_code=404, detail="Comment not found.")
    if not _db.get_book_comments_enabled(existing["book_id"]):
        raise HTTPException(status_code=403, detail="Comments are disabled for this book.")
    if existing["status"] == "deleted":
        return {"status": "ok"}  # idempotent
    if not hmac.compare_digest(viewer, str(existing["commenter_uuid"]).lower()):
        raise HTTPException(status_code=403, detail="Not authorized to delete this comment.")

    _db.update_comment(comment_id, soft_delete=True)
    return {"status": "ok"}


_INVALID_UNSUB_PAGE = (
    "<!doctype html><meta charset=utf-8>"
    "<title>Invalid link</title>"
    "<div style='font-family:system-ui,sans-serif;max-width:420px;margin:80px auto;text-align:center'>"
    "<h1 style='color:#d4183d'>Invalid or expired link</h1>"
    "<p>This unsubscribe link could not be verified. Please use the link from a recent notification email.</p>"
    "</div>"
)


@router.get("/unsubscribe", include_in_schema=False)
def unsubscribe_confirm(token: str = ""):
    """Unsubscribe confirmation page.

    Deliberately does NOT unsubscribe on GET: corporate mail scanners
    (SafeLinks-style gateways) prefetch every link in an email, which used to
    silently suppress all mail for the address. The button below POSTs, which
    scanners don't do. Anyone holding the signed token (intended recipient)
    can confirm; no auth needed because the token IS the auth.
    """
    try:
        email = verify_unsubscribe_token(token)
    except RuntimeError as e:
        _log.error("Unsubscribe token verification misconfigured: %s", e)
        return HTMLResponse(_INVALID_UNSUB_PAGE, status_code=503)
    if not email:
        return HTMLResponse(_INVALID_UNSUB_PAGE, status_code=400)
    site_name = html_escape(
        os.getenv("PUBLIC_SITE_NAME") or os.getenv("SITE_NAME") or "Reader")
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8>"
        f"<title>Unsubscribe — {site_name}</title>"
        "<div style='font-family:system-ui,sans-serif;max-width:420px;margin:80px auto;text-align:center'>"
        "<h1>Unsubscribe from emails?</h1>"
        "<p style='color:#666'>You'll stop receiving all notification emails from this site at this address.</p>"
        "<form method='post'>"
        "<button type='submit' style='background:#d4183d;color:#fff;border:none;border-radius:6px;"
        "padding:10px 24px;font-size:15px;cursor:pointer'>Unsubscribe</button>"
        "</form>"
        "</div>"
    )


@router.post("/unsubscribe", include_in_schema=False)
def unsubscribe(token: str = ""):
    """Perform the unsubscribe (form POST from the confirm page above).

    Idempotent: submitting multiple times has no extra effect. The token
    rides in the query string, which the confirm form preserves.
    """
    try:
        email = verify_unsubscribe_token(token)
    except RuntimeError as e:
        _log.error("Unsubscribe token verification misconfigured: %s", e)
        return HTMLResponse(_INVALID_UNSUB_PAGE, status_code=503)
    if not email:
        return HTMLResponse(_INVALID_UNSUB_PAGE, status_code=400)
    _db.add_email_suppression(email, reason="unsubscribe")
    site_name = html_escape(
        os.getenv("PUBLIC_SITE_NAME") or os.getenv("SITE_NAME") or "Reader")
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8>"
        f"<title>Unsubscribed — {site_name}</title>"
        "<div style='font-family:system-ui,sans-serif;max-width:420px;margin:80px auto;text-align:center'>"
        "<h1 style='color:#16a34a'>You're unsubscribed</h1>"
        "<p>You won't receive any further notification emails from this site.</p>"
        "<p style='color:#666;font-size:14px'>You can still post comments and submit translation requests — you just won't get email notifications.</p>"
        "</div>"
    )
