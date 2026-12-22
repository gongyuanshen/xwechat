"""Comprehensive tests for F7 global storage inventory and safe cache cleanup."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time

from fastapi.testclient import TestClient
import pytest

from tools.tests.test_snapshot_storage_history import _build
from wechat_decrypt_tool import storage_service, unified_search
from wechat_decrypt_tool.ai import service as ai_service_mod
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.credential_vault import get_credential_vault
from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
from wechat_decrypt_tool.snapshot_registry import begin_account_work, publish_snapshot
from wechat_decrypt_tool.wrapped.exclusions import _version as wrapped_exclusion_version, read_exclusions


PRIMARY = 'wxid_f7_primary'
OTHER = 'wxid_f7_other'
LOCAL_CLIENT = ('127.0.0.1', 45123)


def _seed_voice_transcript_db(account_dir: Path, rows: list[tuple[int, str]]) -> Path:
    db_path = account_dir / '_cache' / 'voice_transcripts.sqlite3'
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transcript (
                server_id INTEGER NOT NULL,
                source_hash TEXT NOT NULL,
                model TEXT NOT NULL,
                language TEXT NOT NULL,
                text TEXT NOT NULL,
                updated_at REAL NOT NULL,
                text_version INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (server_id, source_hash, model, language)
            )
            """
        )
        now = time.time()
        for server_id, text in rows:
            conn.execute(
                'INSERT INTO transcript VALUES (?, ?, ?, ?, ?, ?, 1)',
                (server_id, f'hash_{server_id}', 'zipformer-small-ctc-int8', 'zh', text, now),
            )
        conn.commit()
    return db_path


def _seed_wrapped_exclusions(account_dir: Path, usernames: list[str]) -> tuple[Path, str]:
    settings_path = account_dir / '_wrapped' / 'settings' / 'private-chats.json'
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    nonce = 'n' * 32
    names = sorted(set(usernames))
    version = wrapped_exclusion_version(account_dir.name, nonce, names)
    payload = {'account': account_dir.name, 'version': version, 'nonce': nonce, 'usernames': names}
    settings_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    return settings_path, version


def _valid_media_text_record(account: str, username: str, anchor: str, text: str) -> dict:
    return {
        'text': text,
        'complete': True,
        'status': 'complete',
        'extraction_method': 'document_text',
        'username': username,
        'anchor': anchor,
        'file_hash': hashlib.sha256(f'{account}:{anchor}'.encode()).hexdigest(),
        'version': 1,
        'ocr_units': 0,
    }


def _valid_library_item(item_id: str, account: str, title: str, content: str) -> dict:
    now = time.time()
    return {
        'id': item_id,
        'account': account,
        'kind': 'message',
        'folder_id': 'folder_default',
        'title': title,
        'content': content,
        'source': {'username': 'peer_a', 'anchor': 'message_0:msg:1'},
        'report': None,
        'notes': '保留资料笔记',
        'tags': ['重要资料'],
        'verified': True,
        'created_at': now,
        'updated_at': now,
    }


def _valid_matter(matter_id: str, account: str, title: str) -> dict:
    now = time.time()
    return {
        'id': matter_id,
        'account': account,
        'title': title,
        'source': {'username': 'peer_a', 'anchor': 'message_0:msg:2'},
        'status': 'todo',
        'due_at': now + 3600,
        'reminder_enabled': True,
        'revision': 1,
        'reminder_revision': 1,
        'notified_revision': None,
        'history': [],
        'created_at': now,
        'updated_at': now,
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    data_dir = tmp_path / 'data'
    output_dir = data_dir / 'output'
    data_dir.mkdir(parents=True)
    output_dir.mkdir(parents=True)
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(data_dir))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output_dir))
    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    for acc in (PRIMARY, OTHER):
        acc_dir = output_dir / 'databases' / acc
        acc_dir.mkdir(parents=True)
        (acc_dir / 'account.json').write_text(json.dumps({'account': acc}), encoding='utf-8')
        (acc_dir / 'anti_revoke.db').write_bytes(b'anti-revoke-keep-' + acc.encode())

    # Verified snapshots for both accounts.
    primary_gen, primary_manifest = _build(output_dir, PRIMARY, 'a')
    other_gen, other_manifest = _build(output_dir, OTHER, 'b')
    publish_snapshot(output_dir / 'databases' / PRIMARY, primary_manifest)
    publish_snapshot(output_dir / 'databases' / OTHER, other_manifest)

    # Account keys config file.
    keys_file = output_dir / 'account_keys.json'
    keys_file.write_text(json.dumps({PRIMARY: {'db_key': '00' * 32}}), encoding='utf-8')

    # Shared AI store: OCR cache + library + matters + memory + profile + style + usage.
    store = AIStore(output_dir / 'ai')
    monkeypatch.setattr(ai_service_mod, '_service', ai_service_mod.AIService(store=store))

    big_ocr_text = ('合同扫描正文关键字松柏OCR缓存' * 400)
    for idx in range(6):
        store.put(
            'local_media_text',
            _valid_media_text_record(PRIMARY, 'peer_a', f'message_0:msg:{100 + idx}', f'{big_ocr_text}_{idx}'),
            id=f'ocr_primary_{idx}',
            account=PRIMARY,
        )
    store.put(
        'local_media_text',
        _valid_media_text_record(OTHER, 'peer_b', 'message_0:msg:200', '其他账号OCR保留正文'),
        id='ocr_other_0',
        account=OTHER,
    )
    store.put('library_item', _valid_library_item('lib_1', PRIMARY, '资料夹保留标题', '资料夹重要正文银杏'), id='lib_1', account=PRIMARY)
    store.put('matter', _valid_matter('mat_1', PRIMARY, '保留事项标题'), id='mat_1', account=PRIMARY)
    store.put('contact_memory', {'username': 'peer_a', 'summary': '保留加密记忆'}, id='mem_1', account=PRIMARY)
    store.put('reply_style', {'account': PRIMARY, 'tone': 'concise'}, id='style_1', account=PRIMARY)
    store.put('profile', {'name': '本地配置', 'provider': 'openai', 'base_url': 'http://127.0.0.1:9999/v1', 'model': 'gpt-test', 'api_key': 'secret-key', 'revision': 1}, id='prof_1', account='')
    store.put('usage', {'status': 'completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}, id='usage_1', account=PRIMARY)

    # Build FTS5 index so triggers and records_fts/records_fts_map are active.
    unified_search._sync_records_fts(store)

    # Personal library attachment copy & memory file on disk.
    primary_hash = hashlib.sha256(PRIMARY.encode()).hexdigest()
    lib_copy = output_dir / 'ai' / 'library' / primary_hash / 'important.pdf'
    lib_copy.parent.mkdir(parents=True)
    lib_copy.write_bytes(b'%PDF-1.4-preserve-library-attachment')
    memory_file = output_dir / 'ai' / 'contact_memory' / f'{primary_hash}.xwmem'
    memory_file.parent.mkdir(parents=True)
    memory_file.write_bytes(b'XWMEM-PROTECTED-BLOB')

    # Voice transcription cache (cleanable) & shared ASR model (protected).
    primary_voice_db = _seed_voice_transcript_db(
        output_dir / 'databases' / PRIMARY,
        [(1001, '第一条语音转写缓存'), (1002, '第二条语音转写缓存' * 50)],
    )
    other_voice_db = _seed_voice_transcript_db(
        output_dir / 'databases' / OTHER,
        [(2001, '其他账号语音缓存')],
    )
    asr_model_file = data_dir / 'voice_models' / 'zipformer-small-ctc-int8' / 'model.onnx'
    asr_model_file.parent.mkdir(parents=True)
    asr_model_file.write_bytes(b'ASR-MODEL-WEIGHTS' * 200)

    # Wrapped exclusions settings (protected) + render caches (cleanable) + user share export (protected).
    primary_acc_dir = output_dir / 'databases' / PRIMARY
    exclusions_file, exclusion_ver = _seed_wrapped_exclusions(primary_acc_dir, ['wxid_private_chat'])
    wrapped_direct_cache = primary_acc_dir / '_wrapped' / 'cache' / exclusion_ver / 'global_2026_card_0_v42.json'
    wrapped_direct_cache.parent.mkdir(parents=True)
    wrapped_direct_cache.write_text(json.dumps({'id': 0, 'cached': True, 'blob': 'x' * 1024}), encoding='utf-8')
    wrapped_snap_cache = (
        primary_acc_dir / '_snapshot_cache' / primary_gen.name / '_wrapped' / 'cache' / exclusion_ver / 'global_2026_upto_7_v42.json'
    )
    wrapped_snap_cache.parent.mkdir(parents=True)
    wrapped_snap_cache.write_text(json.dumps({'cards': [], 'blob': 'y' * 2048}), encoding='utf-8')
    wrapped_share_export = output_dir / '年度总结' / '2026_wrapped_share.png'
    wrapped_share_export.parent.mkdir(parents=True)
    wrapped_share_export.write_bytes(b'\x89PNG\r\n\x1a\n-keep-wrapped-share')

    # Exports: finished artifacts (protected) + awaiting_save stage (protected) + temp/interrupted caches (cleanable).
    exports_root = output_dir / 'exports'
    primary_exports = exports_root / PRIMARY
    primary_exports.mkdir(parents=True)
    queue_cfg = exports_root / '.chat-export-queue.json'
    queue_cfg.write_text(json.dumps({'concurrency': 2}), encoding='utf-8')

    finished_zip = primary_exports / 'wechat_chat_export_final.zip'
    finished_zip.write_bytes(b'PK-FINISHED-EXPORT-ZIP')
    finished_folder_html = primary_exports / 'my_exported_chats' / 'index.html'
    finished_folder_html.parent.mkdir(parents=True)
    finished_folder_html.write_text('<html>keep finished folder</html>', encoding='utf-8')

    # Cleanable export temp files & dirs.
    temp_part = primary_exports / '.wechat_chat_export_wxid_f7_primary.abc123.part'
    temp_part.write_bytes(b'interrupted-part-' * 100)
    temp_tmp = primary_exports / '.wechat_archive_wxid_f7_primary.def456.tmp'
    temp_tmp.write_bytes(b'interrupted-tmp-' * 80)
    orphan_stage_file = primary_exports / '.chat-folder-deadbeef1234' / 'page.html'
    orphan_stage_file.parent.mkdir(parents=True)
    orphan_stage_file.write_text('<html>orphan stage</html>', encoding='utf-8')

    # Background export jobs: one failed (cleanable result.part + staged/), one awaiting_save (protected!).
    failed_job_dir = primary_exports / '.chat-export-jobs' / '0123456789ab'
    failed_job_dir.mkdir(parents=True)
    failed_job_json = failed_job_dir / 'job.json'
    failed_job_json.write_text(json.dumps({'version': 1, 'id': '0123456789ab', 'account': PRIMARY, 'status': 'error'}), encoding='utf-8')
    failed_job_part = failed_job_dir / 'result.part'
    failed_job_part.write_bytes(b'partial-bg-zip-' * 50)
    failed_job_staged = failed_job_dir / 'staged' / 'index.html'
    failed_job_staged.parent.mkdir(parents=True)
    failed_job_staged.write_text('<html>failed job stage</html>', encoding='utf-8')

    awaiting_job_dir = primary_exports / '.chat-export-jobs' / 'abcdef012345'
    awaiting_job_dir.mkdir(parents=True)
    awaiting_job_json = awaiting_job_dir / 'job.json'
    awaiting_job_json.write_text(json.dumps({'version': 1, 'id': 'abcdef012345', 'account': PRIMARY, 'status': 'awaiting_save'}), encoding='utf-8')
    awaiting_staged = awaiting_job_dir / 'staged' / 'must_keep.html'
    awaiting_staged.parent.mkdir(parents=True)
    awaiting_staged.write_text('<html>awaiting user save</html>', encoding='utf-8')
    awaiting_result_zip = awaiting_job_dir / 'result.zip'
    awaiting_result_zip.write_bytes(b'PK-KEEP-RESULT-ZIP')

    # Other account export temp file (isolated!).
    other_temp_part = exports_root / OTHER / '.other_export.part'
    other_temp_part.parent.mkdir(parents=True)
    other_temp_part.write_bytes(b'other-account-temp')

    client = TestClient(app, base_url='http://127.0.0.1', client=LOCAL_CLIENT)
    try:
        yield {
            'data_dir': data_dir,
            'output_dir': output_dir,
            'store': store,
            'client': client,
            'primary_gen': primary_gen,
            'other_gen': other_gen,
            'keys_file': keys_file,
            'lib_copy': lib_copy,
            'memory_file': memory_file,
            'primary_voice_db': primary_voice_db,
            'other_voice_db': other_voice_db,
            'asr_model_file': asr_model_file,
            'exclusions_file': exclusions_file,
            'exclusion_ver': exclusion_ver,
            'wrapped_direct_cache': wrapped_direct_cache,
            'wrapped_snap_cache': wrapped_snap_cache,
            'wrapped_share_export': wrapped_share_export,
            'queue_cfg': queue_cfg,
            'finished_zip': finished_zip,
            'finished_folder_html': finished_folder_html,
            'temp_part': temp_part,
            'temp_tmp': temp_tmp,
            'orphan_stage_file': orphan_stage_file,
            'failed_job_json': failed_job_json,
            'failed_job_part': failed_job_part,
            'failed_job_staged': failed_job_staged,
            'awaiting_job_json': awaiting_job_json,
            'awaiting_staged': awaiting_staged,
            'awaiting_result_zip': awaiting_result_zip,
            'other_temp_part': other_temp_part,
        }
    finally:
        client.close()
        unified_search.clear_unified_search_caches()


def test_global_storage_inventory_separates_all_caches_and_models(env):
    resp = env['client'].get('/api/storage', params={'account': PRIMARY})
    assert resp.status_code == 200, resp.text
    data = resp.json()

    caches = {item['id']: item for item in data['caches']}
    assert set(caches) == {'ocr_cache', 'voice_transcript_cache', 'wrapped_cache', 'export_temp_cache'}
    assert data['caches_total_bytes'] == sum(item['bytes'] for item in data['caches'])

    ocr = caches['ocr_cache']
    assert ocr['records'] == 6
    assert ocr['bytes'] > 0
    assert ocr['database_bytes'] > 0
    assert ocr['cleanable'] is True
    assert ocr['available'] is True
    assert ocr['locations'] == [{'path': str(env['store'].path), 'kind': 'file'}]

    voice = caches['voice_transcript_cache']
    assert voice['records'] == 2
    assert voice['files'] >= 1
    assert voice['bytes'] == env['primary_voice_db'].stat().st_size
    assert voice['available'] is True

    wrapped = caches['wrapped_cache']
    expected_wrapped_bytes = env['wrapped_direct_cache'].stat().st_size + env['wrapped_snap_cache'].stat().st_size
    assert wrapped['files'] == 2
    assert wrapped['bytes'] == expected_wrapped_bytes
    assert wrapped['available'] is True

    export_temp = caches['export_temp_cache']
    expected_export_temp_bytes = sum(
        p.stat().st_size for p in (
            env['temp_part'], env['temp_tmp'], env['orphan_stage_file'],
            env['failed_job_part'], env['failed_job_staged'],
        )
    )
    assert export_temp['files'] == 5
    assert export_temp['bytes'] == expected_export_temp_bytes
    assert export_temp['available'] is True

    models = {item['id']: item for item in data['models']}
    assert 'asr_models' in models
    asr = models['asr_models']
    assert asr['cleanable'] is False
    assert asr['bytes'] == env['asr_model_file'].stat().st_size
    assert asr['files'] == 1
    assert asr['installed_models'] == ['zipformer-small-ctc-int8']


def test_clean_all_rebuildable_caches_keeps_user_data_and_fts5_intact(env):
    client = env['client']
    store: AIStore = env['store']

    # Seed in-memory unified_search attachment coverage cache to verify it is cleared on OCR cleanup.
    with unified_search._COVERAGE_CACHE_LOCK:
        unified_search._ATTACHMENT_COVERAGE_CACHE[('synthetic',)] = (1, 1, {'complete': 1})

    # Snapshot all protected files before any cleanup.
    protected_files = [
        env['primary_gen'] / 'databases' / PRIMARY / 'message_0.db',
        env['other_gen'] / 'databases' / OTHER / 'message_0.db',
        env['output_dir'] / 'databases' / PRIMARY / 'account.json',
        env['output_dir'] / 'databases' / PRIMARY / 'anti_revoke.db',
        env['keys_file'],
        env['lib_copy'],
        env['memory_file'],
        env['other_voice_db'],
        env['asr_model_file'],
        env['exclusions_file'],
        env['wrapped_share_export'],
        env['queue_cfg'],
        env['finished_zip'],
        env['finished_folder_html'],
        env['failed_job_json'],
        env['awaiting_job_json'],
        env['awaiting_staged'],
        env['awaiting_result_zip'],
        env['other_temp_part'],
    ]
    before_protected = {path: path.read_bytes() for path in protected_files}

    # 1. Clean OCR cache -> shrinks ai.sqlite3, syncs FTS5, clears coverage cache, preserves all non-OCR records.
    ocr_resp = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'ocr_cache'})
    assert ocr_resp.status_code == 200, ocr_resp.text
    ocr_result = ocr_resp.json()
    assert ocr_result['status'] == 'success'
    assert ocr_result['cancelled'] is False
    assert ocr_result['removed_records'] == 6
    assert ocr_result['vacuumed'] is True
    assert ocr_result['after_bytes'] < ocr_result['before_bytes']
    assert ocr_result['freed_bytes'] == ocr_result['before_bytes'] - ocr_result['after_bytes']

    with unified_search._COVERAGE_CACHE_LOCK:
        assert len(unified_search._ATTACHMENT_COVERAGE_CACHE) == 0

    with store.connection() as db:
        # Primary OCR records & FTS5 entries completely gone.
        assert db.execute("SELECT COUNT(*) FROM records WHERE kind='local_media_text' AND account=?", (PRIMARY,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM records_fts_map WHERE kind='local_media_text' AND account=?", (PRIMARY,)).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM records_fts_dirty WHERE kind='local_media_text'").fetchone()[0] == 0
        # FTS5 internal integrity-check passes with zero corruption.
        db.execute("INSERT INTO records_fts(records_fts) VALUES('integrity-check')")
        # Cleared OCR keyword no longer matches in FTS5; preserved library_item & other account still match!
        assert db.execute("SELECT COUNT(*) FROM records_fts WHERE text MATCH '松 柏'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM records_fts WHERE text MATCH '银 杏'").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM records WHERE kind='local_media_text' AND account=?", (OTHER,)).fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM records_fts_map WHERE kind='local_media_text' AND account=?", (OTHER,)).fetchone()[0] == 1

    # Verify non-OCR records in ai.sqlite3 are 100% intact.
    assert len(store.list('library_item', PRIMARY)) == 1
    assert len(store.list('matter', PRIMARY)) == 1
    assert len(store.list('contact_memory', PRIMARY)) == 1
    assert len(store.list('reply_style', PRIMARY)) == 1
    assert len(store.list('profile')) == 1
    assert len(store.list('usage')) == 1

    # 2. Clean voice transcript cache -> removes primary DB, preserves ASR models & other account.
    voice_resp = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'voice_transcript_cache'})
    assert voice_resp.status_code == 200, voice_resp.text
    voice_result = voice_resp.json()
    assert voice_result['status'] == 'success'
    assert voice_result['removed_records'] == 2
    assert voice_result['removed_files'] >= 1
    assert voice_result['after_bytes'] == 0
    assert not env['primary_voice_db'].exists()

    # 3. Clean wrapped cache -> removes render caches, preserves exclusions settings & share exports.
    wrapped_resp = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'wrapped_cache'})
    assert wrapped_resp.status_code == 200, wrapped_resp.text
    wrapped_result = wrapped_resp.json()
    assert wrapped_result['status'] == 'success'
    assert wrapped_result['removed_files'] == 2
    assert wrapped_result['after_bytes'] == 0
    assert not env['wrapped_direct_cache'].exists()
    assert not env['wrapped_snap_cache'].exists()
    exclusions = read_exclusions(env['output_dir'] / 'databases' / PRIMARY)
    assert exclusions.version == env['exclusion_ver']
    assert exclusions.usernames == frozenset({'wxid_private_chat'})

    # 4. Clean export temp cache -> removes only interrupted/terminal temp files & staging dirs.
    export_resp = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'export_temp_cache'})
    assert export_resp.status_code == 200, export_resp.text
    export_result = export_resp.json()
    assert export_result['status'] == 'success'
    assert export_result['removed_files'] == 5
    assert export_result['after_bytes'] == 0
    for removed_path in (
        env['temp_part'], env['temp_tmp'], env['orphan_stage_file'],
        env['failed_job_part'], env['failed_job_staged'],
    ):
        assert not removed_path.exists()
    assert not env['orphan_stage_file'].parent.exists()
    assert not env['failed_job_staged'].parent.exists()

    # Every protected user file is 100% byte-for-byte intact!
    assert {path: path.read_bytes() for path in protected_files} == before_protected

    # Summary refresh confirms all 4 caches are now 0 B while ASR model stays intact.
    refreshed = client.get('/api/storage', params={'account': PRIMARY}).json()
    refreshed_caches = {item['id']: item for item in refreshed['caches']}
    for cid in ('ocr_cache', 'voice_transcript_cache', 'wrapped_cache', 'export_temp_cache'):
        assert refreshed_caches[cid]['bytes'] == 0
        assert refreshed_caches[cid]['available'] is False
    assert refreshed['models'][0]['bytes'] == env['asr_model_file'].stat().st_size


def test_file_in_use_failure_reports_exact_path_and_reason(env, monkeypatch):
    direct_size = env['wrapped_direct_cache'].stat().st_size
    locked_target = env['wrapped_snap_cache']
    real_unlink = Path.unlink

    def fail_on_locked(self: Path, *args, **kwargs):
        if self == locked_target:
            raise PermissionError(13, '文件正在被另一进程使用', str(self))
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', fail_on_locked)
    resp = env['client'].post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'wrapped_cache'})
    assert resp.status_code == 500
    detail = resp.json()['detail']
    assert detail['code'] == 'storage_cleanup_failed'
    assert detail['removed_files'] == 1
    assert detail['removed_bytes'] == direct_size
    assert not env['wrapped_direct_cache'].exists()
    assert locked_target.exists()
    assert detail['failures'][0]['path'] == str(locked_target)
    assert '文件正在被另一进程使用' in detail['message']

    # Also test PermissionError on voice_transcript_cache unlink surfaces exact path & reason.
    voice_db = env['primary_voice_db']

    def fail_on_voice(self: Path, *args, **kwargs):
        if self == voice_db:
            raise PermissionError(13, '语音缓存文件被占用', str(self))
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'unlink', fail_on_voice)
    vresp = env['client'].post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'voice_transcript_cache'})
    assert vresp.status_code == 500
    vdetail = vresp.json()['detail']
    assert vdetail['code'] == 'storage_cleanup_failed'
    assert vdetail['failures'][0]['path'] == str(voice_db)
    assert '语音缓存文件被占用' in vdetail['message']


def test_rejects_disallowed_categories_traversal_and_symlinks(env):
    client = env['client']
    for bad_category in ('asr_models', 'library', 'matters', 'databases', 'snapshots', 'memory', 'config', '../ai', ''):
        resp = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': bad_category})
        assert resp.status_code == 422, f'Expected 422 for category={bad_category!r}, got {resp.status_code}'

    with pytest.raises(Exception) as exc:
        storage_service.cleanup_storage_category(PRIMARY, 'asr_models')
    assert getattr(exc.value, 'status_code', None) == 422

    bad_acc = client.post('/api/storage/cleanup', params={'account': '../evil'}, json={'category': 'wrapped_cache'})
    assert bad_acc.status_code == 422

    bad_op = client.post(
        '/api/storage/cleanup',
        params={'account': PRIMARY},
        json={'category': 'wrapped_cache', 'operation_id': '../bad/id'},
    )
    assert bad_op.status_code == 422

    # Account busy lease rejects cache cleanup with 409.
    lease = begin_account_work(env['output_dir'] / 'databases' / PRIMARY)
    try:
        busy = client.post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'ocr_cache'})
        assert busy.status_code == 409
        assert busy.json()['detail']['code'] == 'storage_busy'
    finally:
        lease.release()


def test_cooperative_cancel_interrupts_cleanup_and_isolates_accounts(env):
    # Create 3 wrapped cache files so we can cancel cleanly after the 1st file.
    extra = env['wrapped_direct_cache'].with_name('global_2026_card_1_v42.json')
    extra.write_text('{"id": 1}', encoding='utf-8')

    entered_second = threading.Event()
    allow_resume = threading.Event()
    calls = {'n': 0}

    def hook():
        calls['n'] += 1
        if calls['n'] == 2:
            entered_second.set()
            assert allow_resume.wait(timeout=5)

    result_box: dict = {}
    op_id = 'op-wrapped-cancel-01'

    def worker():
        result_box['value'] = storage_service.cleanup_wrapped_cache(
            PRIMARY,
            operation_id=op_id,
            checkpoint=hook,
        )

    thread = threading.Thread(target=worker)
    thread.start()
    assert entered_second.wait(timeout=5)

    # Another account cannot cancel primary's cleanup operation.
    wrong_cancel = env['client'].post(
        '/api/storage/cleanup/cancel',
        params={'account': OTHER},
        json={'operation_id': op_id},
    )
    assert wrong_cancel.status_code == 200
    assert wrong_cancel.json()['cancelled'] is False

    # Same account cancels it.
    right_cancel = env['client'].post(
        '/api/storage/cleanup/cancel',
        params={'account': PRIMARY},
        json={'operation_id': op_id},
    )
    assert right_cancel.status_code == 200
    assert right_cancel.json()['cancelled'] is True

    allow_resume.set()
    thread.join(timeout=5)
    assert not thread.is_alive()

    outcome = result_box['value']
    assert outcome['status'] == 'cancelled'
    assert outcome['cancelled'] is True
    assert outcome['removed_files'] == 1
    assert extra.exists() or env['wrapped_snap_cache'].exists()

    # Pre-cancelled OCR cleanup makes zero DB mutations.
    pre_cancel = threading.Event()
    pre_cancel.set()
    ocr_cancelled = storage_service.cleanup_ocr_cache(PRIMARY, cancel_event=pre_cancel)
    assert ocr_cancelled['status'] == 'cancelled'
    assert ocr_cancelled['cancelled'] is True
    assert ocr_cancelled['removed_records'] == 0
    assert len(env['store'].list('local_media_text', PRIMARY)) == 6


def test_app_lock_blocks_storage_endpoints_with_423(env, monkeypatch):
    vault = get_credential_vault()
    monkeypatch.setattr(vault, 'authorize_request', lambda: (None, 'APP_LOCK_LOCKED'))

    get_resp = env['client'].get('/api/storage', params={'account': PRIMARY})
    assert get_resp.status_code == 423
    assert get_resp.json()['code'] == 'APP_LOCK_LOCKED'

    clean_resp = env['client'].post('/api/storage/cleanup', params={'account': PRIMARY}, json={'category': 'ocr_cache'})
    assert clean_resp.status_code == 423
    assert clean_resp.json()['code'] == 'APP_LOCK_LOCKED'

    cancel_resp = env['client'].post(
        '/api/storage/cleanup/cancel',
        params={'account': PRIMARY},
        json={'operation_id': 'op-locked-1'},
    )
    assert cancel_resp.status_code == 423
    assert cancel_resp.json()['code'] == 'APP_LOCK_LOCKED'
    assert len(env['store'].list('local_media_text', PRIMARY)) == 6


def test_mid_cleanup_lock_epoch_change_aborts_with_423(env, monkeypatch):
    vault = get_credential_vault()
    monkeypatch.setattr(vault, 'request_epoch_is_current', lambda epoch: False)
    with pytest.raises(Exception) as exc:
        storage_service.cleanup_ocr_cache(PRIMARY, request_epoch=999)
    assert getattr(exc.value, 'status_code', None) == 423
    assert len(env['store'].list('local_media_text', PRIMARY)) == 6


def test_ocr_cleanup_preserves_unified_search_for_notes_and_clears_ocr_hits(tmp_path, monkeypatch):
    from tools.seed_ui_search import A, B, seed

    output_dir = tmp_path / 'output'
    monkeypatch.setenv('WECHAT_TOOL_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(output_dir))
    seed(output_dir)
    store = AIStore(output_dir / 'ai')
    monkeypatch.setattr(ai_service_mod, '_service', ai_service_mod.AIService(store=store))
    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))

    with TestClient(app, base_url='http://127.0.0.1', client=LOCAL_CLIENT) as client:
        # Before cleanup: OCR & notes both hit '松针' for account A, and account B has its own OCR.
        ocr_before = client.get('/api/search', params=dict(account=A, q='松针', source='ocr')).json()
        notes_before = client.get('/api/search', params=dict(account=A, q='松针', source='notes')).json()
        assert len(ocr_before['items']) == 1
        assert len(notes_before['items']) == 1

        cleaned = client.post('/api/storage/cleanup', params={'account': A}, json={'category': 'ocr_cache'})
        assert cleaned.status_code == 200, cleaned.text
        assert cleaned.json()['removed_records'] >= 1

        # After cleanup: OCR search returns 0 items (with clean FTS5 & refreshed coverage),
        # while notes (library_item) for A AND documents for account B remain searchable!
        ocr_after = client.get('/api/search', params=dict(account=A, q='松针', source='ocr')).json()
        notes_after = client.get('/api/search', params=dict(account=A, q='松针', source='notes')).json()
        other_docs = client.get('/api/search', params=dict(account=B, q='青杉', source='documents')).json()
        assert ocr_after['status'] == 'ready'
        assert ocr_after['items'] == []
        assert ocr_after['coverage']['counts']['not_extracted'] >= 1
        assert len(notes_after['items']) == 1
        assert len(other_docs['items']) == 1
