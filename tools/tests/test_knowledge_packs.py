"""Synthetic Phase D4 development tests. No model or WeChat process."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
from io import BytesIO
import json
from threading import Lock
from types import SimpleNamespace
from urllib.parse import quote

from docx import Document
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from wechat_decrypt_tool import application_accounts, attachment_service, credential_vault, local_ocr
from wechat_decrypt_tool.ai import knowledge_packs as kp
from wechat_decrypt_tool.ai.agent_budget import size
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.library_service import LibraryService
from wechat_decrypt_tool.routers import ai_knowledge as routes


URL = '/api/ai/knowledge'
CARD = dict(title='按项目询价', triggers=['样机', 'ＳＫＵ'], claim='先核实客户需要哪种样机，不承诺折扣。',
            glossary='SKU：库存单位。', evidence='对方用途 → 样机类型 → 待核实的数量')
PRIVATE = 'DO_NOT_COPY_THE_WHOLE_DOCUMENT'


@pytest.fixture
def env(rig, tmp_path, monkeypatch):
    ai = SimpleNamespace(store=AIStore(tmp_path / 'ai'), deleted_accounts=set(), account_lifecycle_lock=Lock())
    monkeypatch.setattr(credential_vault, '_VAULT_RUNTIME', credential_vault.CredentialVaultRuntime())
    monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: ai)
    monkeypatch.setattr(routes, 'get_ai_service', lambda: ai)
    # Exercise an application-only account next to the synthetic chat account.
    LibraryService(ai, lambda account: account).create('library_folder', SECOND, {'name': '知识包测试'})
    yield TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8123)), ai


def _edit(client, revision, action, key, *, status=200, account=ACCOUNT):
    body = {'target': key} if action == 'rollback' else {'id': key}
    result = client.post(URL + '/change', json=dict(account=account, revision=revision, action=action, **body))
    assert result.status_code == status, result.text[:250]
    return result.json()


def _preview(client, payload=PRIVATE.encode(), name='样机 说明.txt', *, status=200, account=ACCOUNT):
    result = client.post(URL + '/preview', params={'account': account}, content=payload,
                         headers={'X-Document-Name': quote(name, safe=''), 'Content-Type': 'application/octet-stream'})
    assert result.status_code == status, result.text[:250]
    return result.json()


def _import(client, result, status=200, **changes):
    body = dict(account=ACCOUNT, revision=0, receipt=result['receipt'], source=result['source'], card=CARD, confirmed=True)
    response = client.post(URL + '/import', json=body | changes)
    assert response.status_code == status, response.text[:250]
    return response.json()


def test_catalog_is_structured_and_opt_in(env):
    client, ai = env
    loaded = client.get(URL, params=dict(account=ACCOUNT))
    assert loaded.status_code == 200, loaded.text[:250]
    data = loaded.json()
    assert data['revision'] == 0 and len(data['history']) == 1
    assert len(data['cards']) == 96 and len({c['title'] for c in data['cards']}) == 96
    assert len(data['packs']) == 9 and not any(p['enabled'] for p in data['packs'])
    for card in data['cards']:
        assert card['pack_id'] in kp.PACKS and card['source'] is None and not card['withdrawn']
        assert len(card['triggers']) >= 2 and '：' in card['glossary'] and '→' in card['evidence']
    with pytest.raises(ValueError, match='停用'):
        kp.match(ai.store, ACCOUNT, ['pricing'], '多少钱')
    assert not ai.store.list(kp.KIND)


def test_valid_looking_rewrite_does_not_reuse_existing_revision(env):
    client, ai = env
    _edit(client, 0, 'enable', 'pricing')
    with ai.store.connection() as db:
        db.execute("UPDATE records SET body=json_set(body,'$.events[0].id','payment') WHERE kind=?", (kp.KIND,))
    with pytest.raises(kp.InvalidRegistry):
        kp.revision(ai.store, ACCOUNT)
    assert client.get(URL + '/options', params={'account': ACCOUNT}).status_code == 500


def test_account_purge_removes_only_its_own_registry(env):
    client, ai = env
    _edit(client, 0, 'enable', 'pricing')
    _edit(client, 0, 'enable', 'payment', account=SECOND)
    ai.store.purge_account(ACCOUNT)
    assert not ai.store.list(kp.KIND, ACCOUNT)
    folder, = ai.store.list('library_folder', SECOND)
    ai.store.delete('library_folder', folder['id'])
    assert client.get(URL, params=dict(account=SECOND)).json()['revision'] == 1
    assert kp.match(ai.store, SECOND, ['payment'], '发票')['cards']


def test_scoped_selection_and_stable_ranking(env):
    client, ai = env
    _edit(client, 0, 'enable', 'pricing')
    _edit(client, 1, 'enable', 'payment')
    message = '多少钱？太贵了，能给点折扣或打包价？你说的开票是发票吗？'
    match = kp.match(ai.store, ACCOUNT, ['pricing', 'payment'], message)
    assert match['revision'] == 2 and len(match['cards']) == 3
    assert match['cards'][0]['pack_id'] == 'payment' and match['cards'][1]['id'] == 'pricing:1'
    assert all(set(c) == {'id', 'pack_id', 'title', 'claim', 'glossary', 'evidence'} for c in match['cards'])
    assert kp.match(ai.store, ACCOUNT, ['pricing'], '发票') == {'revision': 2, 'cards': []}
    assert kp.match(ai.store, SECOND, [], message) == {'revision': 0, 'cards': []}
    for selection in (['pricing', 'pricing'], ['missing'], ['payment', 'custom']):
        with pytest.raises(ValueError):
            kp.match(ai.store, ACCOUNT, selection, message)
    assert client.get(URL, params=dict(account=SECOND)).json()['revision'] == 0
    _edit(client, 0, 'enable', 'conflict', account=SECOND)
    assert kp.revision(ai.store, SECOND) == 1 and kp.revision(ai.store, ACCOUNT) == 2


def test_withdraw_restore_disable_rollback_are_new_revisions(env):
    client, ai = env
    _edit(client, 0, 'enable', 'pricing')
    revoked = _edit(client, 1, 'withdraw', 'pricing:1')
    assert [item['id'] for item in revoked['cards'] if item['withdrawn']] == ['pricing:1']
    assert not kp.match(ai.store, ACCOUNT, ['pricing'], '报价')['cards']
    assert kp.match(ai.store, ACCOUNT, ['pricing'], '太贵')['cards']
    _edit(client, 2, 'restore', 'pricing:1')
    assert kp.match(ai.store, ACCOUNT, ['pricing'], '报价')['cards']
    _edit(client, 3, 'disable', 'pricing')
    with pytest.raises(ValueError):
        kp.match(ai.store, ACCOUNT, ['pricing'], '报价')
    _edit(client, 4, 'rollback', 2)
    assert not kp.match(ai.store, ACCOUNT, ['pricing'], '报价')['cards']
    fresh = _edit(client, 5, 'rollback', 1)
    assert [h['revision'] for h in fresh['history']] == list(range(6, -1, -1))
    assert kp.match(AIStore(ai.store.root), ACCOUNT, ['pricing'], '报价')['revision'] == 6
    _edit(client, 1, 'withdraw', 'pricing:1', status=409)
    _edit(client, 6, 'enable', 'pricing', status=409)
    _edit(client, 6, 'restore', 'pricing:1', status=409)
    _edit(client, 6, 'rollback', 6, status=422)
    _edit(client, True, 'rollback', 0, status=422)
    _edit(client, 6, 'disable', 'alien', status=422)
    _edit(client, 6, 'withdraw', 'pricing:99', status=422)
    assert kp.revision(ai.store, ACCOUNT) == 6


def test_preview_stays_ephemeral_and_review_is_bound_to_account_document_and_unlock(env):
    client, ai = env
    preview = _preview(client)
    source = preview['source']
    assert source == dict(filename='样机 说明.txt', file_hash=sha256(PRIVATE.encode()).hexdigest())
    assert PRIVATE in preview['text'] and preview['account'] == ACCOUNT
    assert preview['skipped_images'] == 0 and len(preview['receipt']) == 64
    assert ai.store.list('local_media_text') == [] and ai.store.list(kp.KIND) == []
    _import(client, preview, 422, confirmed=False)
    _import(client, preview, 422, confirmed=1)
    _import(client, preview, 409, account=SECOND)
    _import(client, preview, 409, source=source | {'filename': 'other.txt'})
    _import(client, preview, 409, source=source | {'file_hash': '0' * 64})
    _import(client, preview, 422, card=CARD | {'triggers': ['sku', 'ＳＫＵ']})
    _import(client, preview, 422, card=CARD | {'triggers': ['a ']})
    _import(client, preview, 422, card=CARD | {'triggers': [' Ⅳ ']})
    _import(client, preview, 422, card=CARD | {'claim': ' '})
    _import(client, preview, 422, card=CARD | {'evidence': ''})
    _import(client, preview, 422, card=CARD | {'text': PRIVATE})
    credential_vault.get_credential_vault().lock_session()
    _import(client, preview, 409)
    assert ai.store.list(kp.KIND) == []
    preview = _preview(client)
    saved = _import(client, preview)
    key = saved['cards'][-1]['id']
    assert key.startswith('custom:') and source['file_hash'] not in key
    assert saved['revision'] == 1 and saved['cards'][-1] == CARD | {
        'pack_id': 'custom', 'id': key, 'source': source, 'withdrawn': False}
    assert not any(p['enabled'] for p in saved['packs'])
    assert PRIVATE not in json.dumps(ai.store.list(kp.KIND), ensure_ascii=False)
    assert not ai.store.list('local_media_text')
    _import(client, preview, 409)
    _import(client, preview, 409, revision=1)
    _import(client, _preview(client, name='renamed.txt'), 409, revision=1)
    _edit(client, 1, 'enable', 'custom')
    options = client.get(URL + '/options', params={'account': ACCOUNT}).json()
    assert set(options) == {'account', 'packs', 'revision'} and options['revision'] == 2
    assert CARD['title'] not in str(options)
    match = kp.match(ai.store, ACCOUNT, ['custom'], '告诉我这个 s ku 怎么选')
    assert match['cards'][0]['claim'] == CARD['claim']
    assert all(secret not in str(match) for secret in (PRIVATE, source['filename'], source['file_hash'], ACCOUNT))
    assert CARD['title'] not in client.get(URL, params=dict(account=SECOND)).text
    _edit(client, 2, 'withdraw', key)
    assert not kp.match(ai.store, ACCOUNT, ['custom'], '样机')['cards']
    assert len(_edit(client, 3, 'rollback', 0)['cards']) == 96
    assert len(_edit(client, 4, 'rollback', 2)['cards']) == 97


def test_extract_docx_pdf_txt_without_publishing_a_chat_attachment(env):
    client, ai = env
    document = Document()
    document.add_paragraph('商品样机')
    document.add_table(1, 2).cell(0, 0).text = '库存单位'
    stream = BytesIO()
    document.save(stream)
    docx = _preview(client, stream.getvalue(), '校对.DOCX')
    assert '商品样机' in docx['text'] and '库存单位' in docx['text']

    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    content.set_data(b'BT /F1 12 Tf 20 100 Td (Unit price) Tj ET')
    page.replace_contents(content)
    writer.add_blank_page(width=200, height=200)
    stream = BytesIO()
    writer.write(stream)
    pdf = _preview(client, stream.getvalue(), 'terms.pdf')
    assert 'Unit price' in pdf['text'] and pdf['skipped_images'] == 1

    text = _preview(client, '库存单位'.encode('gb18030'))
    assert '库存单位' in text['text']
    assert not ai.store.list('local_media_text') and not ai.store.list(kp.KIND)


@pytest.mark.parametrize('filename,data,status', [
    ('../test.txt', b'test', 422), (r'C:\test.txt', b'test', 422), ('file.xlsx', b'test', 422),
    ('a' * 177 + '.txt', b'test', 422), ('file.txt', b'\x00a', 422), ('empty.txt', b' ', 422),
    ('bad.pdf', b'not PDF', 422), ('bad.docx', b'not DOCX', 422), ('empty.txt', b'', 422),
    ('large.txt', b'a' * 200_001, 413), ('huge.txt', b'a' * (routes.MAX_UPLOAD + 1), 413),
], ids=['traversal', 'absolute', 'format', 'too-long', 'binary', 'blank', 'bad-pdf', 'bad-docx', 'empty',
        'text-limit', 'byte-limit'])
def test_preview_rejects_paths_invalid_documents_and_oversize_without_partial_import(env, filename, data, status):
    client, ai = env
    _preview(client, data, filename, status=status)
    assert not ai.store.list(kp.KIND)


def test_only_local_clients_and_exact_account_names(env):
    client, ai = env
    assert client.get(URL, params=dict(account=ACCOUNT), headers={'Origin': 'https://example.org'}).status_code == 403
    assert client.get(URL, params=dict(account='../')).status_code == 422
    assert client.get(URL, params=dict(account='')).status_code == 422
    assert client.get(URL, params=dict(account='no-such-account')).status_code == 404
    assert not ai.store.list(kp.KIND)


def test_compare_and_swap_is_serialized_even_between_store_instances(env):
    _, ai = env
    def attempt(pack):
        store = AIStore(ai.store.root)
        try:
            with store.connection() as db:
                kp.snapshot(db, ACCOUNT, 0, kp.Toggle(action='enable', id=pack))
            return pack
        except kp.Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ('delivery', 'payment')))
    assert results.count(None) == 1
    with ai.store.connection() as db:
        data = kp.snapshot(db, ACCOUNT)
    assert data['revision'] == 1 and [p['id'] for p in data['packs'] if p['enabled']] == [r for r in results if r]


def test_competing_lock_discards_uncommitted_write(env, monkeypatch):
    client, ai = env
    original = kp.snapshot
    def lock_before_commit(*args, **kwargs):
        result = original(*args, **kwargs)
        credential_vault.get_credential_vault().lock_session()
        return result
    monkeypatch.setattr(kp, 'snapshot', lock_before_commit)
    _edit(client, 0, 'enable', 'support', status=423)
    assert not ai.store.list(kp.KIND)


@pytest.mark.parametrize('column,value', [('id', SECOND), ('account', SECOND), ('body', '{}'),
                                           ('body', '{"account":"secret","catalog":"bad","events":[]}')])
def test_corruption_or_owner_swap_cannot_be_interpreted_as_defaults(env, column, value):
    client, ai = env
    _edit(client, 0, 'enable', 'pricing')
    with ai.store.connection() as db:
        db.execute(f'UPDATE records SET {column}=? WHERE kind=?', (value, kp.KIND))
    with pytest.raises(kp.InvalidRegistry):
        kp.revision(ai.store, ACCOUNT)
    with pytest.raises(kp.InvalidRegistry):
        kp.match(ai.store, ACCOUNT, ['pricing'], '多少钱')
    bad = client.get(URL, params=dict(account=ACCOUNT))
    assert bad.status_code == 500 and 'secret' not in bad.text
    _edit(client, 0, 'enable', 'pricing', status=500)
    with ai.store.connection() as db:
        assert db.execute(f'SELECT {column} FROM records WHERE kind=?', (kp.KIND,)).fetchone()[0] == value


def test_custom_context_byte_limit_preserves_whole_rules(env):
    client, ai = env
    preview = _preview(client)
    cards = [CARD | dict(title=str(i) * 60, claim='价' * 240, glossary='价' * 120, evidence='价' * 160) for i in range(3)]
    for revision, card in enumerate(cards):
        _import(client, preview, revision=revision, card=card)
    _edit(client, 3, 'enable', 'custom')
    matched = kp.match(ai.store, ACCOUNT, ['custom'], '样机')['cards']
    assert 0 < len(matched) < 3 and size(matched) <= kp.CARD_BUDGET
    assert all(card['claim'] == '价' * 240 and card['evidence'] == '价' * 160 for card in matched)


def test_chat_attachment_extraction_still_publishes_source_checked_cache(env):
    _, ai = env
    message = dict(renderType='file', id='fixture', createTime=42, title='record.txt', type=49)
    resolved = dict(name=message['title'], path=None, data=b'approved chat file')
    extracted = attachment_service.extract_document(ai, ACCOUNT, PEER, message, resolved)
    assert extracted['status'] == 'complete'
    with ai.store.connection() as db:
        cached = attachment_service.read_extracted_text(db, ACCOUNT, PEER, message)
    assert 'approved chat file' in cached['text'] and cached['file_hash'] == sha256(resolved['data']).hexdigest()
    assert len(ai.store.list('local_media_text', ACCOUNT)) == 1
    assert not ai.store.list(kp.KIND)


def test_shared_parser_surfaces_ocr_failure_and_never_caches_partial_results(env, monkeypatch):
    _, ai = env
    def unavailable(_):
        raise local_ocr.OcrUnavailableError('offline OCR fixture')
    monkeypatch.setattr(local_ocr, 'ocr_job', nullcontext)
    monkeypatch.setattr(local_ocr, 'recognize_image', unavailable)
    with pytest.raises(HTTPException) as exc:
        attachment_service.extract_document(ai, ACCOUNT, PEER, dict(renderType='image', id='sample'),
                                            dict(name='fixture.png', path=None, data=b'fixture'), ocr=True)
    assert exc.value.status_code == 503 and 'offline OCR fixture' in exc.value.detail
    assert not ai.store.list('local_media_text')
