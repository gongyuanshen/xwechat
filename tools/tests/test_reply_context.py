"""D1 model boundary: actual SQLite data, explicit services, no external calls."""
from contextlib import closing
from hashlib import md5
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, ROOM, SECOND, SID, rig
from test_reply_style import api, shared, SCOPE, URL, PREFS, TABLE
from test_sns_timeline_filters import _xml
from wechat_decrypt_tool.ai import reply_context
from wechat_decrypt_tool.ai.providers import ModelService, ProviderFailure
from wechat_decrypt_tool.ai.model_access import consent, recipient
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.routers.ai_insights import get_insight_service

PREVIEW = URL + '/preview'
PROFILE = dict(id='writer', revision=2)
SOURCES = dict(sessions=[], moments=False, images='off')
BODY = SCOPE | dict(version=0, profile=PROFILE, sources=SOURCES, question='周末一起散步吗？')


class Models(ModelService):
    def __init__(self, store, *, base='http://127.0.0.1:8000/v1'):
        super().__init__(store)
        self.calls = []
        self.budget = 16_384
        for name in ('eye', 'writer'):
            profile = store.put('profile', dict(name=name, model=name, provider='custom', protocol='openai',
                revision=2, base_url=base, api_key='', vision=name == 'eye', context_window=16384), id=name)
            consent(store, ACCOUNT, 'preview', profile, recipient(profile))

    def resolve(self, name, vision=False):
        return super().resolve(name, vision=vision) | dict(input_budget=self.budget, model_metadata={'limit': {'output': 512}})

    async def invoke(self, profile, prompt, **kwargs):
        self.calls.append((profile['id'], prompt, kwargs))
        if profile['id'] == 'eye':
            return dict(description='长椅旁有一棵树')
        return dict(body='周六下午怎么样？')


@pytest.fixture
def setup(api):
    client, store = api
    models = Models(store)
    app.dependency_overrides[get_insight_service]().models = models
    return client, store, models


def test_context_provenance_same_relationship_and_joint_budget(setup, shared, rig):
    client, store, models = setup
    for name in [PEER, SECOND]:
        assert client.put(URL, json=SCOPE | dict(username=name, version=0, preferences=PREFS)).status_code == 200
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        table = 'Msg_' + md5(SECOND.encode()).hexdigest()
        db.executemany(f'INSERT INTO {table} VALUES (?,?,1,?,1,?,?,NULL)', [
            (i, SID + 100 + i, i, BASE + i, '您好，辛苦了' + '哈' * 400) for i in range(2, 52)])
    with closing(sqlite3.connect(rig[0] / 'sns.db')) as db, db:
        db.execute('CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content)')
        now = int(time.time())
        db.executemany('INSERT INTO SnsTimeLine VALUES (?,?,?)', [
            (1, PEER, _xml(now, '周末去公园。' + '未摘录段落' * 40)), (2, SECOND, _xml(now, '另一位的动态')),
            (3, PEER, _xml(now - 31 * 86400, '已过期的动态'))])
    body = BODY | dict(version=1, sources=SOURCES | dict(sessions=[SECOND, ROOM], moments=True))
    response = client.post(PREVIEW, json=body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(models.calls) == 1 and data['draft'] == '周六下午怎么样？' and data['truncated']
    _, prompt, opts = models.calls[0]
    assert opts['account'] == ACCOUNT and 'images' not in opts
    sent = json.loads(prompt)
    assert sent['reply_to'][0]['text'] == BODY['question']
    assert sent['writing']['preferences'] == PREFS
    assert sent['writing']['contact']['samples'] == 2
    relation = sent['writing']['same_relationship']
    assert relation['samples'] == relation['polite'] == relation['casual'] == 28
    assert sent['related'] == data['evidence'] and len(data['evidence']) < 28
    assert {m['kind'] for m in data['evidence']} == {'当前私聊', '关联私聊1', '共同群2', '朋友圈'}
    assert all(m['source'] and m['time'] and len(m['text']) <= 320 for m in data['evidence'])
    post, = [m for m in data['evidence'] if m['kind'] == '朋友圈']
    assert post['text'] == '周末去公园。' and post['truncated'] and '未摘录段落' not in prompt
    for secret in ['另一位的动态', '已过期的动态', 'group self', 'group other', 'Not the peer', SECOND, ROOM]:
        assert secret not in prompt
    assert not store.list('auto_reply_attempt') and not store.list('local_media_text')
    assert client.put(URL, json=SCOPE | dict(username=SECOND, version=1, preferences=PREFS | dict(relationship='家人'))).is_success
    assert 'same_relationship' not in client.post(PREVIEW, json=body).json()['writing']


@pytest.mark.parametrize('overrides,status', [
    ({'version': 1}, 409), ({'profile': dict(id='writer', revision=1)}, 409), ({'question': ' '}, 422),
    ({'sources': SOURCES | dict(sessions=['alien@chatroom'])}, 403),
    ({'sources': SOURCES | dict(sessions=[ACCOUNT])}, 422),
    ({'sources': SOURCES | dict(sessions=[PEER])}, 422),
    ({'sources': SOURCES | dict(sessions=[SECOND, SECOND])}, 422),
    ({'sources': SOURCES | dict(sessions=list('abcde'))}, 422),
    ({'sources': SOURCES | dict(images='vision')}, 422),
    ({'sources': SOURCES | dict(images='vision', vision=dict(id='eye', revision=1))}, 409),
    ({'sources': SOURCES | dict(vision=PROFILE)}, 422),
    ({'username': PEER + ',' + SECOND}, 422),
])
def test_fail_before_model_on_unbound_sources(setup, overrides, status):
    client, _, models = setup
    response = client.post(PREVIEW, json=BODY | overrides)
    assert response.status_code == status, response.text
    assert not models.calls


def test_indispensable_context_does_not_fit(setup):
    client, _, models = setup
    models.budget = 450
    assert client.post(PREVIEW, json=BODY).status_code == 422
    assert not models.calls


def test_images_never_implicitly_sent_or_cached(setup, rig, monkeypatch):
    from wechat_decrypt_tool.ai import media
    from wechat_decrypt_tool.local_search import service as local
    client, store, models = setup
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (7, ?, 3, 7, 2, ?, ?, NULL)',
                   (SID + 55, BASE + 20, '<msg><img md5="1234"/></msg>'))
    body = BODY | dict(sources=SOURCES | dict(images='ocr'))
    monkeypatch.setattr(local, 'get_local_search', lambda: SimpleNamespace(local_text=lambda account, images: None))
    response = client.post(PREVIEW, json=body)
    assert response.status_code == 422 and 'OCR' in response.text, response.text
    assert not models.calls

    def read(account, images):
        assert account == ACCOUNT and len(images) == 1
        images[0].update(local_attachment_text='公园导览图', local_attachment_provenance={
            'account': account, 'extraction_method': 'local_ocr', 'complete': True})

    monkeypatch.setattr(local, 'get_local_search', lambda: SimpleNamespace(local_text=read))
    assert client.post(PREVIEW, json=body).is_success
    assert '公园导览图' in models.calls[0][1] and 'images' not in models.calls[0][2]
    monkeypatch.setattr(media, 'resolve_media', lambda account, msg, limit: (b'pixels', '.image'))
    monkeypatch.setattr(media, 'image_url', lambda data: 'LOCAL_TEST_IMAGE')
    body = BODY | dict(sources=SOURCES | dict(images='vision', vision={'id': 'eye', 'revision': 2}))
    response = client.post(PREVIEW, json=body)
    assert response.is_success and '图片描述' in response.text
    assert models.calls[1][0] == 'eye' and models.calls[1][2]['images'] == ['LOCAL_TEST_IMAGE']
    assert models.calls[2][0] == 'writer' and '长椅旁有一棵树' in models.calls[2][1]
    assert 'LOCAL_TEST_IMAGE' not in response.text + models.calls[2][1]
    assert not store.list('media') and not store.list('local_media_text')


def test_new_feedback_during_preview_discards_the_unadjusted_draft(setup, monkeypatch):
    from wechat_decrypt_tool.ai import reply_style
    client, store, models = setup

    async def changed(*args, **kwargs):
        key = reply_style.digest([ACCOUNT, ACCOUNT, PEER])
        store.put(reply_style.FEEDBACK, dict(owner=ACCOUNT, username=PEER, account=ACCOUNT,
                                              tags=['太正式'], updated_at=100.0), id=key)
        return dict(body='过时草稿')

    monkeypatch.setattr(models, 'invoke', changed)
    response = client.post(PREVIEW, json=BODY)
    assert response.status_code == 409 and '过时草稿' not in response.text


def test_stale_preferences_or_model_failure_never_return_draft(setup, monkeypatch):
    client, store, models = setup

    async def changed(*args, **kwargs):
        from wechat_decrypt_tool.ai.reply_style import StyleEdit, preferences
        preferences(store, StyleEdit(**SCOPE, version=0, preferences=PREFS), lambda: None)
        return dict(body='过时草稿')

    monkeypatch.setattr(models, 'invoke', changed)
    response = client.post(PREVIEW, json=BODY)
    assert response.status_code == 409 and '过时草稿' not in response.text

    async def failed(*args, **kwargs):
        raise ProviderFailure('模型调用失败')

    monkeypatch.setattr(models, 'invoke', failed)
    response = client.post(PREVIEW, json=BODY | dict(version=1))
    assert response.status_code == 422 and '模型调用失败' in response.text


def test_approval_sources_include_chat_and_message_or_moments_anchors(setup, shared, rig):
    import threading
    from wechat_decrypt_tool.ai import reply_style
    from wechat_decrypt_tool.ai.messages import iter_message_pages

    _, store, _ = setup
    now = int(time.time())
    with closing(sqlite3.connect(rig[0] / 'session.db')) as db, db:
        db.execute('INSERT INTO SessionTable VALUES (?, 0, ?, ?)', (ROOM, BASE + 5, BASE + 5))
    with closing(sqlite3.connect(rig[0] / 'sns.db')) as db, db:
        db.execute('CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content)')
        db.execute('INSERT INTO SnsTimeLine VALUES (?,?,?)', (42, PEER, _xml(now, '周六去植物园')))
    with closing(sqlite3.connect(rig[0] / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (7, ?, 3, 7, 2, ?, ?, NULL)',
                   (SID + 55, BASE + 20, '<msg><img md5="1234"/></msg>'))

    scope = reply_style.StyleScope(**SCOPE)
    assist = dict(
        use_memory=False,
        sources=dict(sessions=[SECOND, ROOM], moments=True, images='ocr'),
    )
    item = dict(references=[], lock_epoch=0, memory_revision='')
    result = reply_context.approval_sources(
        rig[0], scope, item, assist, store, iter_message_pages,
        threading.Event(), lambda: None,
    )
    by_kind = {}
    for row in result['rows']:
        by_kind.setdefault(row['kind'], []).append(row)

    # Related private chat + common group session rows carry original chat username & message anchor.
    second_row = next(r for r in by_kind['session'] if r['chat'] == SECOND)
    room_row = next(r for r in by_kind['session'] if r['chat'] == ROOM)
    assert isinstance(second_row['anchor'], str) and second_row['anchor']
    assert isinstance(room_row['anchor'], str) and room_row['anchor']
    assert isinstance(second_row['time'], int)

    # Moments post carries contact username & real Moments post id anchor ('42').
    post_row, = by_kind['post']
    assert post_row['chat'] == PEER and post_row['anchor'] == '42' and post_row['time'] == now

    # Image row carries contact username & message anchor.
    image_row, = by_kind['image']
    assert image_row['chat'] == PEER and isinstance(image_row['anchor'], str) and image_row['anchor']

    # Selecting the Moments post returns detail with text + chat + anchor.
    detail_result = reply_context.approval_sources(
        rig[0], scope, item, assist, store, iter_message_pages,
        threading.Event(), lambda: None, selected=('post', post_row['id']),
    )
    assert detail_result['detail'] == post_row | dict(text='周六去植物园')
