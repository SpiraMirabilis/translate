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
    cid = db.create_comment(dict(**fields(), book_id=book, chapter_number=0, ip='127.0.0.1'))
    db.set_comment_status(cid, 'approved')
    path = f'/api/public/comments/{cid}'
    assert mod.put(path, json={'body': 'rewrite'}).status_code == 403
    assert mod.delete(path).status_code == 200
    assert db.get_comment(cid)['status'] == 'deleted'
    assert admin_client.get(f'/api/comments/{cid}').json()['body'] == 'Hello'
    assert mod.get(f'/api/public/comments/chapter/{book}/0').json()['viewer']['account']['role'] == 'moderator'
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
    assert f'/library/discussions/{topic}?post={post}' in sent[0][4]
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
        ('/api/public/comments', {'book_id': book, 'chapter_number': 0,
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
    guest = dict(**fields(), ip='localhost')
    post = db.create_comment(dict(guest, book_id=book, chapter_number=0, body='Private after removal'))
    db.set_comment_status(post, 'approved')
    path = f'/api/comments/{post}'
    assert admin_client.delete(path).status_code == 200
    deleted = admin_client.get('/api/comments?status=deleted').json()['items']
    assert len(deleted) == 1
    assert deleted[0]['body'] == 'Private after removal'
    assert deleted[0]['deleted_at']
    assert api_client.get('/api/comments?status=deleted').status_code == 401
    public = f'/api/public/comments/chapter/{book}/0'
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
