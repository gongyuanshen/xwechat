"""Manifest v2 application backup & restore tests covering Phase D local configs."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
from pathlib import Path
from threading import RLock
import time
from types import SimpleNamespace
import uuid
import zipfile

from fastapi.testclient import TestClient
import pytest

from test_chat_export_formats import ACCOUNT, PEER, SECOND, rig
from wechat_decrypt_tool import application_accounts, credential_vault
from wechat_decrypt_tool.ai import agent_studio, knowledge_packs as kp, referrals, reply_style
from wechat_decrypt_tool.ai.insight_live import digest
from wechat_decrypt_tool.ai.reply_context import ProfileRef
from wechat_decrypt_tool.ai.storage import AIStore
from wechat_decrypt_tool.api import app
from wechat_decrypt_tool.application_backup import (
    ApplicationBackupConflict,
    ApplicationBackupError,
    MANIFEST_VERSION,
    _capture,
    _encoded,
    _validate_manifest,
    apply_backup,
    export_backup,
    restore_backup,
)
from wechat_decrypt_tool.archive_checksums import write_zip_checksums
from wechat_decrypt_tool.library_service import LibraryService
from wechat_decrypt_tool.matter_service import MatterService
from wechat_decrypt_tool.routers import data_backup as backup_router


PEER_TWO = 'wxid_peer_two'
SECRET_API_KEY = 'sk-secret-api-key-never-export-998877'
SECRET_MCP_TOKEN = 'mcp-secret-token-never-export-665544'
SECRET_STYLE_NOTE = 'PRIVATE_STYLE_MARKER_NO_LEAK'


def _make_ai(root: Path):
    return SimpleNamespace(
        store=AIStore(root),
        account_lifecycle_lock=RLock(),
        deleted_accounts=set(),
    )


def _message_source(username=PEER, anchor='msg:1001', text='原始消息正文'):
    return {
        'username': username,
        'anchor': anchor,
        'text': text,
        'sender': username,
        'create_time': 1730000000,
        'render_type': 'text',
    }


def _favorite_source():
    return {
        'source_kind': 'favorite',
        'favorite_id': 'fav-42',
        'local_id': 42,
        'server_id': '900000000042',
        'username': PEER,
        'anchor': 'favorite:fav-42',
        'text': '收藏原文',
        'sender': PEER,
        'create_time': 1730000100,
        'render_type': 'text',
        'original_chat': {'username': PEER, 'anchor': 'msg:1001'},
    }


def _biz_source():
    return {
        'source_kind': 'biz',
        'username': 'gh_example_biz',
        'anchor': 'biz:gh_example_biz:7:0',
        'biz_name': '示例公众号',
        'local_id': 7,
        'article_index': 0,
        'text': '公众号文章摘要',
        'sender': 'gh_example_biz',
        'create_time': 1730000200,
        'render_type': 'article',
    }


def _populate_full_account(ai, account: str, *, include_sensitive: bool = False):
    library = LibraryService(ai, lambda owner: owner)
    matters = MatterService(ai, lambda owner: owner)
    now = int(time.time())

    # 1. Matters + pending reminder notification
    matter = matters.create(account, {
        'title': f'跟进交付-{account}',
        'due_at': now + 3600,
        'reminder_enabled': True,
        'source': _message_source(),
    })
    with ai.store.connection() as db:
        matter['notified_revision'] = 1
        MatterService.put(db, matter)
    ai.store.event(
        account,
        'notification',
        {'title': '事项提醒', 'body': matter['title'], 'target': {'account': account, 'matter_id': matter['id']}},
        unique_key=f"matter:{matter['id']}:1",
    )

    # 2. Library folder, items (message, report, attachment, favorite, biz), version, search
    folder = library.create('library_folder', account, {'name': f'项目资料-{account}'})
    msg_item = library.create('library_item', account, {
        'kind': 'message', 'folder_id': folder['id'], 'title': '需求确认', 'content': '原始需求文本',
        'source': _message_source(), 'report': None, 'notes': '已核实', 'tags': ['合同'], 'verified': True,
    })
    run_id = f'run-{account}'
    ai.store.put('agent_run', {'id': run_id, 'account': account, 'status': 'completed', 'answer': '总结正文'},
                 id=run_id, account=account)
    report_item = library.create('library_item', account, {
        'kind': 'report', 'folder_id': folder['id'], 'title': '阶段总结', 'content': '总结正文',
        'source': None,
        'report': {'id': run_id, 'answer': '总结正文', 'model_metadata': {'text': {'model': 'local-7b'}}},
        'notes': '', 'tags': [], 'verified': False,
    })
    payload_bytes = f'attachment-bytes-{account}'.encode('utf-8')
    attach_id = uuid.uuid4().hex
    attach_path = library.attachment_path(account, attach_id)
    attach_path.parent.mkdir(parents=True, exist_ok=True)
    attach_path.write_bytes(payload_bytes)
    attach_body = {
        'id': attach_id, 'account': account, 'kind': 'attachment', 'folder_id': folder['id'],
        'title': '报价单.pdf', 'content': '', 'source': _message_source(anchor='msg:1002'), 'report': None,
        'notes': '', 'tags': ['附件'], 'verified': True, 'created_at': float(now), 'updated_at': float(now),
        'attachment': {
            'name': '报价单.pdf', 'kind': 'file', 'media_type': 'application/pdf',
            'preservation_note': '已保存副本', 'size': len(payload_bytes),
            'sha256': hashlib.sha256(payload_bytes).hexdigest(),
        },
    }
    with ai.store.connection() as db:
        db.execute(
            "INSERT INTO records(kind,id,account,body,updated) VALUES('library_item',?,?,?,?)",
            (attach_id, account, json.dumps(attach_body, ensure_ascii=False), float(now)),
        )
    # Batch 7 structured library kinds: favorite & biz
    fav_id = uuid.uuid4().hex
    fav_body = {
        'id': fav_id, 'account': account, 'kind': 'favorite', 'folder_id': folder['id'],
        'title': '微信收藏条目', 'content': '收藏原文', 'source': _favorite_source(), 'report': None,
        'notes': '收藏笔记', 'tags': ['收藏'], 'verified': True, 'created_at': float(now), 'updated_at': float(now),
    }
    biz_id = uuid.uuid4().hex
    biz_body = {
        'id': biz_id, 'account': account, 'kind': 'biz', 'folder_id': folder['id'],
        'title': '公众号文章条目', 'content': '公众号文章摘要', 'source': _biz_source(), 'report': None,
        'notes': '', 'tags': ['公众号'], 'verified': True, 'created_at': float(now), 'updated_at': float(now),
    }
    with ai.store.connection() as db:
        for rec_id, body in ((fav_id, fav_body), (biz_id, biz_body)):
            db.execute(
                "INSERT INTO records(kind,id,account,body,updated) VALUES('library_item',?,?,?,?)",
                (rec_id, account, json.dumps(body, ensure_ascii=False), float(now)),
            )

    library.save_version(account, folder['id'], {
        'name': 'v1 基线', 'arrangements': '下周复核', 'conclusions': '达成一致',
        'expected_token': library.dossier(account, folder['id'])['token'],
    })
    library.create('library_search', account, {
        'name': '合同检索', 'criteria': {'scope': 'global', 'username': '', 'query': '合同', 'retrieval_mode': 'keyword'},
    })

    # 3. Phase D4: knowledge_registry (enable, withdraw, custom import, enable custom)
    custom_card = kp.Card(
        title='定制报价说明',
        triggers=['定制报价', '阶梯价'],
        claim='阶梯价需书面确认数量后再报。',
        glossary='MOQ：最小起订量。',
        evidence='数量需求 → 交期要求 → 书面确认单',
    )
    custom_source = kp.Source(filename='price-guide.txt', file_hash='1' * 64)
    for expected_rev, event in (
        (0, kp.Toggle(action='enable', id='pricing')),
        (1, kp.Toggle(action='withdraw', id='pricing:1')),
        (2, kp.Imported(action='import', card=custom_card, source=custom_source)),
        (3, kp.Toggle(action='enable', id='custom')),
    ):
        with ai.store.connection() as db:
            kp.snapshot(db, account, expected=expected_rev, event=event)

    # 4. Phase D5: agent_specialist (standard + imported with import_nonce)
    spec_primary = agent_studio.Specialist(
        title='客户交付专员',
        relationship='重要合作客户',
        goal='推进交付节点确认',
        boundaries='不承诺未核实的折扣或加急排期',
        approval='manual',
    )
    spec_imported_template = {
        'template_version': 1,
        'title': '客户交付专员',
        'relationship': '重要合作客户',
        'goal': '推进交付节点确认',
        'boundaries': '不承诺未核实的折扣或加急排期',
        'approval': 'manual',
    }
    with ai.store.connection() as db:
        saved_spec_1 = agent_studio.save(db, account, spec_primary)
        saved_spec_2 = agent_studio.import_specialist(db, account, spec_imported_template)

    # 5. Phase D1: reply_style (two private contacts)
    prefs_1 = reply_style.Preferences(
        relationship='同事', tone='简洁务实', phrasing='少用感叹号', address='小林', avoid='不要过度客套',
    )
    prefs_2 = reply_style.Preferences(
        relationship='客户', tone='礼貌克制', phrasing='先给结论再补充细节', address='王总', avoid='不承诺未确认价格',
    )
    reply_style.preferences(
        ai.store,
        reply_style.StyleEdit(
            account=account, owner=account, username=PEER, snapshotGeneration='g1',
            version=0, preferences=prefs_1,
        ),
        lambda: None,
    )
    reply_style.preferences(
        ai.store,
        reply_style.StyleEdit(
            account=account, owner=account, username=PEER_TWO, snapshotGeneration='g1',
            version=0, preferences=prefs_2,
        ),
        lambda: None,
    )

    # 6. Phase D6: referral_policy (saved policy, coordinator remains disarmed)
    referral_service = referrals.ReferralService(
        SimpleNamespace(store=ai.store, models=None), None, None, None, lambda *_: True,
    )
    policy = referrals.Policy(
        mode='agent',
        introducers=[PEER],
        profile=ProfileRef(id='judge-profile', revision=2, model_id='qwen2.5:7b'),
    )
    referral_service.save(account, 0, policy)

    # 7. Sensitive / excluded records & files that must NEVER enter the archive
    if include_sensitive:
        ai.store.put('profile', {
            'name': 'secret-provider', 'provider': 'openai', 'protocol': 'openai',
            'base_url': 'https://api.example.invalid/v1', 'model': 'gpt-4o',
            'api_key': SECRET_API_KEY, 'revision': 1, 'context_window': 128000,
        }, id='judge-profile')
        ai.store.put('model_consent', {
            'account': account, 'feature': 'auto_reply', 'recipient': 'https://api.example.invalid/v1',
            'stamp': 'consent-stamp', 'granted_at': float(now),
        }, id=digest([account, 'auto_reply', 'https://api.example.invalid/v1']), account=account)
        ai.store.put('auto_reply_config', {
            'account': account, 'enabled': True, 'auto_send': True, 'profile_id': 'judge-profile',
            'sessions': [{'session_id': PEER, 'enabled': True, 'assist': True}],
        }, id=account, account=account)
        ai.store.put('auto_reply_attempt', {
            'account': account, 'session_id': PEER, 'status': 'pending_approval', 'draft': '敏感草稿',
        }, id='attempt-1', account=account)
        ai.store.put('contact_memory', {
            'payload': {'v': 1, 'alg': 'AES-256-GCM', 'ciphertext': 'encrypted-memory-blob'},
        }, id=digest([account, PEER]), account=account)
        ai.store.put('contact_draft', {
            'payload': {'v': 1, 'alg': 'AES-256-GCM', 'ciphertext': 'encrypted-draft-blob'},
        }, id='draft-1', account=account)
        ai.store.put('friend_referral', {
            'id': digest([account, 'wxid_applicant']), 'account': account, 'owner': account,
            'username': 'wxid_applicant', 'nickname': '申请者', 'introducer': PEER,
            'request_id': 'req-1', 'fingerprint': 'a' * 64, 'proof': 'b' * 64,
            'revision': 1, 'state': 'manual', 'draft': '', 'detail': '',
        }, id=digest([account, 'wxid_applicant']), account=account)
        ai.store.put('reply_feedback', {
            'id': digest([account, account, PEER]), 'owner': account, 'username': PEER,
            'account': account, 'tags': ['太正式'], 'legacy_tags': [], 'updated_at': float(now),
        }, id=digest([account, account, PEER]), account=account)
        ai.store.put('mcp_client', {
            'account': account, 'client_id': 'claude', 'token': SECRET_MCP_TOKEN,
        }, id='mcp-claude', account=account)
        # Drop .xwmem & runtime_settings.json files next to AI store
        (ai.store.root / 'peer.xwmem').write_bytes(b'XWMEM_ENCRYPTED_PAYLOAD_DO_NOT_ARCHIVE')
        (ai.store.root.parent / 'runtime_settings.json').write_text(
            json.dumps({'mcp_token': SECRET_MCP_TOKEN}), encoding='utf-8',
        )

    return {
        'matter': matter,
        'folder': folder,
        'msg_item': msg_item,
        'report_item': report_item,
        'attach_id': attach_id,
        'attach_bytes': payload_bytes,
        'fav_id': fav_id,
        'biz_id': biz_id,
        'specs': (saved_spec_1, saved_spec_2),
        'prefs': (prefs_1, prefs_2),
        'policy': policy,
    }


def _pack_zip(manifest: dict, dest: Path, *, extra_files: dict[str, bytes] | None = None,
              include_extra_in_checksums: bool = True) -> Path:
    with zipfile.ZipFile(dest, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('manifest.json', _encoded(manifest))
        if extra_files and include_extra_in_checksums:
            for name, data in extra_files.items():
                archive.writestr(name, data)
        write_zip_checksums(archive, uuid.uuid4().hex)
        if extra_files and not include_extra_in_checksums:
            for name, data in extra_files.items():
                archive.writestr(name, data)
    return dest


def test_v2_export_and_isolated_restore_round_trips_phase_d_without_secrets(tmp_path):
    source_ai = _make_ai(tmp_path / 'source' / 'ai')
    seeded = _populate_full_account(source_ai, ACCOUNT, include_sensitive=True)
    # Seed a second account in the same store to verify strict account isolation.
    _populate_full_account(source_ai, SECOND, include_sensitive=True)

    archive_path = tmp_path / 'backup-v2.zip'
    source_lib = LibraryService(source_ai, lambda owner: owner)
    exported = export_backup(source_lib, ACCOUNT, archive_path)

    assert exported['status'] == 'verified'
    assert exported['manifest_version'] == MANIFEST_VERSION == 2
    assert exported['account'] == ACCOUNT
    assert exported['counts'] == {
        'matters': 1, 'folders': 1, 'items': 5, 'versions': 1, 'searches': 1,
        'knowledge_registries': 1, 'specialists': 2, 'reply_styles': 2, 'referral_policies': 1,
        'notes': 2, 'reports': 1, 'attachments': 1, 'pending_reminders': 1,
    }

    # Inspect the raw ZIP archive to prove zero sensitive records, secrets, or .xwmem files.
    with zipfile.ZipFile(archive_path) as zf:
        names = set(zf.namelist())
        assert names == {
            'manifest.json',
            f"attachments/{seeded['attach_id']}/content",
            '_integrity/checksums.json',
        }
        assert not any(name.lower().endswith('.xwmem') for name in names)
        raw_manifest = zf.read('manifest.json').decode('utf-8')
        assert SECRET_API_KEY not in raw_manifest
        assert SECRET_MCP_TOKEN not in raw_manifest
        assert 'XWMEM_ENCRYPTED_PAYLOAD' not in raw_manifest
        assert SECOND not in raw_manifest
        manifest = json.loads(raw_manifest)
        assert manifest['version'] == 2
        kinds = {row['kind'] for row in manifest['records']}
        assert kinds == {
            'matter', 'library_folder', 'library_item', 'library_version', 'library_search',
            'knowledge_registry', 'agent_specialist', 'reply_style', 'referral_policy',
        }
        for forbidden in (
            'profile', 'model_consent', 'auto_reply_config', 'auto_reply_attempt',
            'contact_memory', 'contact_draft', 'friend_referral', 'reply_feedback',
            'reply_style_rollback', 'reply_style_extract', 'mcp_client',
        ):
            assert forbidden not in kinds

    # Restore into a brand-new isolated staging directory and apply into a clean AIStore.
    isolated_dir = tmp_path / 'isolated-restore'
    verified = restore_backup(archive_path, isolated_dir)
    assert verified['manifest_version'] == 2
    assert verified['content_sha256'] == exported['content_sha256']
    assert verified['counts'] == exported['counts']

    clean_ai = _make_ai(tmp_path / 'clean-target' / 'ai')
    clean_lib = LibraryService(clean_ai, lambda owner: owner)
    applied = apply_backup(clean_lib, isolated_dir)

    assert applied['status'] == 'restored'
    assert applied['manifest_version'] == 2
    assert applied['added'] == {
        'matters': 1, 'folders': 1, 'items': 5, 'versions': 1, 'searches': 1,
        'knowledge_registries': 1, 'specialists': 2, 'reply_styles': 2, 'referral_policies': 1,
        'attachments': 1, 'pending_reminders': 1,
    }
    assert all(value == 0 for value in applied['kept'].values())
    assert applied['skipped'] == []

    # Verify Phase D4 knowledge_registry restored intact.
    with clean_ai.store.connection() as db:
        snap = kp.snapshot(db, ACCOUNT)
    assert snap['revision'] == 4
    enabled_packs = {pack['id'] for pack in snap['packs'] if pack['enabled']}
    assert enabled_packs == {'pricing', 'custom'}
    cards_by_id = {card['id']: card for card in snap['cards']}
    assert cards_by_id['pricing:1']['withdrawn'] is True
    custom_cards = [card for card in snap['cards'] if card['pack_id'] == 'custom']
    assert len(custom_cards) == 1 and custom_cards[0]['title'] == '定制报价说明'

    # Verify Phase D5 agent_specialist (including import_nonce copy) restored intact.
    restored_specs = agent_studio.specialists(clean_ai.store, ACCOUNT)
    assert {spec['id'] for spec in restored_specs} == {s['id'] for s in seeded['specs']}
    assert all(spec['title'] == '客户交付专员' and spec['approval'] == 'manual' for spec in restored_specs)

    # Verify Phase D1 reply_style restored intact for both contacts.
    for username, expected_prefs in ((PEER, seeded['prefs'][0]), (PEER_TWO, seeded['prefs'][1])):
        res = reply_style.preferences(
            clean_ai.store,
            reply_style.StyleScope(account=ACCOUNT, owner=ACCOUNT, username=username, snapshotGeneration='g1'),
            lambda: None,
        )
        assert res['version'] == 1
        assert res['preferences'] == expected_prefs.model_dump()

    # Verify Phase D6 referral_policy restored intact and coordinator remains disarmed/manual.
    clean_ref = referrals.ReferralService(
        SimpleNamespace(store=clean_ai.store, models=None), None, None, None, lambda *_: True,
    )
    saved_policy = clean_ref.saved(ACCOUNT)
    assert saved_policy is not None
    assert saved_policy.revision == 1
    assert saved_policy.policy == seeded['policy']
    status = clean_ref.status(ACCOUNT)
    assert status['running'] is False
    assert status['mode'] == 'off'

    # Verify Batch 7 favorite & biz library items and attachment bytes restored intact.
    restored_items = {item['id']: item for item in clean_lib.list('library_item', ACCOUNT)}
    assert restored_items[seeded['fav_id']]['kind'] == 'favorite'
    assert restored_items[seeded['fav_id']]['source']['favorite_id'] == 'fav-42'
    assert restored_items[seeded['biz_id']]['kind'] == 'biz'
    assert restored_items[seeded['biz_id']]['source']['biz_name'] == '示例公众号'
    assert clean_lib.attachment_path(ACCOUNT, seeded['attach_id']).read_bytes() == seeded['attach_bytes']

    # Verify clean target contains zero excluded sensitive records and zero records from SECOND.
    with clean_ai.store.connection() as db:
        all_rows = db.execute('SELECT kind, account FROM records').fetchall()
    assert all(row['account'] == ACCOUNT for row in all_rows)
    assert {row['kind'] for row in all_rows} <= {
        'matter', 'library_folder', 'library_item', 'library_version', 'library_search',
        'knowledge_registry', 'agent_specialist', 'reply_style', 'referral_policy',
    }


def test_v2_restore_preserves_local_conflicts_and_merges_missing_configs(tmp_path):
    # Source backup has knowledge_registry (pricing), 2 specialists, 2 reply_styles (PEER + PEER_TWO), referral_policy (PEER).
    source_ai = _make_ai(tmp_path / 'src' / 'ai')
    seeded = _populate_full_account(source_ai, ACCOUNT)
    archive = tmp_path / 'src.zip'
    export_backup(LibraryService(source_ai, lambda owner: owner), ACCOUNT, archive)

    # Target already has conflicting local knowledge_registry, reply_style for PEER, referral_policy, and one identical specialist.
    target_ai = _make_ai(tmp_path / 'dst' / 'ai')
    with target_ai.store.connection() as db:
        kp.snapshot(db, ACCOUNT, expected=0, event=kp.Toggle(action='enable', id='payment'))
        # Identical specialist (should be kept without a conflict skip entry)
        agent_studio.save(db, ACCOUNT, agent_studio.Specialist(
            title='客户交付专员', relationship='重要合作客户', goal='推进交付节点确认',
            boundaries='不承诺未核实的折扣或加急排期', approval='manual',
        ))
    local_prefs = reply_style.Preferences(
        relationship='本地关系', tone='本地语气保留', phrasing='本地口头禅', address='本地称呼', avoid='本地雷区',
    )
    reply_style.preferences(
        target_ai.store,
        reply_style.StyleEdit(
            account=ACCOUNT, owner=ACCOUNT, username=PEER, snapshotGeneration='g1',
            version=0, preferences=local_prefs,
        ),
        lambda: None,
    )
    target_ref = referrals.ReferralService(
        SimpleNamespace(store=target_ai.store, models=None), None, None, None, lambda *_: True,
    )
    local_policy = referrals.Policy(mode='always', introducers=[PEER_TWO], profile=None)
    target_ref.save(ACCOUNT, 0, local_policy)

    # Also seed SECOND account in target to guarantee account isolation.
    with target_ai.store.connection() as db:
        kp.snapshot(db, SECOND, expected=0, event=kp.Toggle(action='enable', id='conflict'))

    isolated = tmp_path / 'verified'
    restore_backup(archive, isolated)
    result = apply_backup(LibraryService(target_ai, lambda owner: owner), isolated)

    assert result['status'] == 'restored'
    assert result['kept']['knowledge_registries'] == 1
    assert result['added']['knowledge_registries'] == 0
    assert result['kept']['specialists'] == 1
    assert result['added']['specialists'] == 1
    assert result['kept']['reply_styles'] == 1
    assert result['added']['reply_styles'] == 1
    assert result['kept']['referral_policies'] == 1
    assert result['added']['referral_policies'] == 0

    skipped_map = {(entry['kind'], entry['id']): entry['reason'] for entry in result['skipped']}
    assert skipped_map[('knowledge_registry', ACCOUNT)] == 'local_record_kept'
    assert skipped_map[('reply_style', digest([ACCOUNT, PEER]))] == 'local_record_kept'
    assert skipped_map[('referral_policy', ACCOUNT)] == 'local_record_kept'
    # Identical specialist must not be reported as a conflict skip.
    assert ('agent_specialist', seeded['specs'][0]['id']) not in skipped_map

    # Confirm local conflicting values were NOT overwritten.
    with target_ai.store.connection() as db:
        snap = kp.snapshot(db, ACCOUNT)
        second_snap = kp.snapshot(db, SECOND)
    assert {p['id'] for p in snap['packs'] if p['enabled']} == {'payment'}
    assert {p['id'] for p in second_snap['packs'] if p['enabled']} == {'conflict'}

    peer_style = reply_style.preferences(
        target_ai.store,
        reply_style.StyleScope(account=ACCOUNT, owner=ACCOUNT, username=PEER, snapshotGeneration='g1'),
        lambda: None,
    )
    assert peer_style['preferences'] == local_prefs.model_dump()
    peer_two_style = reply_style.preferences(
        target_ai.store,
        reply_style.StyleScope(account=ACCOUNT, owner=ACCOUNT, username=PEER_TWO, snapshotGeneration='g1'),
        lambda: None,
    )
    assert peer_two_style['preferences'] == seeded['prefs'][1].model_dump()
    assert target_ref.saved(ACCOUNT).policy == local_policy
    assert len(agent_studio.specialists(target_ai.store, ACCOUNT)) == 2


def test_corrupt_local_phase_d_record_blocks_apply_with_conflict(tmp_path):
    source_ai = _make_ai(tmp_path / 'src' / 'ai')
    _populate_full_account(source_ai, ACCOUNT)
    archive = tmp_path / 'src.zip'
    export_backup(LibraryService(source_ai, lambda owner: owner), ACCOUNT, archive)

    target_ai = _make_ai(tmp_path / 'dst' / 'ai')
    with target_ai.store.connection() as db:
        db.execute(
            "INSERT INTO records(kind,id,account,body,updated) VALUES('referral_policy',?,?,?,?)",
            (ACCOUNT, ACCOUNT, '{"broken": true}', 1.0),
        )
    isolated = tmp_path / 'verified'
    restore_backup(archive, isolated)
    with pytest.raises(ApplicationBackupConflict, match='本机资料记录损坏'):
        apply_backup(LibraryService(target_ai, lambda owner: owner), isolated)
    with target_ai.store.connection() as db:
        assert db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 1


def test_v1_archive_backward_compatibility_and_strict_v1_kind_boundary(tmp_path):
    source_ai = _make_ai(tmp_path / 'v1-src' / 'ai')
    library = LibraryService(source_ai, lambda owner: owner)
    folder = library.create('library_folder', ACCOUNT, {'name': '历史 v1 资料夹'})
    library.create('library_item', ACCOUNT, {
        'kind': 'message', 'folder_id': folder['id'], 'title': '旧备份消息', 'content': '正文内容',
        'source': _message_source(), 'report': None, 'notes': '旧笔记', 'tags': [], 'verified': True,
    })
    with source_ai.store.connection() as db:
        v1_manifest = _capture(db, ACCOUNT, version=1)
    assert v1_manifest['version'] == 1
    v1_archive = _pack_zip(v1_manifest, tmp_path / 'backup-v1.zip')

    # Target already has a local Phase D specialist that must remain intact when restoring v1.
    target_ai = _make_ai(tmp_path / 'v1-dst' / 'ai')
    with target_ai.store.connection() as db:
        local_spec = agent_studio.save(db, ACCOUNT, agent_studio.Specialist(
            title='本机专员', relationship='同事', goal='对齐节奏', boundaries='不代发', approval='preview',
        ))

    isolated = tmp_path / 'v1-verified'
    verified = restore_backup(v1_archive, isolated)
    assert verified['manifest_version'] == 1
    assert verified['counts']['folders'] == 1
    assert verified['counts']['items'] == 1
    assert verified['counts']['specialists'] == 0
    assert verified['counts']['knowledge_registries'] == 0
    assert verified['counts']['reply_styles'] == 0
    assert verified['counts']['referral_policies'] == 0

    applied = apply_backup(LibraryService(target_ai, lambda owner: owner), isolated)
    assert applied['status'] == 'restored'
    assert applied['manifest_version'] == 1
    assert applied['added']['folders'] == 1
    assert applied['added']['items'] == 1
    assert applied['added']['specialists'] == 0
    assert applied['kept']['specialists'] == 0
    assert agent_studio.specialists(target_ai.store, ACCOUNT) == [local_spec]
    assert len(LibraryService(target_ai, lambda owner: owner).list('library_item', ACCOUNT)) == 1

    # A v1 manifest smuggling a Phase D record must be rejected wholesale.
    with target_ai.store.connection() as db:
        spec_row = dict(db.execute("SELECT kind,id,account,body,updated FROM records WHERE kind='agent_specialist'").fetchone())
    smuggled_v1 = {**v1_manifest, 'records': sorted([*v1_manifest['records'], spec_row], key=lambda r: (r['kind'], r['id']))}
    with pytest.raises(ApplicationBackupError, match='不支持的记录类型'):
        _validate_manifest(smuggled_v1)


@pytest.mark.parametrize('case', [
    'knowledge_bad_checksum',
    'knowledge_bad_catalog',
    'knowledge_empty_events',
    'knowledge_extra_api_key',
    'knowledge_bad_rollback',
    'specialist_tampered_goal',
    'specialist_invalid_approval',
    'specialist_extra_auto_send',
    'specialist_bad_nonce',
    'style_wrong_id',
    'style_chatroom_username',
    'style_self_username',
    'style_zero_version',
    'style_bool_version',
    'style_missing_tone_no_leak',
    'style_extra_api_key',
    'referral_always_with_profile',
    'referral_self_introducer',
    'referral_chatroom_introducer',
    'referral_wrong_id',
    'referral_extra_running_flag',
    'forbidden_profile_kind',
    'forbidden_auto_reply_kind',
    'forbidden_contact_memory_kind',
    'forbidden_model_consent_kind',
    'forbidden_mcp_client_kind',
    'unsupported_version_3',
    'bool_version',
    'bad_favorite_source',
    'bad_biz_source',
])
def test_corrupt_or_disallowed_manifest_rejected_wholesale(tmp_path, case):
    source_ai = _make_ai(tmp_path / 'valid' / 'ai')
    _populate_full_account(source_ai, ACCOUNT)
    with source_ai.store.connection() as db:
        base = _capture(db, ACCOUNT, version=2)
    # Remove attachment item so we can pack a standalone manifest without attachment blobs.
    records = [row for row in base['records'] if not (row['kind'] == 'library_item' and json.loads(row['body'])['kind'] == 'attachment')
               and row['kind'] != 'library_version']
    manifest = {**base, 'records': records}
    _validate_manifest(manifest)

    def replace_kind(kind: str, mutator):
        updated = []
        changed = False
        for row in manifest['records']:
            if row['kind'] == kind and not changed:
                updated.append(mutator(dict(row)))
                changed = True
            else:
                updated.append(row)
        assert changed
        manifest['records'] = updated

    if case == 'knowledge_bad_checksum':
        def mutate(row):
            body = json.loads(row['body'])
            body['checksum'] = '0' * 64
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('knowledge_registry', mutate)
    elif case == 'knowledge_bad_catalog':
        def mutate(row):
            body = json.loads(row['body'])
            body['catalog'] = 'f' * 64
            body['checksum'] = digest([body['account'], body['catalog'], body['events']])
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('knowledge_registry', mutate)
    elif case == 'knowledge_empty_events':
        def mutate(row):
            body = json.loads(row['body'])
            body['events'] = []
            body['checksum'] = digest([body['account'], body['catalog'], []])
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('knowledge_registry', mutate)
    elif case == 'knowledge_extra_api_key':
        def mutate(row):
            body = json.loads(row['body'])
            body['api_key'] = SECRET_API_KEY
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('knowledge_registry', mutate)
    elif case == 'knowledge_bad_rollback':
        def mutate(row):
            body = json.loads(row['body'])
            body['events'].append({'action': 'rollback', 'target': 99})
            body['checksum'] = digest([body['account'], body['catalog'], body['events']])
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('knowledge_registry', mutate)
    elif case == 'specialist_tampered_goal':
        def mutate(row):
            body = json.loads(row['body'])
            body['goal'] = '被篡改的目标'
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('agent_specialist', mutate)
    elif case == 'specialist_invalid_approval':
        def mutate(row):
            body = json.loads(row['body'])
            body['approval'] = 'always'
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('agent_specialist', mutate)
    elif case == 'specialist_extra_auto_send':
        def mutate(row):
            body = json.loads(row['body'])
            body['auto_send'] = True
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('agent_specialist', mutate)
    elif case == 'specialist_bad_nonce':
        def mutate(row):
            body = json.loads(row['body'])
            body['import_nonce'] = 'NOT_HEX'
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('agent_specialist', mutate)
    elif case == 'style_wrong_id':
        def mutate(row):
            row['id'] = '0' * 64
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_chatroom_username':
        def mutate(row):
            body = json.loads(row['body'])
            body['username'] = '12345@chatroom'
            row['id'] = digest([ACCOUNT, body['username']])
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_self_username':
        def mutate(row):
            body = json.loads(row['body'])
            body['username'] = ACCOUNT
            row['id'] = digest([ACCOUNT, ACCOUNT])
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_zero_version':
        def mutate(row):
            body = json.loads(row['body'])
            body['version'] = 0
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_bool_version':
        def mutate(row):
            body = json.loads(row['body'])
            body['version'] = True
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_missing_tone_no_leak':
        def mutate(row):
            body = json.loads(row['body'])
            body['preferences']['address'] = SECRET_STYLE_NOTE
            del body['preferences']['tone']
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'style_extra_api_key':
        def mutate(row):
            body = json.loads(row['body'])
            body['api_key'] = SECRET_API_KEY
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('reply_style', mutate)
    elif case == 'referral_always_with_profile':
        def mutate(row):
            body = json.loads(row['body'])
            body['policy']['mode'] = 'always'
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('referral_policy', mutate)
    elif case == 'referral_self_introducer':
        def mutate(row):
            body = json.loads(row['body'])
            body['policy']['introducers'] = [ACCOUNT]
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('referral_policy', mutate)
    elif case == 'referral_chatroom_introducer':
        def mutate(row):
            body = json.loads(row['body'])
            body['policy']['introducers'] = ['999@chatroom']
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('referral_policy', mutate)
    elif case == 'referral_wrong_id':
        def mutate(row):
            row['id'] = SECOND
            return row
        replace_kind('referral_policy', mutate)
    elif case == 'referral_extra_running_flag':
        def mutate(row):
            body = json.loads(row['body'])
            body['running'] = True
            row['body'] = json.dumps(body, ensure_ascii=False)
            return row
        replace_kind('referral_policy', mutate)
    elif case.startswith('forbidden_'):
        forbidden_kind = {
            'forbidden_profile_kind': 'profile',
            'forbidden_auto_reply_kind': 'auto_reply_config',
            'forbidden_contact_memory_kind': 'contact_memory',
            'forbidden_model_consent_kind': 'model_consent',
            'forbidden_mcp_client_kind': 'mcp_client',
        }[case]
        manifest['records'].append({
            'kind': forbidden_kind, 'id': 'injected-1', 'account': ACCOUNT,
            'body': json.dumps({'api_key': SECRET_API_KEY}), 'updated': 1.0,
        })
    elif case == 'unsupported_version_3':
        manifest['version'] = 3
    elif case == 'bool_version':
        manifest['version'] = True
    elif case == 'bad_favorite_source':
        for row in manifest['records']:
            if row['kind'] == 'library_item' and json.loads(row['body'])['kind'] == 'favorite':
                body = json.loads(row['body'])
                body['source']['anchor'] = 'msg:not-favorite'
                row['body'] = json.dumps(body, ensure_ascii=False)
                break
    elif case == 'bad_biz_source':
        for row in manifest['records']:
            if row['kind'] == 'library_item' and json.loads(row['body'])['kind'] == 'biz':
                body = json.loads(row['body'])
                body['source']['article_index'] = -1
                row['body'] = json.dumps(body, ensure_ascii=False)
                break

    bad_zip = _pack_zip(manifest, tmp_path / f'{case}.zip')
    dest = tmp_path / f'restore-{case}'
    with pytest.raises(ApplicationBackupError) as exc_info:
        restore_backup(bad_zip, dest)
    assert not dest.exists()
    if case == 'style_missing_tone_no_leak':
        assert SECRET_STYLE_NOTE not in str(exc_info.value)


def test_undeclared_xwmem_file_in_zip_and_tampered_staging_db_are_rejected(tmp_path):
    source_ai = _make_ai(tmp_path / 'src' / 'ai')
    with source_ai.store.connection() as db:
        kp.snapshot(db, ACCOUNT, expected=0, event=kp.Toggle(action='enable', id='pricing'))
        manifest = _capture(db, ACCOUNT, version=2)

    # Even if an attacker adds peer.xwmem and updates _integrity/checksums.json, restore_backup rejects it.
    xwmem_zip = _pack_zip(
        manifest,
        tmp_path / 'with-xwmem.zip',
        extra_files={'peer.xwmem': b'encrypted-memory'},
        include_extra_in_checksums=True,
    )
    with pytest.raises(ApplicationBackupError, match='未声明文件'):
        restore_backup(xwmem_zip, tmp_path / 'out-xwmem')

    # Tampered staging SQLite (injecting an extra profile row after verification) is rejected by apply_backup.
    good_zip = _pack_zip(manifest, tmp_path / 'good.zip')
    verified_dir = tmp_path / 'verified'
    restore_backup(good_zip, verified_dir)
    import sqlite3
    with sqlite3.connect(verified_dir / 'ai' / 'ai.sqlite3') as db:
        db.execute(
            "INSERT INTO records(kind,id,account,body,updated) VALUES('profile','p1','',?,1.0)",
            (json.dumps({'api_key': SECRET_API_KEY}),),
        )
    target_ai = _make_ai(tmp_path / 'target' / 'ai')
    with pytest.raises(ApplicationBackupError, match='未声明或不支持的记录类型'):
        apply_backup(LibraryService(target_ai, lambda owner: owner), verified_dir)
    with target_ai.store.connection() as db:
        assert db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 0


def test_http_routes_round_trip_account_discovery_and_423_lock_protection(rig, tmp_path, monkeypatch):
    source_ai = _make_ai(tmp_path / 'http-src' / 'ai')
    _populate_full_account(source_ai, ACCOUNT, include_sensitive=True)
    # Also create a Phase-D-only account (only reply_style + referral_policy, no matters/library).
    phase_d_only_account = 'wxid_phase_d_only'
    reply_style.preferences(
        source_ai.store,
        reply_style.StyleEdit(
            account=phase_d_only_account, owner=phase_d_only_account, username=PEER,
            snapshotGeneration='g1', version=0,
            preferences=reply_style.Preferences(
                relationship='伙伴', tone='直爽', phrasing='简洁', address='阿明', avoid='不绕弯子',
            ),
        ),
        lambda: None,
    )

    vault = credential_vault.CredentialVaultRuntime()
    monkeypatch.setattr(credential_vault, '_VAULT_RUNTIME', vault)
    monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: source_ai)
    monkeypatch.setattr(backup_router, 'get_ai_service', lambda: source_ai)

    local_client = TestClient(app, base_url='http://127.0.0.1', client=('127.0.0.1', 8123))
    remote_client = TestClient(app, base_url='http://127.0.0.1', client=('192.0.2.9', 8123))

    # Non-loopback client denied with HTTP 403.
    assert remote_client.post('/api/data-backup/export', params={'account': ACCOUNT}).status_code == 403

    # Phase-D-only account is recognized as an application account and can export.
    assert phase_d_only_account in application_accounts.list_application_accounts()['accounts']
    exported_resp = local_client.post('/api/data-backup/export', params={'account': ACCOUNT})
    assert exported_resp.status_code == 200, exported_resp.text[:250]
    zip_bytes = exported_resp.content
    assert SECRET_API_KEY.encode() not in zip_bytes
    assert SECRET_MCP_TOKEN.encode() not in zip_bytes

    # Switch backend to a clean target AIStore and restore via HTTP.
    target_ai = _make_ai(tmp_path / 'http-dst' / 'ai')
    monkeypatch.setattr(application_accounts, 'get_ai_service', lambda: target_ai)
    monkeypatch.setattr(backup_router, 'get_ai_service', lambda: target_ai)

    # 1. Locked app lock returns HTTP 423 on both export and restore and writes nothing.
    monkeypatch.setattr(vault, 'authorize_request', lambda: (0, 'APP_LOCK_LOCKED'))
    locked_export = local_client.post('/api/data-backup/export', params={'account': ACCOUNT})
    assert locked_export.status_code == 423
    assert locked_export.headers.get('cache-control') == 'no-store'
    locked_restore = local_client.post(
        '/api/data-backup/restore',
        files={'file': ('backup.zip', BytesIO(zip_bytes), 'application/zip')},
    )
    assert locked_restore.status_code == 423
    assert locked_restore.headers.get('cache-control') == 'no-store'
    with target_ai.store.connection() as db:
        assert db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 0

    # 2. App lock changing mid-restore rolls back DB + attachment files with HTTP 423.
    monkeypatch.setattr(vault, 'authorize_request', lambda: (7, None))
    monkeypatch.setattr(vault, 'request_epoch_is_current', lambda epoch: epoch == 7)
    monkeypatch.setattr(vault, 'run_if_request_epoch_current', lambda epoch, commit: False)
    interrupted_restore = local_client.post(
        '/api/data-backup/restore',
        files={'file': ('backup.zip', BytesIO(zip_bytes), 'application/zip')},
    )
    assert interrupted_restore.status_code == 423
    assert interrupted_restore.headers.get('cache-control') == 'no-store'
    with target_ai.store.connection() as db:
        assert db.execute('SELECT COUNT(*) FROM records').fetchone()[0] == 0
    if (target_ai.store.root / 'library').exists():
        assert not [p for p in (target_ai.store.root / 'library').glob('**/*') if p.is_file()]

    # 3. Unlocked restore succeeds via HTTP and returns full Manifest v2 summary.
    monkeypatch.setattr(vault, 'run_if_request_epoch_current', lambda epoch, commit: (commit(), True)[1])
    ok_restore = local_client.post(
        '/api/data-backup/restore',
        files={'file': ('backup.zip', BytesIO(zip_bytes), 'application/zip')},
    )
    assert ok_restore.status_code == 200, ok_restore.text[:250]
    body = ok_restore.json()
    assert body['status'] == 'restored'
    assert body['manifest_version'] == 2
    assert body['added']['knowledge_registries'] == 1
    assert body['added']['specialists'] == 2
    assert body['added']['reply_styles'] == 2
    assert body['added']['referral_policies'] == 1

    # 4. App lock changing mid-export returns HTTP 423.
    checks = iter([True, False, False])
    monkeypatch.setattr(vault, 'request_epoch_is_current', lambda epoch: next(checks, False))
    mid_lock_export = local_client.post('/api/data-backup/export', params={'account': ACCOUNT})
    assert mid_lock_export.status_code == 423
    assert mid_lock_export.headers.get('cache-control') == 'no-store'
    monkeypatch.setattr(vault, 'request_epoch_is_current', lambda epoch: epoch == 7)

    # 5. Corrupt ZIP upload returns HTTP 422 and writes nothing.
    corrupt_resp = local_client.post(
        '/api/data-backup/restore',
        files={'file': ('bad.zip', BytesIO(b'not-a-zip'), 'application/zip')},
    )
    assert corrupt_resp.status_code == 422
