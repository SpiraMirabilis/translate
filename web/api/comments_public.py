"""
Public endpoints for reader comments and site-wide discussions.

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

The `Vary: X-Commenter-UUID, Cookie` header on the list response is mandatory —
without it, intermediate caches will leak one user's pending list to
another.
"""

import asyncio
import os
import logging
from html import escape as html_escape
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from db.community import ReservedDisplayName
from db.discussions import Category

from web.api.community import account_for
from web.services.comment_identity import account_key, EMAIL_RE, _validate_uuid, _viewer_uuid, owns, public_author
from web.services import automod, public_guard, turnstile
from web.services.email_tokens import verify_unsubscribe_token
from web.services.ip import client_ip
from web.services.notifications import notify_reply

_log = logging.getLogger(__name__)


router = APIRouter(prefix="/api/public/comments")
board = APIRouter(prefix="/api/public/discussions")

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


def _viewer_meta(uuid: Optional[str], account) -> dict:
    if account:
        return {"is_trusted": True, "captcha_required": False,
                "account": {"display_name": account["display_name"], "role": account["account_role"]}}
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

def _shape_public(row: dict, viewer_uuid: Optional[str]) -> dict:
    """Strip admin-only fields; add is_own + fingerprint derived flags."""
    author = public_author(row)
    return {
        "id": row["id"],
        "parent_id": row.get("parent_id"),
        "depth": row.get("depth", 0),
        "root_id": row.get("root_id"),
        **author,
        "author": author,
        "body": "[removed]" if row["status"] == "deleted" else row.get("body"),
        "status": row.get("status"),
        "edited_at": row.get("edited_at"),
        "deleted_at": row.get("deleted_at"),
        "created_at": row.get("created_at"),
        "is_own": owns(row, viewer_uuid),
        "topic_id": row.get("topic_id"),
    }


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

class PostReq(BaseModel):
    as_account: bool = False
    commenter_uuid: str = ""
    display_name: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=255)
    body: str = Field(min_length=1, max_length=4000)
    turnstile_token: str
    notify_replies: bool = False


class ReplyReq(PostReq):
    parent_id: Optional[int] = Field(default=None, gt=0)


class CreateCommentReq(ReplyReq):
    book_id: int
    chapter_number: int


class TopicReq(PostReq):
    book_id: Optional[int] = Field(default=None, gt=0, le=2147483647)
    category: Category = "general"
    title: str = Field(min_length=1, max_length=120)


class EditCommentReq(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=120)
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
    account = account_for(request)
    viewer = account_key(account) if account else _viewer_uuid(x_commenter_uuid)
    response.headers["Cache-Control"] = "private, no-store" if account else "private, max-age=60"
    response.headers["Vary"] = "X-Commenter-UUID, Cookie"

    # Private books: empty payload (not 404) so the reader badge stays quiet
    # without leaking that the book exists. Same shape as "comments disabled".
    if not _public_book_or_none(book_id):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}
    if not _db.get_book_comments_enabled(book_id):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}
    if not _chapter_visible_for_comments(book_id, chapter_number):
        return {"comments": [], "count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}

    rows = _db.list_comments_for_chapter(book_id, chapter_number, viewer)
    items = [_shape_public(r, viewer) for r in rows]
    return {
        "comments": items,
        "count": len([i for i in items if i["status"] != "deleted"]),
        "enabled": True,
        "viewer": _viewer_meta(viewer, account),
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
    account = account_for(request)
    viewer = account_key(account) if account else _viewer_uuid(x_commenter_uuid)
    response.headers["Cache-Control"] = "private, no-store" if account else "private, max-age=60"
    response.headers["Vary"] = "X-Commenter-UUID, Cookie"
    if not _public_book_or_none(book_id):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}
    if not _db.get_book_comments_enabled(book_id):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}
    if not _chapter_visible_for_comments(book_id, chapter_number):
        return {"count": 0, "enabled": False, "viewer": _viewer_meta(viewer, account)}
    n = _db.count_comments_visible(book_id, chapter_number, viewer)
    return {"count": n, "enabled": True, "viewer": _viewer_meta(viewer, account)}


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
    return await _submit(req, request, background, book_id=req.book_id, chapter_number=req.chapter_number)


def _title(value):
    title = " ".join(value.split())
    if not title:
        raise HTTPException(400, "Topic title is required.")
    return title


@board.post("")
async def create_topic(req: TopicReq, request: Request, background: BackgroundTasks):
    return await _submit(req, request, background, title=_title(req.title),
                         category=req.category, book_id=req.book_id)


@board.post("/{topic_id}/replies")
async def reply(topic_id: int, req: ReplyReq, request: Request, background: BackgroundTasks):
    return await _submit(req, request, background, topic_id=topic_id)


async def _submit(req, request, background, **target):
    _origin_check(request)

    # Validate inputs
    account = await asyncio.to_thread(account_for, request)
    if req.as_account != bool(account):
        raise HTTPException(409, "Sign-in changed. Reload before posting.")
    uuid = account_key(account) if account else _validate_uuid(req.commenter_uuid)
    email = account["email"] if account else req.email.strip()
    if not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="A valid email is required.")
    display_name = account["display_name"] if account else req.display_name.strip()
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

    if isinstance(req, TopicReq) and req.book_id is not None:
        await asyncio.to_thread(_require_forum_book, req.book_id)

    # Preconditions & trust check off the event loop
    if isinstance(req, CreateCommentReq):
        needs_captcha = await asyncio.to_thread(
            _check_create_preconditions, req.book_id, req.chapter_number, uuid)
    else:
        needs_captcha = await asyncio.to_thread(_captcha_required_for, uuid)

    # Turnstile — skipped for trusted UUIDs and for UUIDs that solved a
    # challenge in the last hour. Fail-closed for everyone else.
    if needs_captcha and not account:
        ok, err = await turnstile.verify(req.turnstile_token, ip)
        if not ok:
            raise HTTPException(status_code=400, detail=f"CAPTCHA verification failed ({err}).")
        _mark_human_verified(uuid)

    user_agent = request.headers.get("user-agent", "")[:256]

    try:
        new_id, inserted = await asyncio.to_thread(_persist_new_comment, {
            **target,
            "parent_id": getattr(req, "parent_id", None),
            "commenter_uuid": uuid,
            "display_name": display_name,
            "email": email,
            "account_id": account["id"] if account else None,
            "author_role": account["account_role"] if account else None,
            "body": body,
            "ip": ip,
            "user_agent": user_agent,
            "notify_replies": req.notify_replies,
        })
    except ReservedDisplayName as e:
        raise HTTPException(409, str(e), headers={"X-Comment-Error": "reserved-name"}) from e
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


def _comment_for_write(comment_id):
    existing = _db.get_comment(comment_id)
    if not existing:
        raise HTTPException(404, "Comment not found.")
    if existing.get("topic_id"):
        topic = _db.get_topic(existing["topic_id"])
        if not topic:
            raise HTTPException(404, "Comment not found.")
        return existing, topic
    if not _public_book_or_none(existing["book_id"]):
        raise HTTPException(404, "Comment not found.")
    if not _db.get_book_comments_enabled(existing["book_id"]):
        raise HTTPException(403, "Comments are disabled for this book.")
    return existing, None


@router.put("/{comment_id}")
def edit_comment(
    comment_id: int,
    req: EditCommentReq,
    request: Request,
    background: BackgroundTasks,
    x_commenter_uuid: Optional[str] = Header(default=None, alias="X-Commenter-UUID"),
):
    _origin_check(request)
    account = account_for(request)
    viewer = account_key(account) if account else _viewer_uuid(x_commenter_uuid)
    if not viewer:
        raise HTTPException(status_code=400, detail="Missing or invalid X-Commenter-UUID header.")

    ip = client_ip(request) or "unknown"
    _rate_check(ip, viewer)

    existing, _ = _comment_for_write(comment_id)
    if existing["status"] == "deleted":
        raise HTTPException(status_code=410, detail="Comment has been removed.")
    # Constant-time UUID compare
    if not owns(existing, viewer):
        raise HTTPException(status_code=403, detail="Not authorized to edit this comment.")

    body = req.body.strip()
    if not body:
        raise HTTPException(status_code=400, detail="Comment body is required.")

    # Banned commenters keep their edit shadow-blocked and never trigger
    # automod re-approval or trust re-escalation.
    banned = _db.is_banned(uuid=viewer, email=existing.get("email"), ip=ip)
    title = None
    if req.title is not None:
        if not existing.get("topic_id") or existing["parent_id"] is not None:
            raise HTTPException(400, "Only an opening post has a title.")
        title = _title(req.title)
    moderator = account and account["account_role"] == "moderator"
    status = "approved" if moderator and existing["status"] == "approved" else None
    if not _db.update_comment(comment_id, body=body, title=title,
                              only_if_status=existing["status"], expected_version=existing["edit_version"],
                              status="blocked" if banned else status):
        raise HTTPException(409, "Post changed. Reload and try again.")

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
    account = account_for(request)
    viewer = account_key(account) if account else _viewer_uuid(x_commenter_uuid)
    if not viewer:
        raise HTTPException(status_code=400, detail="Missing or invalid X-Commenter-UUID header.")

    ip = client_ip(request) or "unknown"
    _rate_check(ip, viewer)

    existing, topic = _comment_for_write(comment_id)
    if existing["status"] == "deleted":
        return {"status": "ok"}  # idempotent
    if not owns(existing, viewer):
        if not account or account["account_role"] != "moderator" or existing["status"] != "approved":
            raise HTTPException(status_code=403, detail="Not authorized to delete this comment.")
        if existing.get("book_id") and not _chapter_visible_for_comments(existing["book_id"], existing["chapter_number"]):
            raise HTTPException(404, "Comment not found.")
        if topic and topic["status"] not in ("approved", "deleted"):
            raise HTTPException(404, "Comment not found.")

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


def _board_viewer(request, response):
    _origin_check(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "X-Commenter-UUID, Cookie"
    account = account_for(request)
    return (account_key(account) if account else _viewer_uuid(request.headers.get("X-Commenter-UUID"))), account


def _require_forum_book(book_id):
    book = _db.get_forum_book(book_id)
    if not book:
        raise HTTPException(404, "Book forum unavailable.")
    return book


def _topic_fields(row):
    return {
        "id": row["id"], "opening_id": row["opening_id"], "category": row["category"],
        "book": {"id": row["book_id"], "title": row["book_title"]} if row["book_id"] else None,
        "title": "[Removed topic]" if row["status"] == "deleted" else row["title"],
        "locked": bool(row["locked"]), "pinned": bool(row["pinned"]),
        "created_at": row["created_at"],
    }


@board.get("")
def topics(request: Request, response: Response, category: Optional[Category] = None,
           book_id: Optional[int] = Query(None, gt=0, le=2147483647),
           page: int = Query(1, ge=1, le=1000000)):
    viewer, account = _board_viewer(request, response)
    if category and book_id:
        raise HTTPException(400, "Choose a category or a book forum.")
    book = _require_forum_book(book_id) if book_id else None
    rows = _db.list_topics(viewer, page, category, book_id)
    items = [{**_topic_fields(r), "author": public_author(r), "replies": r["replies"],
              "activity": r["activity"], "last_id": r["last_id"]} for r in rows[:25]]
    return {"book": book, "topics": items, "page": page, "has_next": len(rows) > 25, "viewer": _viewer_meta(viewer, account)}


@board.get("/{topic_id}")
def topic_detail(topic_id: int, request: Request, response: Response,
                 page: int = Query(1, ge=1), post: Optional[int] = Query(None, gt=0)):
    viewer, account = _board_viewer(request, response)
    # Permanent links follow a reply even after a moderator moves it.
    if post:
        target = _db.get_comment(post)
        if target and target.get("topic_id"):
            topic_id = target["topic_id"]
    result = _db.read_topic(topic_id, viewer, page, post)
    if not result:
        raise HTTPException(404, "Discussion unavailable.")
    topic, rows, page, pages = result
    return {"topic": _topic_fields(topic), "comments": [_shape_public(r, viewer) for r in rows],
            "page": page, "pages": pages, "has_next": page < pages, "viewer": _viewer_meta(viewer, account)}
