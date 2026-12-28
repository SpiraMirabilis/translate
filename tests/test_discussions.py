from pathlib import Path
from uuid import uuid4

import pytest

from tests.api_client import SyncASGIClient
from web.api import comments_public as api

BOARD = '/api/public/discussions'


@pytest.fixture
def reader(public_web_app, monkeypatch):
    limiters = (api._hits_ip_short, api._hits_ip_long, api._hits_uuid_short, api._hits_uuid_long)
    for limiter in limiters:
        limiter.reset()
    async def verify(token, ip):
        return token == 'pass', 'invalid'
    monkeypatch.setattr(api.turnstile, 'verify', verify)
    monkeypatch.setattr(api.automod, 'is_enabled', lambda: False)
    yield SyncASGIClient(public_web_app, headers={'Origin': 'http://testserver'})
    for limiter in limiters:
        limiter.reset()


def fields():
    return dict(commenter_uuid=str(uuid4()), display_name='Reader', email='r@example.com', body='Hello')


needs_dist = pytest.mark.skipif(
    not (Path(__file__).resolve().parents[1] / "web/frontend/dist").is_dir(),
    reason="frontend dist not built",
)


@needs_dist
@pytest.mark.parametrize(("suffix", "canonical"), [
    ("/11/?page=1&utm_source=test", "/11"),
    ("/11?page=2", "/11?page=2"),
    ("?category=requests&page=2", "?category=requests&amp;page=2"),
    ("?book_id=3&page=1", "?book_id=3"),
    ("?page=1", ""),
])
def test_discussion_canonical(reader, monkeypatch, suffix, canonical):
    monkeypatch.setenv("SITE_BASE_URL", "https://reader.example/")
    response = reader.get("/library/discussions" + suffix)
    assert response.status_code == 200
    head = response.text.split("</head>")[0]
    assert head.count('rel="canonical"') == 1
    assert f'rel="canonical" href="https://reader.example/library/discussions{canonical}"' in head


def test_guest_flow(reader, db):
    payload = dict(**fields(), title='  My topic ', category='requests', turnstile_token='')
    headers = {'X-Commenter-UUID': payload['commenter_uuid']}
    assert reader.post(BOARD, json=payload).status_code == 400
    payload['turnstile_token'] = 'pass'
    r = reader.post(BOARD, json=payload)
    assert r.status_code == 200, r.text
    comment = r.json()['comment']
    url = f"{BOARD}/{comment['topic_id']}"
    assert reader.get(url).status_code == 404
    assert not reader.get(BOARD).json()['topics']
    own = reader.get(BOARD, headers=headers)
    assert 'private' in own.headers['cache-control']
    assert 'X-Commenter-UUID' in own.headers['vary']
    assert own.json()['topics'][0]['title'] == 'My topic'
    assert 'example.com' not in own.text and payload['commenter_uuid'] not in own.text
    payload['turnstile_token'] = ''
    reply = reader.post(url + '/replies', json=payload).json()['comment']
    assert reply['parent_id'] == comment['id']
    db.set_comment_status(comment['id'], 'approved')
    assert reader.get(BOARD + '?category=general').json()['topics'] == []
    assert reader.get(BOARD + '?category=requests').json()['topics'][0]['replies'] == 0
    db.set_comment_status(reply['id'], 'approved')
    assert reader.get(BOARD).json()['topics'][0]['replies'] == 1
    assert reader.get(url).json()['comments'][0]['is_own'] is False
    assert reader.get(url, headers=headers).json()['comments'][0]['is_own']
    path = '/api/public/comments/' + str(comment['id'])
    assert reader.put(path, headers=headers, json={'body': 'updated', 'title': 'Changed'}).status_code == 200
    assert reader.get(url).status_code == 404
    assert reader.get(url, headers=headers).json()['topic']['title'] == 'Changed'
    assert reader.delete(path, headers=headers).status_code == 200
    detail = reader.get(url)
    assert detail.json()['topic']['title'] == '[Removed topic]'
    assert 'Changed' not in reader.get(BOARD).text
    assert 'Changed' not in detail.text and 'updated' not in detail.text
    deleted = db.list_comments_admin(status='deleted')[0]
    assert (deleted['topic_title'], deleted['body']) == ('Changed', 'updated')
    db.update_comment(reply['id'], soft_delete=True)
    assert reader.get(url).status_code == 404


def test_categories_lock_move_split(admin_client, db):
    data = dict(**fields(), ip='127.0.0.1')
    opening = db.create_comment(dict(**data, title='First'))
    db.set_comment_status(opening, 'approved')
    first = db.get_comment(opening)['topic_id']
    reply = db.create_comment(dict(**data, topic_id=first))
    child = db.create_comment(dict(**data, topic_id=first, parent_id=reply))
    second = db.get_comment(db.create_comment(dict(**data, title='Second')))['topic_id']
    assert db.list_topics(None, 1)[0]['id'] == second
    path = f'/api/comments/topics/{first}'
    assert admin_client.put(path, json=dict(pinned=True, locked=True, category='site-issues')).status_code == 200
    assert db.list_topics(None, 1)[0]['id'] == first
    with pytest.raises(ValueError, match='locked'):
        db.create_comment(dict(**data, topic_id=first))
    with pytest.raises(ValueError):
        db.create_comment(dict(**data, topic_id=second, parent_id=reply))
    moved = admin_client.post(f'{path}/relocate/{reply}', json={'destination': second})
    assert moved.status_code == 200, moved.text
    assert db.get_comment(child)['topic_id'] == second
    split = admin_client.post(f'/api/comments/topics/{second}/relocate/{reply}', json={'title': 'Split'})
    new = split.json()['topic_id']
    assert db.get_comment(child)['root_id'] == reply
    assert db.get_comment(child)['depth'] == 1
    assert db.get_topic(new)['opening_id'] == reply
    assert db.get_topic(first)['category'] == 'site-issues'
    assert len(admin_client.get('/api/comments?discussions=true').json()['items']) == 4


@needs_dist
def test_legacy_discussion_redirect(reader, db):
    data = dict(**fields(), ip='127.0.0.1')
    opening = db.create_comment(dict(**data, title='Long'))
    db.set_comment_status(opening, 'approved')
    topic = db.get_comment(opening)['topic_id']
    for _ in range(51):
        child = db.create_comment(dict(**data, topic_id=topic))
    path = f'/library/discussions/{topic}'
    redirect = reader.get(f'{path}?post={child}')
    assert redirect.status_code == 301
    assert redirect.headers['location'] == f'{path}?page=2#post-{child}'
    assert reader.get(f'{path}?page=2&post={opening}').headers['location'] == f'{path}#post-{opening}'
    moved = reader.get(f'/library/discussions/999?post={child}')
    assert moved.headers['location'] == redirect.headers['location']


def test_tree_pagination_and_shadow_activity(reader, db):
    data = dict(**fields(), ip='127.0.0.1')
    opening = db.create_comment(dict(**data, title='Long'))
    db.set_comment_status(opening, 'approved')
    topic = db.get_comment(opening)['topic_id']
    for _ in range(50):
        parent = db.create_comment(dict(**data, topic_id=topic))
    child = db.create_comment(dict(**data, topic_id=topic, parent_id=parent))
    detail = reader.get(f'{BOARD}/{topic}?post={child}').json()
    assert detail['page'] == 2
    assert [r['id'] for r in detail['comments']] == [opening, parent, child]
    assert [r['page'] for r in detail['comments']] == [1, 1, 2]
    other = db.create_comment(dict(**data, title='Other'))
    db.add_ban('uuid', data['commenter_uuid'])
    hidden = db.create_comment(dict(**data, topic_id=topic))
    assert db.get_comment(hidden)['status'] == 'blocked'
    assert db.list_topics(None, 1)[0]['last_id'] == other
    assert db.list_topics(data['commenter_uuid'], 1)[0]['last_id'] == hidden
    assert reader.get(f'{BOARD}/{topic}?post={hidden}').status_code == 404


def test_moderator_sessions_and_inline_removal(admin_client, api_client, db, web_app):
    from web.api.community import COOKIE, _attempts
    _attempts.reset()
    api._hits_ip_short.reset()
    admin = '/api/comments/moderators'
    public = '/api/public/community'
    headers = {'Origin': 'http://testserver', 'X-Community-Action': '1'}
    guest = SyncASGIClient(web_app, headers=headers)
    assert api_client.get(admin).status_code == 401
    issued = admin_client.post(admin, json={'display_name': 'Host', 'email': 'host@example.com'})
    assert issued.status_code == 200, issued.text
    key = issued.json()['key']
    assert key not in admin_client.get(admin).text
    auth = guest.post(public + '/login', json={'key': key})
    assert auth.status_code == 200, auth.text
    assert 'HttpOnly' in auth.headers['set-cookie']
    mod = SyncASGIClient(web_app, headers={**headers, 'Cookie': f'{COOKIE}={auth.cookies[COOKIE]}'})
    assert mod.get(admin).status_code == 401
    payload = dict(as_account=True, title='Notice', body='News', turnstile_token='')
    assert guest.post(BOARD, json=payload).status_code == 409
    resp = mod.post(BOARD, json=payload)
    assert resp.status_code == 200, resp.text
    post = resp.json()['comment']
    assert post['author']['moderator'] and post['status'] == 'approved'
    assert 'host@example.com' not in resp.text
    assert guest.get(BOARD).json()['topics'][0]['author']['moderator']
    url = f"{public}/topics/{post['topic_id']}"
    assert guest.put(url, json={'pinned': True}).status_code == 403
    assert mod.put(url, json={'pinned': True}).status_code == 200
    book = db.create_book('Moderator demo')
    db.save_chapter(book_id=book, chapter_number=1, untranslated_content=['One'],
                    translated_content=['One'], title='One')
    cid = db.create_comment(dict(**fields(), book_id=book, chapter_number=1, ip='127.0.0.1'))
    db.set_comment_status(cid, 'approved')
    path = f'/api/public/comments/{cid}'
    assert mod.put(path, json={'body': 'rewrite'}).status_code == 403
    assert mod.delete(path).status_code == 200
    assert db.get_comment(cid)['status'] == 'deleted'
    assert admin_client.get(f'/api/comments/{cid}').json()['body'] == 'Hello'
    assert mod.get(f'/api/public/comments/chapter/{book}/1').json()['viewer']['account']['role'] == 'moderator'
    change = admin + '/' + str(issued.json()['id'])
    new_key = admin_client.put(change, json={'active': True}).json()['key']
    assert mod.put(url, json={'locked': True}).status_code == 403
    assert guest.post(public + '/login', json={'key': key}).status_code == 401
    assert guest.post(public + '/login', json={'key': new_key}).status_code == 200
    assert admin_client.put(change, json={'active': False}).status_code == 200
    assert guest.post(public + '/login', json={'key': new_key}).status_code == 401
    _attempts.reset()
    api._hits_ip_short.reset()


def test_board_notification_and_automod(db, monkeypatch):
    from web.services import notifications, automod
    opening = db.create_comment(dict(**fields(), title='Reading lists', ip='localhost', notify_replies=True))
    db.set_comment_status(opening, 'approved')
    topic = db.get_comment(opening)['topic_id']
    post = db.create_comment(dict(**fields(), topic_id=topic, ip='localhost'))
    sent = []
    monkeypatch.setattr(notifications, 'send_logged', lambda *args, **kw: (sent.append(args) is None, 'ok'))
    monkeypatch.setattr(notifications, 'make_unsubscribe_token', lambda email: 'test')
    contexts = []
    def classify(body, name, context):
        contexts.append(context)
        return dict(verdict='genuine', reason='ok')
    monkeypatch.setattr(automod, 'classify', classify)
    automod.run_automod_for_comment(db, post)
    assert contexts[0]['topic'] == 'Reading lists'
    assert len(sent) == 1
    assert f'/library/discussions/{topic}#post-{post}' in sent[0][4]
    assert not notifications.notify_reply(db, post)


def test_moderator_name_reserved_across_guest_posts(reader, db):
    # Even a previously trusted guest using that name must pick a new one.
    guest = dict(fields(), display_name='Site Host', turnstile_token='pass')
    opening = db.create_comment(dict(**guest, title='Existing thread', ip='localhost'))
    db.set_comment_status(opening, 'approved')
    topic = db.get_comment(opening)['topic_id']
    mid, _ = db.provision_moderator('Site Host', 'host@example.com')
    with pytest.raises(ValueError, match='reserved'):
        db.provision_moderator('SITE  HOST', 'other@example.com')
    book = db.create_book('Test')
    db.save_chapter(book_id=book, chapter_number=1, untranslated_content=['One'],
                    translated_content=['One'], title='One')
    paths = [
        (BOARD, {'title': 'New topic'}),
        (f'{BOARD}/{topic}/replies', {'display_name': ' site   HOST '}),
        ('/api/public/comments', {'book_id': book, 'chapter_number': 1,
                                  'display_name': 'Ｓｉｔｅ Host', 'email': 'host@example.com'}),
        ('/api/public/comments', {'book_id': book, 'chapter_number': 1,
                                  'display_name': 'Site Ho\u200bst'}),
    ]
    for path, changes in paths:
        response = reader.post(path, json={**guest, **changes})
        assert response.status_code == 409, response.text
        assert response.headers['X-Comment-Error'] == 'reserved-name'
        assert 'host@example.com' not in response.text
    assert db.get_comment(opening)['display_name'] == 'Site Host'
    assert len(db.list_comments_admin()) == 1
    db.change_moderator_key(mid, False)
    with pytest.raises(ValueError, match='reserved'):
        db.create_comment(dict(**guest, title='Still reserved', ip='localhost'))
    response = reader.post(BOARD, json=dict(guest, title='New topic', display_name='Site Host Fan'))
    assert response.status_code == 200, response.text


def test_deleted_tab_keeps_originals_private_and_restorable(admin_client, api_client, db):
    book = db.create_book('Moderation')
    db.save_chapter(book_id=book, chapter_number=1, untranslated_content=['One'],
                    translated_content=['One'], title='One')
    guest = dict(**fields(), ip='localhost')
    post = db.create_comment(dict(guest, book_id=book, chapter_number=1, body='Private after removal'))
    db.set_comment_status(post, 'approved')
    path = f'/api/comments/{post}'
    assert admin_client.delete(path).status_code == 200
    deleted = admin_client.get('/api/comments?status=deleted').json()['items']
    assert len(deleted) == 1
    assert deleted[0]['body'] == 'Private after removal'
    assert deleted[0]['deleted_at']
    assert api_client.get('/api/comments?status=deleted').status_code == 401
    public = f'/api/public/comments/chapter/{book}/1'
    response = api_client.get(public, headers={'X-Commenter-UUID': guest['commenter_uuid']})
    assert 'Private after removal' not in response.text
    assert response.json()['comments'][0]['body'] == '[removed]'
    restored = admin_client.put(path, json={'status': 'approved'}).json()['comment']
    assert restored['deleted_at'] is None
    assert api_client.get(public).json()['comments'][0]['body'] == 'Private after removal'
    removed = admin_client.put(path, json={'status': 'deleted'}).json()['comment']
    assert removed['deleted_at'] and removed['body'] == 'Private after removal'
    assert admin_client.delete(path + '?soft=false').status_code == 200
    assert db.get_comment(post) is None


def test_admin_ip_ban_retry_and_unban(admin_client, api_client, db, monkeypatch):
    from unittest.mock import AsyncMock
    from web.services import cf_bans

    ip = '2001:db8::42'
    payload = {'kind': 'ip', 'value': ip, 'reason': 'comment #17'}
    url = '/api/comments/bans'
    push = AsyncMock(side_effect=[(False, 'offline'), (True, 'ok')])
    remove = AsyncMock(side_effect=[(False, 'offline'), (True, 'ok')])
    monkeypatch.setattr(cf_bans, 'push_ban', push)
    monkeypatch.setattr(cf_bans, 'remove_ban', remove)
    assert api_client.post(url, json=payload).status_code == 401
    assert admin_client.post(url, json=dict(payload, value='unknown')).status_code == 400
    assert db.list_bans() == []
    first = admin_client.post(url, json=payload).json()
    assert first['cf_pushed'] is False and db.is_banned(ip=ip)
    second = admin_client.post(url, json=payload).json()
    assert second['id'] == first['id'] and second['cf_pushed'] is True
    push.assert_awaited_with(ip, 'comment-ban:comment #17')
    assert admin_client.post(url, json=payload).status_code == 200
    assert push.await_count == 2
    assert admin_client.get(url + '/list').json()['items'][0]['cf_pushed'] == 1
    path = f"{url}/{first['id']}"
    assert api_client.delete(path).status_code == 401
    assert admin_client.delete(path).status_code == 502
    assert db.is_banned(ip=ip)
    assert admin_client.delete(path).status_code == 200
    remove.assert_awaited_with(ip)
    assert not db.is_banned(ip=ip)
    local = db.add_ban('ip', '192.0.2.4')
    assert admin_client.delete(f'{url}/{local}').status_code == 200
    assert remove.await_count == 2


def test_book_forums_and_all_topics(reader, db):
    book = db.create_book('The Lantern')
    other = db.create_book('Another Book')
    forum = f'{BOARD}?book_id={book}'
    info = {'id': book, 'title': 'The Lantern'}
    empty = reader.get(forum).json()
    assert empty['book'] == info and empty['topics'] == []
    user = fields()
    headers = {'X-Commenter-UUID': user['commenter_uuid']}
    payload = dict(**user, title='Chapter theories', book_id=book, turnstile_token='pass')
    response = reader.post(BOARD, json=payload)
    assert response.status_code == 200, response.text
    opening = response.json()['comment']
    topic_id = opening['topic_id']
    assert not reader.get(BOARD).json()['topics']
    assert reader.get(forum, headers=headers).json()['topics'][0]['book'] == info
    db.set_comment_status(opening['id'], 'approved')
    db.create_comment(dict(**user, title='Site chat', ip='localhost'))
    assert reader.get(f'{BOARD}?book_id={other}').json()['topics'] == []
    assert [t['title'] for t in reader.get(BOARD + '?category=general').json()['topics']] == ['Site chat']
    legacy = f'/api/public/comments/chapter/{book}/0'
    assert reader.get(legacy).json()['enabled'] is False
    assert reader.get(legacy + '/count').json()['enabled'] is False
    assert reader.post('/api/public/comments', json=dict(
        user, book_id=book, chapter_number=0, turnstile_token='pass')).status_code == 404
    reply = reader.post(f'{BOARD}/{topic_id}/replies', json=dict(user, turnstile_token=''))
    assert reply.status_code == 200, reply.text
    topics = reader.get(BOARD).json()['topics']
    assert [t['title'] for t in topics] == ['Chapter theories', 'Site chat']
    assert topics[0]['book'] == info and topics[0]['replies'] == 1
    assert reader.get(f'{BOARD}/{topic_id}').json()['topic']['book'] == info
    assert len(reader.get(forum).json()['topics']) == 1
    with pytest.raises(ValueError):
        db.moderate_topic(topic_id, category='general')
    db.moderate_topic(topic_id, pinned=True)
    split = db.relocate_reply(topic_id, reply.json()['comment']['id'], title='Split thread')
    assert db.get_topic(split)['book_id'] == book
    db.update_book(book, title='Lanterns')
    assert reader.get(forum).json()['topics'][0]['book']['title'] == 'Lanterns'
    assert db.delete_book(book)
    assert not db.get_comment(opening['id'])
    assert db.get_topic(split) is None
    assert reader.get(forum).status_code == 404
    assert len(reader.get(BOARD).json()['topics']) == 1


@pytest.mark.parametrize('flag', ['is_public', 'comments_enabled'])
def test_unavailable_book_forum_is_hidden_everywhere(reader, db, flag):
    book = db.create_book('Hidden Book')
    user = fields()
    opening = db.create_comment(dict(**user, title='Hidden topic', book_id=book, ip='localhost'))
    db.set_comment_status(opening, 'approved')
    topic_id = db.get_comment(opening)['topic_id']
    db.update_book(book, **{flag: False})
    headers = {'X-Commenter-UUID': user['commenter_uuid']}
    assert not reader.get(BOARD, headers=headers).json()['topics']
    assert reader.get(f'{BOARD}?book_id={book}').status_code == 404
    assert reader.get(f'{BOARD}/{topic_id}?post={opening}', headers=headers).status_code == 404
    payload = dict(**user, turnstile_token='pass')
    assert reader.post(BOARD, json=dict(payload, book_id=book, title='Test')).status_code == 404
    assert reader.post(f'{BOARD}/{topic_id}/replies', json=payload).status_code == 400
    path = f'/api/public/comments/{opening}'
    assert reader.put(path, json={'body': 'changed'}, headers=headers).status_code == 404
    assert reader.delete(path, headers=headers).status_code == 404
    db.update_book(book, **{flag: True})
    assert reader.get(f'{BOARD}/{topic_id}').status_code == 200


def test_move_book_comments_to_forums(db, reader):
    from db.migrations import run_migrations
    import logging

    book = db.create_book('Book threads')
    guest = dict(fields(), book_id=book, chapter_number=1, ip='localhost', notify_replies=True)
    with pytest.raises(ValueError, match='positive'):
        db.create_comment(dict(guest, chapter_number=0))

    def add(body, parent=None):
        post = db.create_comment(dict(guest, body=body, parent_id=parent))
        db.set_comment_status(post, 'approved')
        return post

    first = add('First thread')
    reply = add('A reply', first)
    nested = add('Nested', reply)
    second = add('Removed text')
    db.set_comment_status(second, 'deleted')
    chapter = add('Keep on chapter')
    with db._conn() as conn:
        conn.execute('UPDATE comments SET chapter_number=0 WHERE id<>?', (chapter,))
        conn.execute('DELETE FROM schema_migrations WHERE version=53')
        conn.commit()
    before = [db.get_comment(i) for i in (first, reply, nested, second, chapter)]
    run_migrations(db.backend, logging.getLogger(__name__))
    topic = db.get_comment(first)['topic_id']
    other = db.get_comment(second)['topic_id']
    assert topic and other and other != topic
    assert db.get_topic(other)['title'] == 'Book discussion'
    for old in before:
        if old['id'] != chapter:
            old.update(book_id=None, chapter_number=None,
                       topic_id=other if old['id'] == second else topic)
        assert db.get_comment(old['id']) == old
    for url in (BOARD, f'{BOARD}?book_id={book}'):
        assert [t['title'] for t in reader.get(url).json()['topics']] == ['First thread']
    posts = reader.get(f'{BOARD}/{topic}').json()['comments']
    assert [p['id'] for p in posts] == [first, reply, nested]
