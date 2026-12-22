"""Real SQLite, account leases and local-only HTTP search; no model or live WeChat."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from tools.seed_ui_search import A, B, NOTES, EPOCH, OTHER, PEER, POST, SAMPLE, seed, anchor
from wechat_decrypt_tool.ai import service
from wechat_decrypt_tool.ai.agent_tools import attachment_message_signature, normalize
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.attachment_service import attachment_key


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(root))
    oracle = seed(root)
    store = AIStore(root / 'ai')
    monkeypatch.setattr(service, '_service', service.AIService(store=store))
    client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8080))

    def search(source, q='松针', account=A, **options):
        response = client.get('/api/search', params=dict(account=account, q=q, source=source, **options))
        assert response.status_code == 200, response.text
        result = response.json()
        assert (result['account'], result['source'], result['query']) == (account, source, q)
        return result
    yield SimpleNamespace(query=search, oracle=oracle, client=client, store=store, db=root / 'databases' / A)
    client.close()


def extract(local):
    source = dict(username=PEER, anchor=anchor(PEER, 101))
    response = local.client.get('/api/attachments/content', params={'account': A, **source})
    assert '白桦' in response.content.decode()
    response = local.client.post('/api/attachments/extract', params=dict(account=A), json=source)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'complete'


def test_all_seven_with_actual_extraction_and_distinct_targets(local):
    query = local.query
    assert query('documents')['items'][0]['matched_fields'] == ['filename']
    assert query('documents', '青瓦')['items'][0]['title'] == SAMPLE
    assert not query('documents', '白桦')['items']
    assert not query('documents', '青瓦 白桦')['items']
    assert not query('chat', '青瓦')['items']
    assert query('ocr')['coverage']['counts']['not_extracted'] == 1
    assert query('chat')['items'][0]['conversation_name'] == '林舟'
    extract(local)
    for source, (identity, fields, _) in local.oracle['松针'].items():
        result = query(source)
        assert result['status'] == 'ready'
        assert [(item['id'], item['matched_fields']) for item in result['items']] == [(identity, fields)]
        if source != 'notes':
            assert result['snapshotGeneration'] == 'legacy'
        assert not result['has_more'] and result['next_offset'] == 1
    assert query('documents', '白桦')['items'][0]['matched_fields'] == ['extracted_text']
    assert query('documents', '青瓦 白桦')['items'][0]['matched_fields'] == ['filename', 'extracted_text']
    assert query('contacts', '林舟 松针', end_time=1)['items'][0]['username'] == 'wxid_twin'
    assert query('favorites', '松针 调色')['items'][0]['serverId'] == '6001'
    assert query('sns')['items'][0]['id'] == str(POST)


def test_file_ocr_is_searchable_alone_but_not_duplicated_when_files_are_selected(local):
    # A scan sent as a file has both a name and a valid OCR cache.
    with closing(sqlite3.connect(local.db / 'chat_search_index.db')) as index, index:
        index.execute("UPDATE message_fts SET payload_json=json_set(payload_json,'$.title','松针.pdf') "
                      "WHERE username=? AND local_id=101", (PEER,))
        message = json.loads(index.execute("SELECT payload_json FROM message_fts WHERE username=? AND local_id=101",
                                           (PEER,)).fetchone()[0])
    with local.store.connection() as db:
        cached = json.loads(db.execute("SELECT body FROM records WHERE id=?",
                            (attachment_key(A, OTHER, anchor(OTHER, 103)),)).fetchone()[0])
        cached.update(username=PEER, anchor=message['id'],
                      message_signature=attachment_message_signature(normalize(A, PEER, message)))
        db.execute("INSERT INTO records VALUES (?,?,?,?,?)",
                   ('local_media_text', attachment_key(A, PEER, message['id']), A, json.dumps(cached), EPOCH))
    assert local.query('documents')['items'][0]['matched_fields'] == ['filename', 'extracted_text']
    both = local.query('ocr')
    assert {item['id'] for item in both['items']} == {message['id'], anchor(OTHER, 103)}
    images = local.query('ocr', images_only=True, limit=1)
    assert [item['id'] for item in images['items']] == [anchor(OTHER, 103)]
    assert not images['has_more']


def test_all_file_identities_before_paging_and_authoritative_anchors(local):
    expected = local.oracle['青杉'][A]
    assert len(expected) == 45
    assert expected[0]['name'] == expected[1]['name'] and expected[0]['username'] != expected[1]['username']
    with closing(sqlite3.connect(local.db / 'chat_search_index.db')) as db, db:
        db.execute("INSERT INTO message_meta SELECT 9901,text,username,render_type,create_time,sort_seq,local_id,"
                   "server_id,local_type,db_stem,table_name,sender_username,is_hidden,is_official,is_sent,mentions_self "
                   "FROM message_meta WHERE username=? AND local_id=88", (OTHER,))
        db.execute("INSERT INTO message_fts SELECT * FROM message_fts WHERE username=? AND local_id=88", (OTHER,))
        row = db.execute("SELECT max(rowid) FROM message_fts").fetchone()[0]
        db.execute("UPDATE message_fts SET rowid=9901 WHERE rowid=?", (row,))
    found = []
    for offset, count in [(0, 20), (20, 20), (40, 5)]:
        page = local.query('documents', '青杉', offset=offset, start_time=EPOCH - 2700, end_time=EPOCH - 60)
        assert len(page['items']) == count
        assert page['next_offset'] == offset + count and page['has_more'] == (offset != 40)
        found.extend(row['id'] for row in page['items'])
    assert found == [r['id'] for r in expected]
    assert [row['id'] for row in local.query('documents', '青杉', B)['items']] == [local.oracle['青杉'][B][0]['id']]
    for rank in (12, 13, 42, 43):
        row = expected[rank - 1]
        response = local.client.get('/api/chat/messages/around', params=dict(
            account=A, username=row['username'], anchor_id=row['id'], before=1, after=1)).json()
        assert response['messages'][response['anchorIndex']]['id'] == row['id']
        assert response['anchorServerId'] == str(response['messages'][response['anchorIndex']]['serverId'])


def test_visibility_provenance_and_ordinary_mentions(local):
    extract(local)
    with local.store.connection() as db:
        db.execute("UPDATE records SET body=json_set(body,'$.message_signature.time',0) WHERE id=?",
                   (attachment_key(A, PEER, anchor(PEER, 101)),))
        db.execute("UPDATE records SET body=json_set(body,'$.message_signature.time',0) WHERE id=?",
                   (attachment_key(A, OTHER, anchor(OTHER, 103)),))
    assert local.query('documents')['items'][0]['matched_fields'] == ['filename']
    assert not local.query('documents', '白桦')['items']
    assert not local.query('ocr')['items']
    assert local.query('chat')['items'][0]['id'] == anchor(PEER, 102)
    with closing(sqlite3.connect(local.db / 'chat_search_index.db')) as db, db:
        db.execute('UPDATE message_meta SET is_hidden=1 WHERE username=?', (PEER,))
        db.execute('UPDATE message_meta SET is_official=1 WHERE username=?', (OTHER,))
    assert not local.query('documents', '青杉')['items']
    assert not local.query('chat')['items']
    assert not local.client.get('/api/attachments', params=dict(account=A)).json()['items']
    assert local.query('notes')['items']


def test_old_records_and_dates_matched_before_pagination(local):
    for source, term, identity in [('favorites', '调色记录', '1:6001'), ('sns', '合成动态', str(POST + 1))]:
        page = local.query(source, term, offset=120, limit=3)
        assert len(page['items']) == 3 and page['has_more']
        last = local.query(source, term, offset=page['next_offset'], limit=3)
        assert last['items'][-1]['id'] == identity and not last['has_more']
        assert not local.query(source, start_time=EPOCH + 1)['items']
        assert local.query(source, start_time=EPOCH, end_time=EPOCH)['items']
    with closing(sqlite3.connect(local.db / 'contact.db')) as db, db:
        db.execute("UPDATE contact SET flag=8 WHERE username='wxid_twin'")
    assert not local.query('contacts')['items']


def test_failures_are_local_to_the_source_and_notes_need_no_chat(local):
    for source in ('sns', 'favorites'):
        assert local.query(source, account=B)['status'] == 'unavailable'
    for source in local.oracle['松针']:
        result = local.query(source, account=NOTES)
        if source == 'notes':
            assert result['items'][0]['id'] == 'note-' + NOTES
        else:
            assert result['status'] == 'unavailable' and not result['items']
    (local.db / 'sns.db').write_bytes(b'corrupt')
    response = local.client.get('/api/search', params=dict(account=A, q='松针', source='sns'))
    assert response.status_code == 500 and 'sns' in response.json()['detail']
    (local.db / 'chat_search_index.db').unlink()
    for source in ('contacts', 'favorites', 'notes'):
        assert local.query(source)['items']
    assert not (local.db / 'chat_search_index.db').exists()


def test_broken_records_do_not_look_empty_or_hide_other_sources(local):
    with closing(sqlite3.connect(local.db / 'favorite.db')) as db, db:
        db.execute("UPDATE fav_db_item SET content='<broken' WHERE local_id=1")
    response = local.client.get('/api/search', params=dict(account=A, q='松针', source='favorites'))
    assert response.status_code == 500 and '无法解析' in response.json()['detail']
    # Keep the account eligible while breaking contact lookup, not the SQLite header.
    with closing(sqlite3.connect(local.db / 'contact.db')) as db, db:
        db.execute('ALTER TABLE contact RENAME TO missing_columns')
    response = local.client.get('/api/search', params=dict(account=A, q='松针', source='contacts'))
    assert response.status_code == 500
    chat = local.query('chat')
    assert chat['items'][0]['id'] == anchor(PEER, 102)
    assert '读取失败' in chat['coverage']['identity_warning']
    assert local.query('notes')['items']
    (local.db / 'contact.db').write_bytes(b'corrupt')
    assert local.query('chat')['status'] == 'unavailable'
    assert '不可读' in local.query('contacts')['coverage']['message']
    assert local.query('notes')['items']


def test_direct_originals_check_full_identity_outside_first_page(local):
    def favorites(**params):
        return local.client.get('/api/favorites', params={'account': A, **params})

    assert all(item['localId'] != 1 for item in favorites().json()['items'])
    assert favorites(target_local_id=1).status_code == 422
    assert not favorites(target_local_id=1, target_server_id='6002').json()['items']
    page = favorites(target_local_id=1, target_server_id='6001').json()
    assert page['account'] == A and page['snapshotGeneration'] == local.query('favorites')['snapshotGeneration']
    assert [(row['localId'], row['serverIdStr']) for row in page['items']] == [(1, '6001')]

    def timeline(**params):
        return local.client.get('/api/sns/timeline', params={'account': A, 'source': 'decrypted', **params})

    assert all(item['id'] != str(POST) for item in timeline().json()['timeline'])
    page = timeline(post_id=str(POST)).json()
    assert page['account'] == A and page['snapshotGeneration'] == local.query('sns')['snapshotGeneration']
    assert [item['id'] for item in page['timeline']] == [str(POST)]
    assert timeline(post_id=str(2 ** 64)).status_code == 422
    assert timeline(post_id=str(POST - 1)).json()['timeline'] == []
    with closing(sqlite3.connect(local.db / 'sns.db')) as db, db:
        db.execute('UPDATE SnsTimeLine SET tid=-1 WHERE tid=?', (POST,))
    assert timeline(post_id=str(2 ** 64 - 1)).json()['timeline'][0]['id'] == str(2 ** 64 - 1)


def test_http_boundaries(local):
    for extra in ({'q': ' '}, {'q': '1 2 3 4 5 6 7 8 9'}, {'source': 'other'}, {'start_time': 3, 'end_time': 2},
                  {'source': 'documents', 'images_only': True}):
        assert local.client.get('/api/search', params={'account': A, 'q': '松针', **extra}).status_code == 422
    remote = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.4', 8000))
    assert remote.get('/api/search', params=dict(account=A, source='contacts', q='松针')).status_code == 403
    assert local.client.get('/api/search', params=dict(account='wxid_missing', q='松针')).status_code == 404
    assert local.client.get('/api/search', params=dict(account=A, q='松针')).json()['source'] == 'chat'


def test_original_file_proof_is_bound_to_message_and_candidate(local):
    import hashlib
    from tools.seed_ui_search import table

    params = dict(account=A, username=PEER, anchor=anchor(PEER, 101))
    def proof(**changes):
        return local.client.get('/api/attachments/file-check', params={**params, **changes})

    candidate = local.db / 'synthetic/msg/file/2025-06/101.txt'
    original = candidate.read_bytes()
    response = proof()
    assert response.status_code == 200, response.text
    first = response.json()
    assert first['local'] and first['digest'] == hashlib.md5(original).hexdigest()
    assert first['size'] == len(original) and first['anchor'] == params['anchor']
    assert response.headers['cache-control'] == 'no-store' and str(local.db) not in response.text
    assert proof(username=OTHER).status_code >= 400
    assert proof(account=B).status_code >= 400
    assert proof(anchor=anchor(PEER, 102)).status_code == 422
    replacement = candidate.with_suffix('.replacement')
    replacement.write_bytes(b'x' * len(original))
    replacement.replace(candidate)
    assert proof().json()['version'] != first['version']
    candidate.unlink()
    assert proof().json()['local'] is False
    with closing(sqlite3.connect(local.db / 'message_0.db')) as db, db:
        db.execute(f"UPDATE {table(PEER)} SET message_content=replace(replace(message_content,"
                   "'<md5>', '<refermsg><md5>'), '</md5>', '</md5></refermsg>') WHERE local_id=101")
    assert proof().json()['digest'] is None


def test_image_variant_is_proven_by_delivered_bytes_and_message(local):
    from hashlib import md5
    from tools.seed_ui_search import CARD, table

    digest = md5(CARD).hexdigest()
    params = dict(account=A, username=OTHER, anchor=anchor(OTHER, 103))
    route = '/api/chat/media/image'
    for attrs, label in [('', 'unknown'), ('cdnthumbmd5', 'thumbnail'), ('cdnmidimgmd5', 'standard'),
                         ('hdmd5', 'original'), ('hdmd5 cdnthumbmd5', 'unknown')]:
        fields = ' '.join(f'{key}="{digest}"' for key in attrs.split())
        xml = f'<msg><img md5="{digest}" {fields}/><refermsg><img hdmd5="{digest}"/></refermsg></msg>'
        with closing(sqlite3.connect(local.db / 'message_0.db')) as db, db:
            db.execute(f"UPDATE {table(OTHER)} SET message_content=? WHERE local_id=103", (xml,))
        response = local.client.get(route, params=dict(params, md5=digest))
        assert response.status_code == 200 and response.content == CARD, response.content[:170]
        assert response.headers['X-Image-Variant'] == label
        copied = local.client.get('/api/attachments/content', params=params)
        assert copied.status_code == 200 and copied.content == CARD, copied.content[:170]
        assert copied.headers['X-Image-Variant'] == label
    wrong = local.client.get(route, params=dict(params, md5=digest, anchor=anchor(PEER, 101)))
    assert wrong.status_code in (404, 422)


def test_attachment_archive_retry_identity_and_reconciliation(local, monkeypatch):
    from pathlib import Path
    root = local.db / 'synthetic/msg/file/2025-06'
    client = local.client
    params = {'account': A}
    folder = client.post('/api/library/folders', params=params, json={'name': 'Archive'}).json()['id']
    data = client.get('/api/attachments', params=dict(params, q='青杉', limit=12)).json()
    selected = data['items']
    assert len(selected) == 12 and selected[0]['name'] == selected[1]['name']

    def action(item, verb='copy', generation=data['snapshotGeneration']):
        return client.post('/api/library/attachment-archive', params=params, json=dict(
            folder_id=folder, source={'username': item['username'], 'anchor': item['id'], 'create_time': item['create_time'],
                                      'render_type': item['kind']}, snapshot_generation=generation, action=verb))

    def records():
        return client.get('/api/library/items', params=dict(params, folder_id=folder)).json()

    for n in (98, 96):
        (root/f'{n}.txt').rename(root/f'{n}.saved')
    original = Path.open
    def deny_one(path, *args, **kwargs):
        if path == root/'94.txt':
            raise PermissionError(13, 'no read')
        return original(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', deny_one)
        results = [action(item, 'check').json() for item in selected]
        assert [r['state'] for r in results].count('located') == 9, results
        assert results[1]['state'] == results[3]['state'] == 'missing'
        assert results[5]['state'] == 'unreadable'
        assert not records()
        for row, result in zip(selected, results):
            if result['state'] == 'located':
                receipt = action(row)
                assert receipt.status_code == 200 and receipt.json()['state'] == 'saved', receipt.text
    assert len(records()) == 9
    for n in (98, 96):
        (root/f'{n}.saved').rename(root/f'{n}.txt')
    for index in (1, 3, 5):
        assert action(selected[index]).json()['state'] == 'saved'
    copies = records()
    assert len(copies) == 12
    assert {(c['source']['username'], c['source']['anchor']) for c in copies} == {(i['username'], i['id']) for i in selected}
    for entry in copies:
        key = entry['source']['anchor'].split(':')[-1]
        assert entry['verified'] is False
        downloaded = client.get(f"/api/library/items/{entry['id']}/attachment", params=params)
        assert downloaded.content == (root/f'{key}.txt').read_bytes()
    repeated = action(selected[0]).json()
    assert repeated['state'] == 'saved' and repeated['item_id'] == action(selected[0], 'check').json()['item_id']
    assert action(selected[1], generation='other').status_code == 409
    assert len(records()) == 12
    assert action({**selected[0], 'id': selected[1]['id']}).json()['state'] == 'unavailable'
    from wechat_decrypt_tool.routers.library import service as library
    path = library().attachment_path(A, repeated['item_id'])
    path.write_bytes(b'corrupted')
    assert action(selected[0], 'check').status_code == 409
    assert action(selected[0]).status_code == 409 and len(records()) == 12


def test_image_archive_provenance_and_missing_between_check_and_copy(local):
    client = local.client
    params = dict(account=A)
    folder = client.post('/api/library/folders', params=params, json={'name': 'Images'}).json()['id']
    data = client.get('/api/attachments', params=params).json()
    source = dict(username=OTHER, anchor=anchor(OTHER, 103))
    def perform(mode, src):
        return client.post('/api/library/attachment-archive', params=params, json=dict(
            folder_id=folder, source=src, snapshot_generation=data['snapshotGeneration'], action=mode)).json()

    assert perform('check', source)['image_variant'] == 'unknown'
    saved = perform('copy', source)
    assert saved['state'] == 'saved' and '画质未知' in saved['message']
    file = dict(username=PEER, anchor=anchor(PEER, 99))
    assert perform('check', file)['state'] == 'located'
    (local.db/'synthetic/msg/file/2025-06/99.txt').unlink()
    assert perform('copy', file)['state'] == 'missing'
    assert len(client.get('/api/library/items', params=dict(params, folder_id=folder)).json()) == 1
    # Single-item save still accepts a separate intentional copy and user metadata.
    manual = client.post('/api/library/items', params=params, json=dict(folder_id=folder, source=source, kind='attachment', notes='Note'))
    assert manual.status_code == 200 and manual.json()['notes'] == 'Note'


def test_topic_search_keeps_manual_versions_and_freezes_paging(local):
    from wechat_decrypt_tool.routers.library import service as library

    client = local.client
    params = dict(account=A)
    folder = client.post('/api/library/folders', params=params, json={'name': 'Topic'}).json()['id']
    url = f'/api/library/folders/{folder}'
    criteria = dict(scope='global', username='', query='青杉', retrieval_mode='keyword', render_types='file',
                    start_time=EPOCH-480, end_time=EPOCH-60)
    searches = '/api/library/searches'
    def new_search(fields):
        return client.post(searches, params=params, json=dict(name='Saved', criteria=fields)).json()['id']
    def bind(identifier, status=200):
        result = client.put(url+'/search', params=params, json=dict(search_id=identifier))
        assert result.status_code == status, result.text
    def check(**fields):
        response = client.post(url+'/matches', params=params, json=dict(search_id=search, **fields))
        assert response.status_code == 200, response.text
        return response.json()
    def dossier():
        return client.get(url+'/dossier', params=params).json()

    search = new_search(criteria)
    bind(search)
    assert dossier()['search_id'] == search
    assert client.put(url+'/search', params=dict(account=B), json=dict(search_id=search)).status_code == 404
    bind(new_search({**criteria, 'retrieval_mode': 'hybrid'}), 422)
    first = check()
    assert first['complete'] and len(first['candidates']) == 8, first
    fixed = {key: first[key] for key in ('token', 'as_of')}
    signatures = [row['signature'] for row in first['candidates']]
    assert len(check(**fixed, selected=signatures[:5])['candidates']) == 3
    original = client.post(url+'/versions', params=params, json=dict(name='First', expected_token=dossier()['token'])).json()
    assert len(original['items']) == 5
    remaining = check(**fixed, selected=signatures[5:7])
    assert len(remaining['candidates']) == 1
    assert check(**fixed, selected=signatures[5:7])['candidates'] == remaining['candidates']
    assert dossier()['item_count'] == 7
    assert client.get(url+'/versions/'+original['id'], params=params).json()['items'] == original['items']

    with library().store.connection() as db:
        row = db.execute("SELECT id,body FROM records WHERE kind='library_item' AND id=?", (original['items'][0]['id'],)).fetchone()
        archived = json.loads(row['body'])
        archived['source']['text'] = archived['content'] = 'Original draft'
        library().put(db, 'library_item', archived)
    changes = check()['candidates']
    assert len(changes) == 2 and sum(item['changed'] for item in changes) == 1
    assert client.get(url+'/versions/'+original['id'], params=params).json()['items'] == original['items']
    search = new_search({**criteria, 'start_time': None, 'end_time': None, 'relative_days': 1})
    bind(search)
    start = check(as_of=EPOCH, limit=2)
    second = check(as_of=EPOCH, limit=2, offset=2, token=start['token'])
    assert start['end'] == second['end'] == EPOCH and start['start'] == second['start'] == EPOCH - 86400
    changed = dict(search_id=search, as_of=EPOCH+86400, offset=2, limit=2, token=start['token'])
    assert client.post(url+'/matches', params=params, json=changed).status_code == 409
    assert client.delete(searches+'/'+search, params=params).status_code == 200
    assert dossier()['search_id'] == search
    assert client.post(url+'/matches', params=params, json=dict(search_id=search)).status_code == 404
    bind(None)
    assert dossier()['search_id'] is None


def test_vcf_selection_is_scoped_confirmed_and_shared_between_savers(local, tmp_path):
    from hashlib import sha256
    from pathlib import Path

    note = "中文，标点,分号;斜线\\\r\n另一行：" + "甲乙丙🌿" * 15
    with closing(sqlite3.connect(local.db / "contact.db")) as db, db:
        db.execute("ALTER TABLE contact ADD COLUMN phone TEXT")
        db.executemany("INSERT INTO contact (username, nick_name, remark, phone, local_type, flag) "
                       "VALUES (?, '同名', ?, ?, ?, ?)", [
            ('wxid_first', '', None, 1, 3), ('wxid_second', note, '+1 202-555-0106', 1, 3),
            (A, '', '123', 1, 3), ('wxid_blocked', '', None, 1, 8), ('wxid_ex', 'x', None, 3, 1),
            ('gh_company', '', None, 1, 3), ('abc@chatroom', '', None, 1, 3), ('corp@openim', '', None, 1, 3),
        ])
        db.execute("CREATE TABLE stranger AS SELECT * FROM contact WHERE username='wxid_first'")
        db.execute("UPDATE stranger SET username='wxid_stranger'")
    web = '/api/chat/contacts/export/vcf'
    desktop = '/api/chat/contacts/export'
    scope = dict(account=A, keyword="同名")
    preview = local.client.post(web, json=scope)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert {x["username"] for x in data["cards"]} == {'wxid_first', 'wxid_second'}
    assert all(x['name'] == '同名' for x in data["cards"])
    chosen = dict(scope, preview_id=data["previewId"], selected_usernames=['wxid_first', 'wxid_second'])
    native = dict(chosen, format="vcf", output_dir=str(tmp_path / 'export'))
    for changes in [
        dict(selected_usernames=[]), dict(selected_usernames=['wxid_first'] * 2),
        dict(selected_usernames=['wxid_stranger']), dict(selected_usernames=['corp@openim']),
        dict(selected_usernames=[PEER]), dict(account=B), dict(account=None),
        dict(keyword='林舟'), dict(contact_types=dict(friends=False)), dict(preview_id=None),
    ]:
        for url, payload in [(web, chosen), (desktop, native)]:
            assert local.client.post(url, json=dict(payload, **changes)).status_code in (400, 409)
    assert local.client.post(desktop, json=dict(native, format='json')).status_code == 400
    assert not (tmp_path / 'export').exists()
    response = local.client.post(web, json=chosen)
    assert response.status_code == 200, response.text
    raw = response.json()['content'].encode()
    assert raw.count(b'BEGIN:VCARD\r\nVERSION:4.0') == raw.count(b'FN:') == 2
    assert len(set(line for line in raw.splitlines() if line.startswith(b'UID:'))) == 2
    assert raw.count(b'TEL;VALUE=text:+1 202-555-0106\r\n') == raw.count(b'TEL') == 1
    assert b'wxid_' not in raw and b'\r\n ' in raw
    assert all(len(line) <= 75 and line.decode() for line in raw.splitlines())
    unfolded = raw.decode().replace('\r\n ', '')
    assert r'NOTE:中文，标点\,分号\;斜线\\\n另一行：' + '甲乙丙🌿' * 15 in unfolded
    saved = local.client.post(desktop, json=native)
    assert saved.status_code == 200, saved.text
    assert saved.json()['count'] == 2
    path = Path(saved.json()['outputPath'])
    assert path.suffix == '.vcf' and path.read_bytes() == raw
    assert json.loads(Path(saved.json()['integrityManifestPath']).read_bytes())['files'] == [
        dict(path=path.name, size=len(raw), sha256=sha256(raw).hexdigest())]
    listed = local.client.get('/api/chat/contacts', params=scope).json()['contacts']
    assert listed and all("phone" not in item for item in listed)
    with closing(sqlite3.connect(local.db / 'contact.db')) as db, db:
        db.execute("UPDATE contact SET phone='123' WHERE username='wxid_first'")
    assert local.client.post(desktop, json=native).status_code == 409
    assert local.client.post(web, json=chosen).status_code == 409


def test_file_attachment_resource_and_file_id_unified_resolution(local, monkeypatch):
    import asyncio
    from hashlib import md5
    from pathlib import Path
    from fastapi import HTTPException
    from tools.seed_ui_search import table
    from wechat_decrypt_tool import attachment_service
    from wechat_decrypt_tool.routers import chat as chat_router

    client = local.client
    params = dict(account=A)
    folder = client.post('/api/library/folders', params=params, json={'name': 'UnifiedFiles'}).json()['id']
    generation = client.get('/api/attachments', params=params).json()['snapshotGeneration']

    def insert_file_msg(local_id, title, body_bytes):
        digest = md5(body_bytes).hexdigest()
        xml = (
            f'<msg><appmsg><title>{title}</title><type>6</type>'
            f'<appattach><totallen>{len(body_bytes)}</totallen><fileext>txt</fileext></appattach>'
            f'<md5>{digest}</md5></appmsg></msg>'
        )
        with closing(sqlite3.connect(local.db / 'message_0.db')) as db, db:
            db.execute(
                f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)',
                (local_id, 700000 + local_id, (6 << 32) | 49, EPOCH + local_id, local_id, xml),
            )
        return anchor(PEER, local_id), digest

    # (a) File existing ONLY under account_dir/resource (no hardlink.db row, even without wxid_dir)
    res_bytes = '资源目录专属合同正文。'.encode('utf-8')
    res_anchor, res_digest = insert_file_msg(201, 'resource-only.txt', res_bytes)
    res_path = local.db / 'resource' / res_digest[:2] / f'{res_digest}.txt'
    res_path.parent.mkdir(parents=True, exist_ok=True)
    res_path.write_bytes(res_bytes)

    res_src = dict(username=PEER, anchor=res_anchor)
    res_proof = client.get('/api/attachments/file-check', params={**params, **res_src})
    assert res_proof.status_code == 200, res_proof.text
    res_proof_json = res_proof.json()
    assert res_proof_json['local'] is True
    assert res_proof_json['digest'] == res_digest
    assert res_proof_json['size'] == len(res_bytes)

    res_content = client.get('/api/attachments/content', params={**params, **res_src})
    assert res_content.status_code == 200 and res_content.content == res_bytes
    assert md5(res_content.content).hexdigest() == res_proof_json['digest']

    res_extract = client.post('/api/attachments/extract', params=params, json=res_src)
    assert res_extract.status_code == 200, res_extract.text
    assert res_extract.json()['status'] == 'complete'
    assert '资源目录专属合同正文' in res_extract.json()['text_excerpt']

    res_check = client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder, source=res_src, snapshot_generation=generation, action='check'))
    assert res_check.status_code == 200 and res_check.json()['state'] == 'located', res_check.text
    res_copy = client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder, source=res_src, snapshot_generation=generation, action='copy'))
    assert res_copy.status_code == 200 and res_copy.json()['state'] == 'saved', res_copy.text
    res_archived = client.get(f"/api/library/items/{res_copy.json()['item_id']}/attachment", params=params)
    assert res_archived.status_code == 200 and res_archived.content == res_bytes

    # Replacing resource source file changes file-check version and fails digest binding
    tampered_res = ('资源目录篡改合同内容！'.encode('utf-8'))[:len(res_bytes)].ljust(len(res_bytes), b'x')
    assert len(tampered_res) == len(res_bytes) and tampered_res != res_bytes
    tmp_res = res_path.with_suffix('.tmp')
    tmp_res.write_bytes(tampered_res)
    tmp_res.replace(res_path)
    res_after_replace = client.get('/api/attachments/file-check', params={**params, **res_src}).json()
    assert res_after_replace['version'] != res_proof_json['version']
    tampered_download = client.get('/api/attachments/content', params={**params, **res_src})
    assert tampered_download.status_code == 200
    assert md5(tampered_download.content).hexdigest() != res_proof_json['digest']

    # Removing resource source file after probing reports missing clearly
    res_path.unlink()
    assert client.get('/api/attachments/file-check', params={**params, **res_src}).json()['local'] is False
    assert client.get('/api/attachments/content', params={**params, **res_src}).status_code == 404
    assert client.post('/api/attachments/extract', params=params, json=res_src).status_code == 404

    # (b) File matched ONLY via file_id in conversation cache (no hardlink.db row, no resource/ file)
    fid_bytes = '按文件编号命中的附件正文。'.encode('utf-8')
    fid_anchor, fid_digest = insert_file_msg(202, 'file-id-only.txt', fid_bytes)
    fid_token = 'fixture_file_id_202.txt'
    fid_path = local.db / 'synthetic' / 'cache' / 'Message' / md5(PEER.encode()).hexdigest() / fid_token
    fid_path.parent.mkdir(parents=True, exist_ok=True)
    fid_path.write_bytes(fid_bytes)

    orig_append = chat_router._append_full_messages_from_rows
    def append_with_file_id(*args, **kwargs):
        merged = kwargs['merged'] if 'merged' in kwargs else args[0]
        start = len(merged)
        res = orig_append(*args, **kwargs)
        for item in merged[start:]:
            if item.get('id') == fid_anchor:
                item['fileFileId'] = fid_token
        return res

    monkeypatch.setattr(chat_router, '_append_full_messages_from_rows', append_with_file_id)

    fid_src = dict(username=PEER, anchor=fid_anchor)
    fid_proof = client.get('/api/attachments/file-check', params={**params, **fid_src})
    assert fid_proof.status_code == 200, fid_proof.text
    fid_proof_json = fid_proof.json()
    assert fid_proof_json['local'] is True
    assert fid_proof_json['digest'] == fid_digest
    assert fid_proof_json['size'] == len(fid_bytes)

    fid_local = client.post('/api/attachments/local-path', params=params, json=fid_src)
    assert fid_local.status_code == 200 and Path(fid_local.json()['localMediaPath']) == fid_path.resolve()

    fid_content = client.get('/api/attachments/content', params={**params, **fid_src})
    assert fid_content.status_code == 200 and fid_content.content == fid_bytes
    assert md5(fid_content.content).hexdigest() == fid_proof_json['digest']

    fid_extract = client.post('/api/attachments/extract', params=params, json=fid_src)
    assert fid_extract.status_code == 200, fid_extract.text
    assert fid_extract.json()['status'] == 'complete'
    assert '按文件编号命中的附件正文' in fid_extract.json()['text_excerpt']

    fid_check = client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder, source=fid_src, snapshot_generation=generation, action='check'))
    assert fid_check.status_code == 200 and fid_check.json()['state'] == 'located', fid_check.text
    fid_copy = client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder, source=fid_src, snapshot_generation=generation, action='copy'))
    assert fid_copy.status_code == 200 and fid_copy.json()['state'] == 'saved', fid_copy.text
    fid_archived = client.get(f"/api/library/items/{fid_copy.json()['item_id']}/attachment", params=params)
    assert fid_archived.status_code == 200 and fid_archived.content == fid_bytes

    # Replacing file_id source file changes version and breaks digest check
    tampered_fid = ('按文件编号篡改的附件内容！'.encode('utf-8'))[:len(fid_bytes)].ljust(len(fid_bytes), b'z')
    tmp_fid = fid_path.with_suffix('.tmp')
    tmp_fid.write_bytes(tampered_fid)
    tmp_fid.replace(fid_path)
    fid_after_replace = client.get('/api/attachments/file-check', params={**params, **fid_src}).json()
    assert fid_after_replace['version'] != fid_proof_json['version']
    assert md5(client.get('/api/attachments/content', params={**params, **fid_src}).content).hexdigest() != fid_proof_json['digest']

    # Deleting then restoring file_id source file must not hit stale cache
    fid_path.unlink()
    assert client.get('/api/attachments/file-check', params={**params, **fid_src}).json()['local'] is False
    assert client.get('/api/attachments/content', params={**params, **fid_src}).status_code == 404
    assert client.post('/api/attachments/extract', params=params, json=fid_src).status_code == 404
    # Archive into a fresh folder reports missing (not stale located)
    folder2 = client.post('/api/library/folders', params=params, json={'name': 'UnifiedFiles2'}).json()['id']
    assert client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder2, source=fid_src, snapshot_generation=generation, action='check')).json()['state'] == 'missing'
    fid_path.write_bytes(fid_bytes)
    assert client.get('/api/attachments/file-check', params={**params, **fid_src}).json()['local'] is True
    assert client.get('/api/attachments/content', params={**params, **fid_src}).content == fid_bytes

    # Direct resolve_attachment also works for fileFileId-only message without fileMd5
    resolved_only_fid = asyncio.run(attachment_service.resolve_attachment(
        None, A, PEER,
        {'renderType': 'file', 'fileMd5': '', 'fileFileId': fid_token, 'title': 'file-id-only.txt', 'createTime': EPOCH},
    ))
    assert resolved_only_fid['path'] == fid_path.resolve()

    # Imported snapshot with ONLY account_dir/resource (no wxid_dir) still resolves resource files,
    # and reports MediaSourceUnavailable when neither wxid_dir nor resource/ exists
    res_path.write_bytes(res_bytes)
    (local.db / '_source.json').write_text(json.dumps({'wxid_dir': str(local.db / 'nonexistent_wxid')}), encoding='utf-8')
    assert client.get('/api/attachments/file-check', params={**params, **res_src}).json()['local'] is True
    assert client.get('/api/attachments/content', params={**params, **res_src}).content == res_bytes
    assert client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder2, source=res_src, snapshot_generation=generation, action='copy')).json()['state'] == 'saved'
    import shutil
    shutil.rmtree(local.db / 'resource')
    unavail_content = client.get('/api/attachments/content', params={**params, **res_src})
    assert unavail_content.status_code == 404 and '来源目录' in unavail_content.json()['detail']
    unavail_archive = client.post('/api/library/attachment-archive', params=params, json=dict(
        folder_id=folder2, source=fid_src, snapshot_generation=generation, action='check'))
    assert unavail_archive.status_code == 200 and unavail_archive.json()['state'] == 'unavailable'

    # extract_document turns a post-resolve FileNotFoundError into HTTP 404
    with pytest.raises(HTTPException) as missing_exc:
        attachment_service.extract_document(
            service.get_ai_service(), A, PEER,
            {'renderType': 'file', 'id': res_anchor, 'createTime': EPOCH, 'fileMd5': res_digest},
            {'path': local.db / 'vanished.txt', 'data': None, 'name': 'vanished.txt'},
        )
    assert missing_exc.value.status_code == 404


def test_topic_matches_excludes_anti_revoke_and_keeps_missing_shard_errors(local):
    import os
    from tools.seed_ui_search import table
    from wechat_decrypt_tool.anti_revoke import get_anti_revoke_connection
    from wechat_decrypt_tool.chat_search_index import _build_worker

    client = local.client
    params = dict(account=A)
    keyword = '琥珀'

    # Insert 3 normal text messages matching keyword
    with closing(sqlite3.connect(local.db / 'message_0.db')) as db, db:
        for idx, local_id in enumerate((301, 302, 303), 1):
            db.execute(
                f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)',
                (local_id, 800000 + local_id, 1, EPOCH + 200 + idx, local_id, f'{keyword}方案第 {idx} 条正常记录'),
            )

    # Insert 1 confirmed revoked message in anti_revoke.db whose source_db is message_0 (NOT 'anti_revoke')
    with closing(get_anti_revoke_connection(local.db)) as rev_db, rev_db:
        rev_db.execute(
            """
            INSERT INTO revoked_messages (
                account, username, server_id, local_id, create_time,
                revoke_time, is_revoked, sort_seq, sender_username,
                is_sent, local_type, content, extra_json, source_db, source_table
            ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 0, 1, ?, '{}', ?, ?)
            """,
            (A, PEER, '800999', 501, EPOCH + 210, EPOCH + 211, 501, PEER,
             f'{keyword}已撤回的原始记录', 'message_0', table(PEER)),
        )

    _build_worker(local.db, rebuild=True)

    # Confirm the search index genuinely returns 3 normal + 1 anti_revoke hit with db='message_0'
    raw_search = client.get('/api/chat/search', params=dict(account=A, q=keyword, render_types='text')).json()
    assert raw_search['status'] == 'success'
    assert len(raw_search['hits']) == 4
    revoked_hits = [h for h in raw_search['hits'] if h.get('source') == 'anti_revoke']
    assert len(revoked_hits) == 1
    assert revoked_hits[0]['db'] == 'message_0'
    assert revoked_hits[0]['id'].startswith('anti_revoke:')

    folder = client.post('/api/library/folders', params=params, json={'name': 'AmberTopic'}).json()['id']
    url = f'/api/library/folders/{folder}'
    search_id = client.post('/api/library/searches', params=params, json=dict(
        name='Amber',
        criteria=dict(scope='global', username='', query=keyword, retrieval_mode='keyword', render_types='text'),
    )).json()['id']
    assert client.put(url + '/search', params=params, json=dict(search_id=search_id)).status_code == 200

    res = client.post(url + '/matches', params=params, json=dict(search_id=search_id))
    assert res.status_code == 200, res.text
    page = res.json()
    assert page['complete'] is True, page
    assert page['scanned'] == 3, page
    assert len(page['candidates']) == 3
    anchors = {row['source']['anchor'] for row in page['candidates']}
    assert anchors == {anchor(PEER, 301), anchor(PEER, 302), anchor(PEER, 303)}
    assert all(not a.startswith('anti_revoke:') for a in anchors)

    # Archiving one normal message keeps scanned=3 and complete=True with 2 remaining
    selected_sig = page['candidates'][0]['signature']
    after_save = client.post(url + '/matches', params=params, json=dict(
        search_id=search_id, token=page['token'], as_of=page['as_of'], selected=[selected_sig],
    ))
    assert after_save.status_code == 200, after_save.text
    assert after_save.json()['complete'] is True
    assert after_save.json()['scanned'] == 3
    assert len(after_save.json()['candidates']) == 2

    # Missing shard case 1: real message_1.db shard indexed then deleted -> HTTP 404 (not swallowed!)
    shard1 = local.db / 'message_1.db'
    with closing(sqlite3.connect(shard1)) as db1, db1:
        db1.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        db1.executemany('INSERT INTO Name2Id VALUES (?)', [(A,), (PEER,)])
        db1.execute(f'''CREATE TABLE {table(PEER)} (local_id INTEGER PRIMARY KEY, server_id INTEGER,
            local_type INTEGER, create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER,
            message_content TEXT, compress_content BLOB, packed_info_data BLOB)''')
        db1.execute(
            f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)',
            (401, 800401, 1, EPOCH + 220, 401, f'{keyword}位于分片一的消息'),
        )
    _build_worker(local.db, rebuild=True)
    shard1.unlink()
    missing_shard_resp = client.post(url + '/matches', params=params, json=dict(search_id=search_id))
    assert missing_shard_resp.status_code == 404, missing_shard_resp.text
    assert '数据库不存在' in missing_shard_resp.json()['detail']

    # Missing shard case 2: index row whose shard is missing AND has no payload_json fallback ->
    # search drops the unresolvable row so scanned > len(sources) -> complete=False!
    index_db = local.db / 'chat_search_index.db'
    index_stat = index_db.stat()
    with closing(sqlite3.connect(index_db)) as idx, idx:
        idx.execute("UPDATE message_fts SET payload_json='' WHERE db_stem='message_1'")
    os.utime(index_db, ns=(index_stat.st_atime_ns, index_stat.st_mtime_ns))
    incomplete_resp = client.post(url + '/matches', params=params, json=dict(search_id=search_id))
    assert incomplete_resp.status_code == 200, incomplete_resp.text
    incomplete_page = incomplete_resp.json()
    assert incomplete_page['complete'] is False, incomplete_page
    assert incomplete_page['scanned'] == 4, incomplete_page


def test_records_fts5_incremental_sync_and_corruption_detection(local):
    client = local.client
    params = dict(account=A)

    # Initial search builds FTS5 index for local_media_text & library_item.
    notes_res = local.query('notes', '松针')
    assert notes_res['query_mode'] == 'fts'
    assert len(notes_res['items']) == 1

    ocr_res = local.query('ocr', '松针')
    assert ocr_res['query_mode'] == 'fts'
    assert len(ocr_res['items']) == 1

    # Verify FTS5 virtual table and triggers exist in ai.sqlite3.
    with local.store.connection() as db:
        objects = {
            (r[0], r[1])
            for r in db.execute(
                "SELECT type, name FROM sqlite_master WHERE name LIKE 'records_fts%'"
            ).fetchall()
        }
        assert ('table', 'records_fts') in objects
        assert ('trigger', 'records_fts_ai') in objects
        assert ('trigger', 'records_fts_au') in objects
        assert ('trigger', 'records_fts_ad') in objects

    # Live create -> immediately searchable via FTS5.
    folder = client.post('/api/library/folders', params=params, json={'name': 'FTS测试'}).json()['id']
    created = client.post(
        '/api/library/items',
        params=params,
        json=dict(folder_id=folder, kind='message', title='星云记录', notes='初始备注', tags=['标签甲'],
                  source=dict(username=PEER, anchor=anchor(PEER, 102))),
    )
    assert created.status_code == 200, created.text
    item_id = created.json()['id']
    hit = local.query('notes', '星云记录')
    assert hit['query_mode'] == 'fts'
    assert [it['library_item_id'] for it in hit['items']] == [item_id]

    # Live update -> old term disappears, new term matches immediately.
    patched = client.patch(f'/api/library/items/{item_id}', params=params, json=dict(title='银河新标题'))
    assert patched.status_code == 200, patched.text
    assert local.query('notes', '星云记录')['items'] == []
    assert [it['library_item_id'] for it in local.query('notes', '银河新标题')['items']] == [item_id]

    # Live delete -> removed from FTS5 immediately.
    deleted = client.delete(f'/api/library/items/{item_id}', params=params)
    assert deleted.status_code == 200
    assert local.query('notes', '银河新标题')['items'] == []

    # Symbol-only term uses literal_scan cleanly without failing FTS5 syntax.
    symbol_res = local.query('notes', '👍')
    assert symbol_res['query_mode'] == 'literal_scan'

    # Corrupt library_item (valid JSON with missing required fields) is never hidden by FTS5.
    with local.store.connection() as db:
        db.execute(
            "INSERT INTO records VALUES ('library_item', 'bad-note', ?, ?, ?)",
            (A, json.dumps({'id': 'bad-note', 'account': A, 'folder_id': 'missing-folder'}), EPOCH),
        )
    corrupt_resp = client.get('/api/search', params=dict(account=A, q='松针', source='notes'))
    assert corrupt_resp.status_code == 500


def test_library_items_list_uses_folder_index_and_omits_full_content(local):
    client = local.client
    params = dict(account=A)
    folder_a = client.post('/api/library/folders', params=params, json={'name': '资料夹甲'}).json()['id']
    folder_b = client.post('/api/library/folders', params=params, json={'name': '资料夹乙'}).json()['id']

    long_content = '超长正文片段' * 100
    with local.store.connection() as db:
        from wechat_decrypt_tool.library_service import LibraryService
        for fid, idx in ((folder_a, 1), (folder_b, 2)):
            LibraryService.put(db, 'library_item', {
                'id': f'long-item-{idx}', 'account': A, 'folder_id': fid, 'kind': 'message',
                'title': f'条目{idx}', 'content': long_content, 'notes': '备注', 'tags': ['t'],
                'verified': False, 'source': {'username': PEER, 'anchor': anchor(PEER, 102),
                                              'text': '原消息', 'sender': PEER, 'create_time': EPOCH, 'render_type': 'text'},
                'report': None, 'created_at': float(EPOCH + idx), 'updated_at': float(EPOCH + idx),
            })

    listed = client.get('/api/library/items', params=dict(params, folder_id=folder_a))
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert [r['id'] for r in rows] == ['long-item-1']
    assert 'content' not in rows[0]
    assert rows[0]['content_omitted'] is True
    assert rows[0]['content_length'] == len(long_content)
    assert rows[0]['content_preview'] == long_content[:240]

    # Detail endpoint still returns full content verbatim.
    detail = client.get('/api/library/items/long-item-1', params=params)
    assert detail.status_code == 200, detail.text
    assert detail.json()['content'] == long_content

    # EXPLAIN QUERY PLAN verifies folder_id query hits the json_extract expression index.
    with local.store.connection() as db:
        plan_rows = db.execute(
            "EXPLAIN QUERY PLAN SELECT id, body FROM records "
            "WHERE kind='library_item' AND account=? AND json_extract(body, '$.folder_id')=? "
            "ORDER BY updated DESC",
            (A, folder_a),
        ).fetchall()
        plan_text = ' '.join(str(r[3]) for r in plan_rows)
        assert 'records_library_folder' in plan_text, plan_text


def test_review_messages_same_second_cross_shard_ordering(local):
    from datetime import datetime
    from tools.seed_ui_search import table
    from wechat_decrypt_tool.chat_search_index import _build_worker

    today_noon = int(datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
    # Same second & same sort_seq across two shards:
    # message_0 has incoming message with HIGHER local_id (999),
    # message_1 has outgoing self-reply with LOWER local_id (1).
    # Cross-shard key (create_time, sort_seq, db_stem, local_id, table_name) must rank message_1 newer.
    with closing(sqlite3.connect(local.db / 'message_0.db')) as db0, db0:
        db0.execute(f'DELETE FROM {table(PEER)}')
        db0.execute(
            f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)',
            (999, 900999, 1, today_noon, 50, '来信在旧分片'),
        )
    shard1 = local.db / 'message_1.db'
    with closing(sqlite3.connect(shard1)) as db1, db1:
        db1.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        db1.executemany('INSERT INTO Name2Id VALUES (?)', [(A,), (PEER,)])
        db1.execute(f'''CREATE TABLE {table(PEER)} (local_id INTEGER PRIMARY KEY, server_id INTEGER,
            local_type INTEGER, create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER,
            message_content TEXT, compress_content BLOB, packed_info_data BLOB)''')
        db1.execute(
            f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,1,1,?,NULL,NULL)',
            (1, 900001, 1, today_noon, 50, '本人同秒回复在新分片'),
        )
    _build_worker(local.db, rebuild=True)

    res = local.client.get('/api/chat/review', params=dict(account=A, view='direct', days=1))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body['status'] == 'success'
    assert all(item['username'] != PEER for item in body['items']), body

    # Flip direction: outgoing on message_0 (local_id=999), incoming on message_1 (local_id=1) -> must appear!
    with closing(sqlite3.connect(local.db / 'message_0.db')) as db0, db0:
        db0.execute(f'UPDATE {table(PEER)} SET is_sender=1, real_sender_id=1 WHERE local_id=999')
    with closing(sqlite3.connect(shard1)) as db1, db1:
        db1.execute(f'UPDATE {table(PEER)} SET is_sender=0, real_sender_id=2 WHERE local_id=1')
    _build_worker(local.db, rebuild=True)

    res2 = local.client.get('/api/chat/review', params=dict(account=A, view='direct', days=1))
    assert res2.status_code == 200, res2.text
    anchors = [item['anchor'] for item in res2.json()['items'] if item['username'] == PEER]
    assert anchors == [f'message_1:{table(PEER)}:1']


def test_attachment_coverage_cache_clears_on_app_lock_and_account_switch(local):
    from wechat_decrypt_tool import runtime_caches, unified_search

    runtime_caches.reset_active_account_tracking()
    unified_search.clear_unified_search_caches()
    assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) == 0

    # Populate _ATTACHMENT_COVERAGE_CACHE via OCR search.
    assert local.query('ocr', '松针')['status'] == 'ready'
    assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) >= 1

    # App lock clears the coverage cache via centralized runtime_caches hook.
    cleared = runtime_caches.clear_runtime_caches(reason='app_lock')
    assert 'unified_search.attachment_coverage' in cleared
    assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) == 0

    # Repopulate and verify account switch also clears the coverage cache.
    runtime_caches.notify_active_account(A)
    assert local.query('ocr', '松针')['status'] == 'ready'
    assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) >= 1
    assert runtime_caches.notify_active_account(B) is True
    assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) == 0
    runtime_caches.reset_active_account_tracking()


def test_optional_voice_source_search_resolves_exact_anchor_without_altering_defaults(local):
    from tools.seed_ui_search import table
    from wechat_decrypt_tool.chat_search_index import _build_worker
    from wechat_decrypt_tool.voice_transcription import VoiceTranscriptionService

    voice_sid = 9007199254749001
    with closing(sqlite3.connect(local.db / 'message_0.db')) as db, db:
        db.execute(
            f'INSERT INTO {table(PEER)} VALUES (?,?,?,?,?,0,2,?,NULL,NULL)',
            (180, voice_sid, 34, EPOCH + 50, 180, '<msg><voicemsg voicelength="7000" length="512" /></msg>'),
        )
    _build_worker(local.db, rebuild=True)

    cache_path = local.db / '_cache' / 'voice_transcripts.sqlite3'
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_path)) as cdb, cdb:
        VoiceTranscriptionService._ensure_cache_schema(cdb)
        cdb.execute(
            'INSERT INTO transcript VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (voice_sid, 'f' * 64, 'turbo', 'zh', '松针语音转写核心关键词', 'zh', 7.0, float(EPOCH + 60), 1),
        )

    # Default chat search still returns only the text message (voice transcript stays in source='voice')
    assert [row['id'] for row in local.query('chat', '松针')['items']] == [anchor(PEER, 102)]

    voice_res = local.query('voice', '松针语音转写')
    assert voice_res['status'] == 'ready'
    assert voice_res['coverage']['available'] == 1
    assert voice_res['coverage']['searched'] == 1
    assert len(voice_res['items']) == 1
    hit = voice_res['items'][0]
    assert hit['anchor'] == anchor(PEER, 180)
    assert hit['server_id'] == str(voice_sid)
    assert hit['matched_fields'] == ['voice_transcript']
    assert hit['transcript_source'] == 'local_asr'

    around = local.client.get(
        '/api/chat/messages/around',
        params=dict(account=A, username=PEER, anchor_id=hit['anchor'], before=0, after=0),
    ).json()
    assert around['messages'][around['anchorIndex']]['id'] == hit['anchor']
    assert around['messages'][around['anchorIndex']]['serverIdStr'] == str(voice_sid)


def test_unified_search_optional_biz_source_does_not_affect_default_chat(local):
    from tools.seed_ui_search import table

    # Account A initially has no biz_message*.db -> source='biz' is cleanly unavailable
    unavail = local.query('biz', '松针')
    assert unavail['status'] == 'unavailable' and unavail['items'] == []
    assert 'biz_message' in unavail['coverage']['message']

    # Seed biz_message_0.db under Account A with an official account article and a service notification card
    gh_article = 'gh_pine_magazine'
    gh_service = 'gh_pine_billing'
    with closing(sqlite3.connect(local.db / 'contact.db')) as contacts, contacts:
        contacts.execute('CREATE TABLE IF NOT EXISTS biz_info (username TEXT, type INTEGER)')
        contacts.executemany(
            "INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)",
            [(gh_article, '松针设计刊'), (gh_service, '松针账单服务')],
        )
        contacts.executemany('INSERT INTO biz_info VALUES (?,?)', [(gh_article, 0), (gh_service, 1)])

    with closing(sqlite3.connect(local.db / 'biz_message_0.db')) as biz_db, biz_db:
        biz_db.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        biz_db.executemany('INSERT INTO Name2Id VALUES (?)', [(gh_article,), (gh_service,)])
        for uname in (gh_article, gh_service):
            biz_db.execute(
                f'CREATE TABLE {table(uname)} (local_id INTEGER PRIMARY KEY, local_type INTEGER, '
                'create_time INTEGER, message_content TEXT)'
            )
        biz_db.execute(
            f'INSERT INTO {table(gh_article)} VALUES (?,?,?,?)',
            (
                11,
                49,
                EPOCH + 20,
                '<msg><appmsg><title>松针建筑特刊</title><des>专访松针工作室设计方法</des>'
                '<url>https://mp.weixin.qq.com/s/pine-special</url>'
                '<mmreader><category count="1"><item><title>松针建筑特刊</title>'
                '<url>https://mp.weixin.qq.com/s/pine-special</url>'
                '<summary>专访松针工作室设计方法</summary></item></category></mmreader></appmsg></msg>',
            ),
        )
        biz_db.execute(
            f'INSERT INTO {table(gh_service)} VALUES (?,?,?,?)',
            (
                12,
                49,
                EPOCH + 30,
                '<msg><appmsg><title>月度松针账单通知</title><des>本期服务费已出账</des>'
                '<url>https://service.example/pine-bill</url>'
                '<mmreader><template_header><title>月度松针账单通知</title><display_name>松针账单服务</display_name></template_header>'
                '<template_detail><line_content><lines>'
                '<line><key><word>金额</word></key><value><word>￥299.00</word></value></line>'
                '</lines></line_content></template_detail></mmreader></appmsg></msg>',
            ),
        )

    # source='biz' hits BOTH the official account article and the service notification across two biz accounts
    biz_res = local.query('biz', '松针')
    assert biz_res['status'] == 'ready'
    assert biz_res['snapshotGeneration'] == 'legacy'
    assert [(item['username'], item['item_kind'], item['local_id']) for item in biz_res['items']] == [
        (gh_service, 'service_card', 12),
        (gh_article, 'article', 11),
    ]
    assert biz_res['items'][0]['url'] == 'https://service.example/pine-bill'
    assert biz_res['items'][1]['url'] == 'https://mp.weixin.qq.com/s/pine-special'

    # Default chat search remains strictly unchanged (excludes official/biz accounts)
    chat_res = local.query('chat', '松针')
    assert [item['id'] for item in chat_res['items']] == [anchor(PEER, 102)]
    assert not local.query('chat', '松针建筑特刊')['items']

    # Notes-only account reports unavailable for biz while still searching notes
    assert local.query('biz', '松针', account=NOTES)['status'] == 'unavailable'
    assert local.query('notes', '松针', account=NOTES)['items'][0]['id'] == 'note-' + NOTES
