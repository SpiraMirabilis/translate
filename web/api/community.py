"""Moderator sign-in is separate from the private T9 admin login."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from db.community import SESSION_SECONDS
from db.discussions import Category
from web.services.comment_identity import EMAIL_RE
from web.services.ip import client_ip, is_trusted_proxy
from web.services.public_guard import SlidingWindowLimiter, origin_check

public = APIRouter(prefix='/api/public/community')
admin = APIRouter(prefix='/api/comments/moderators')
COOKIE = 't9_community'
_attempts = SlidingWindowLimiter(60, 5, 'Please wait before signing in again.')


def init(db):
    global _db
    _db = db


def account_for(request):
    account = _db.community_account(request.cookies.get(COOKIE))
    if account and request.method not in ('GET', 'HEAD'):
        require_action(request)
    return account


def require_action(request):
    origin_check(request)
    if request.headers.get('X-Community-Action') != '1':
        raise HTTPException(403, 'Reload this page and try again.')


def require_mod(request):
    account = account_for(request)
    if not account or account['account_role'] != 'moderator':
        raise HTTPException(403, 'Moderator sign-in required.')


class Provision(BaseModel):
    display_name: str = Field(min_length=1, max_length=40)
    email: str = Field(max_length=255)


class KeyChange(BaseModel):
    active: bool


class Login(BaseModel):
    key: str = Field(min_length=1, max_length=128)


@admin.get('')
def moderators(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {'items': _db.moderators()}


@admin.post('')
def provision(req: Provision, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    name = ' '.join(req.display_name.split())
    email = req.email.strip().lower()
    if not name or not EMAIL_RE.fullmatch(email):
        raise HTTPException(400, 'Enter a name and valid email.')
    try:
        account_id, key = _db.provision_moderator(name, email)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {'id': account_id, 'key': key}


@admin.put('/{account_id}')
def reset(account_id: int, req: KeyChange, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return {'key': _db.change_moderator_key(account_id, req.active)}
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@public.post('/login')
def login(req: Login, request: Request, response: Response):
    require_action(request)
    _attempts.check(client_ip(request) or 'unknown')
    token = _db.community_login(req.key.strip())
    if not token:
        raise HTTPException(401, 'Invalid or disabled sign-in key.')
    if request.cookies.get(COOKIE):
        _db.community_logout(request.cookies[COOKIE])
    secure = request.url.scheme == 'https' or (
        is_trusted_proxy(request) and request.headers.get('x-forwarded-proto', '').lower() == 'https')
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=secure,
                        httponly=True, samesite='strict', path='/api/public')
    response.headers['Cache-Control'] = 'no-store'
    return {'status': 'ok'}


@public.post('/logout')
def logout(request: Request, response: Response):
    require_action(request)
    _db.community_logout(request.cookies.get(COOKIE, ''))
    response.delete_cookie(COOKIE, path='/api/public')
    return {'status': 'ok'}


class TopicControls(BaseModel):
    category: Optional[Category] = None
    pinned: Optional[bool] = None
    locked: Optional[bool] = None


class RelocateReply(BaseModel):
    destination: Optional[int] = Field(default=None, gt=0)
    title: Optional[str] = Field(default=None, max_length=120)


@public.put('/topics/{topic_id}')
def moderate_topic(topic_id: int, req: TopicControls, request: Request):
    require_mod(request)
    return apply_controls(topic_id, req)


def apply_controls(topic_id, req):
    try:
        _db.moderate_topic(topic_id, pinned=req.pinned, locked=req.locked, category=req.category)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"status": "ok"}


@public.post('/topics/{topic_id}/relocate/{post_id}')
def relocate_reply(topic_id: int, post_id: int, req: RelocateReply, request: Request):
    require_mod(request)
    return move(topic_id, post_id, req)


def move(topic_id, post_id, req):
    try:
        destination = _db.relocate_reply(topic_id, post_id, destination=req.destination,
                                         title=" ".join((req.title or "").split()))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"topic_id": destination}
