"""Use synthetic media and the real chat reader; never open a source folder."""

import asyncio
from contextlib import closing
from hashlib import md5
import sqlite3

import httpx
import pytest

from test_chat_export_formats import ACCOUNT, BASE, PEER, SECOND, SID, rig
from wechat_decrypt_tool.api import app


TABLE = f'Msg_{md5(PEER.encode()).hexdigest()}'
ANCHOR = f'message_0:{TABLE}:7'
DIGEST = md5(b'synthetic media').hexdigest()


def add_message(account, local_type, xml):
    with closing(sqlite3.connect(account / 'message_0.db')) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (7, ?, ?, 7, 2, ?, ?, NULL)', (SID, local_type, BASE, xml))


def inspect(*, client_ip='127.0.0.1', account=ACCOUNT, **body):
    async def run():
        transport = httpx.ASGITransport(app=app, client=(client_ip, 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            return await client.post('/api/attachments/local-path', params={'account': account},
                                     json={'username': PEER, 'anchor': ANCHOR, **body})
    return asyncio.run(run())


@pytest.mark.parametrize('kind, local_type, xml, ext', [
    ('image', 3, f'<msg><img md5="{DIGEST}"/></msg>', 'dat'),
    ('video', 43, f'<msg><videomsg md5="{DIGEST}"/></msg>', 'mp4'),
    ('emoji', 47, f'<msg><emoji md5="{DIGEST}"/></msg>', 'gif'),
    ('file', (6 << 32) | 49, f'<msg><appmsg><type>6</type><md5>{DIGEST}</md5></appmsg></msg>', 'pdf'),
])
def test_inspector_returns_only_the_path_for_the_original_attachment(rig, kind, local_type, xml, ext):
    account, _ = rig
    add_message(account, local_type, xml)
    path = account / 'resource' / DIGEST[:2] / f'{DIGEST}.{ext}'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'synthetic media')
    before = {p: p.stat().st_mtime_ns for p in account.rglob('*') if p.is_file()}
    result = inspect()
    assert result.status_code == 200, result.text
    assert result.json() == {'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR, 'renderType': kind,
                             'serverIdStr': str(SID), 'createTime': BASE, 'localMediaPath': str(path)}
    assert result.headers['cache-control'] == 'no-store'
    assert before == {p: p.stat().st_mtime_ns for p in account.rglob('*') if p.is_file()}
    path.unlink()
    missing = inspect()
    assert missing.status_code == 200 and missing.json()['localMediaPath'] is None


def test_inspector_rejects_wrong_source_and_remote_requests(rig, monkeypatch):
    account, _ = rig
    add_message(account, 10000, '<sysmsg type="revokemsg"><revokemsg/></sysmsg>')
    before = set(account.rglob('*'))
    assert inspect(account=' ').status_code == 422
    assert inspect(account='wxid_missing').status_code == 404
    assert inspect(username=SECOND).status_code == 422
    assert inspect(anchor=f'message_0:{TABLE}:99').status_code == 404
    assert inspect(localMediaPath='foreign.dat').status_code == 422
    assert inspect().status_code == 422
    assert set(account.rglob('*')) == before
    monkeypatch.setenv('WECHAT_TOOL_ALLOW_REMOTE_CALLS', '1')
    assert inspect(client_ip='192.0.2.9').status_code == 403


def test_inspector_distinguishes_invalid_metadata_from_missing_files(rig):
    add_message(rig[0], 47, '<msg><emoji md5="../foreign"/></msg>')
    response = inspect()
    assert response.status_code == 422
    assert '定位信息' in response.json()['detail']


def test_inspector_distinguishes_no_source_from_invalid_source(rig):
    account, _ = rig
    add_message(account, 3, f'<msg><img md5="{DIGEST}"/></msg>')
    unavailable = inspect()
    assert unavailable.status_code == 404 and '媒体来源' in unavailable.json()['detail']
    (account / '_source.json').write_text('{', encoding='utf-8')
    broken = inspect()
    assert broken.status_code == 500 and '读取' in broken.json()['detail']


def test_inspector_resolves_file_id_in_conversation_cache(rig, monkeypatch):
    from wechat_decrypt_tool import media_helpers

    account, _ = rig
    add_message(account, 3, '<msg><img cdnthumburl="fixtureid"/></msg>')
    wxid = account.parent.parent / 'synthetic-source'
    monkeypatch.setattr(media_helpers, '_resolve_account_wxid_dir', lambda _: wxid)
    monkeypatch.setattr(media_helpers, '_resolve_account_db_storage_dir', lambda _: None)
    path = wxid / 'cache' / 'Message' / md5(PEER.encode()).hexdigest() / 'Thumb' / 'fixtureid_t.dat'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'original')
    assert inspect().json()['localMediaPath'] == str(path)


def test_existing_attachment_endpoint_still_rejects_emoji(rig):
    add_message(rig[0], 47, f'<msg><emoji md5="{DIGEST}"/></msg>')

    async def run():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            return await client.get('/api/attachments/content', params={
                'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR,
            })
    response = asyncio.run(run())
    assert response.status_code == 422 and '不是文件' in response.json()['detail']


def test_inspector_subtype_uses_the_outer_application_type_in_history_and_around(rig):
    add_message(rig[0], 49, '<msg><appmsg><title>Reply</title><refermsg><type>3</type><content>Picture</content>'
                            '</refermsg><type>57</type></appmsg></msg>')

    async def run():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            for suffix, params in [('', {}), ('/around', {'anchor_id': ANCHOR, 'before': 0, 'after': 0})]:
                response = await client.get('/api/chat/messages' + suffix,
                                            params={'account': ACCOUNT, 'username': PEER, **params})
                assert response.status_code == 200, response.text
                message, = [item for item in response.json()['messages'] if item['id'] == ANCHOR]
                assert (message['type'], message['subType'], message['quoteType']) == (49, 57, '3')
                assert 'localMediaPath' not in message

    asyncio.run(run())


def test_inspector_uses_the_scoped_hardlink_index_and_reports_damage(rig, monkeypatch):
    from wechat_decrypt_tool import media_helpers

    account, _ = rig
    add_message(account, 3, f'<msg><img md5="{DIGEST}"/></msg>')
    wxid = account.parent.parent / 'synthetic-source'
    monkeypatch.setattr(media_helpers, '_resolve_account_wxid_dir', lambda _: wxid)
    monkeypatch.setattr(media_helpers, '_resolve_account_db_storage_dir', lambda _: None)
    path = wxid / 'msg' / 'attach' / md5(PEER.encode()).hexdigest() / '1' / 'Img' / 'original.dat'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'original')
    with closing(sqlite3.connect(account / 'hardlink.db')) as db, db:
        db.execute('CREATE TABLE image_hardlink_info(md5, dir1, dir2, file_name, file_size, modify_time)')
        db.execute('INSERT INTO image_hardlink_info VALUES (?, 0, 1, ?, 8, 0)', (DIGEST, path.name))
    assert inspect().json()['localMediaPath'] == str(path)
    with closing(sqlite3.connect(account / 'hardlink.db')) as db, db:
        db.execute('UPDATE image_hardlink_info SET file_name=?', (str(account / 'contact.db'),))
    assert inspect().status_code == 422
    (account / 'hardlink.db').write_bytes(b'broken')
    error = inspect()
    assert error.status_code == 500 and '读取' in error.json()['detail']
    assert str(account) not in error.text


def test_file_content_and_check_share_resource_resolution_and_block_escape(rig, monkeypatch):
    from wechat_decrypt_tool import media_helpers

    account, _ = rig
    payload = b'synthetic resource file'
    digest = md5(payload).hexdigest()
    xml = (
        f'<msg><appmsg><title>spec.txt</title><type>6</type>'
        f'<appattach><totallen>{len(payload)}</totallen><fileext>txt</fileext></appattach>'
        f'<md5>{digest}</md5></appmsg></msg>'
    )
    add_message(account, (6 << 32) | 49, xml)
    path = account / 'resource' / digest[:2] / f'{digest}.txt'
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)

    async def run():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            check = await client.get('/api/attachments/file-check', params={
                'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR,
            })
            content = await client.get('/api/attachments/content', params={
                'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR,
            })
            path.unlink()
            missing = await client.get('/api/attachments/content', params={
                'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR,
            })
            return check, content, missing

    check, content, missing = asyncio.run(run())
    assert check.status_code == 200 and check.json()['local'] is True and check.json()['digest'] == digest
    assert content.status_code == 200 and content.content == payload
    assert missing.status_code == 404

    # Escaping hardlink path is also rejected by /api/attachments/content
    wxid = account.parent.parent / 'synthetic-source'
    (wxid / 'msg' / 'file' / '2025-06').mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(media_helpers, '_resolve_account_wxid_dir', lambda _: wxid)
    monkeypatch.setattr(media_helpers, '_resolve_account_db_storage_dir', lambda _: None)
    with closing(sqlite3.connect(account / 'hardlink.db')) as db, db:
        db.execute('CREATE TABLE file_hardlink_info(md5, dir1, dir2, file_name, file_size, modify_time)')
        db.execute('INSERT INTO file_hardlink_info VALUES (?, 0, 0, ?, ?, 0)',
                   (digest, str(account / 'contact.db'), len(payload)))

    async def run_escape():
        transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 18080))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as client:
            return await client.get('/api/attachments/content', params={
                'account': ACCOUNT, 'username': PEER, 'anchor': ANCHOR,
            })

    escaped = asyncio.run(run_escape())
    assert escaped.status_code == 422 and '不属于当前账号' in escaped.json()['detail']
