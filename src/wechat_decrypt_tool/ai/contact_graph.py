"""Read-only contact relation graph centered on one private contact's authorized sources.

Reuses Item 05's reference identity format (kind, id, version, state) from reply_context.py
and strictly re-verifies permissions, visibility, active status, lock epoch and versions on
every graph and node-detail request. Never scans the address book and never expands other
group members' conversations.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import sqlite3
import threading
import time
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError, model_validator

from ..account_workers import account_to_thread
from ..chat_helpers import _load_contact_rows, _pick_display_name, _resolve_account_dir
from ..credential_vault import (
    CredentialVaultCorruptError,
    CredentialVaultError,
    CredentialVaultLockedError,
    get_credential_vault,
)
from ..snapshot_registry import resolve_account_database_dir
from . import agent_studio, contact_memory, knowledge_packs, reply_assist, reply_context, reply_style
from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel
from .messages import iter_message_pages

CONFIG_KIND = 'auto_reply_config'
ATTEMPT_KIND = 'auto_reply_attempt'
EXCERPT_LENGTH = 160

NodeKind = Literal['session', 'memory', 'knowledge', 'specialist']
_RELATION_LABELS = {
    'session': '已授权共同群',
    'memory': '已确认记忆',
    'knowledge': '已授权知识条目',
    'specialist': '已授权沟通专员',
}


class RelationGraphAccessError(Exception):
    """Raised when a requested node or state is unauthorized, revoked, or stale."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class RelationGraphCorruptError(Exception):
    """Raised when stored config or source records are corrupt. Never degrades to empty."""


class NodeSelection(StrictModel):
    kind: NodeKind
    id: Nonblank = Field(max_length=256)
    version: str | int | None = None

    @classmethod
    def _valid_version(cls, value):
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            raise ValueError('资料版本不能为空白')
        if isinstance(value, int) and value < 0:
            raise ValueError('资料版本不能为负数')
        return value

    def model_post_init(self, __context):
        self._valid_version(self.version)


class RelationGraphRequest(reply_style.StyleScope):
    selected: NodeSelection | None = None
    lock_epoch: int | None = Field(default=None, ge=0)
    memory_revision: str | None = Field(default=None, pattern=r'^([a-f0-9]{32})?$')

    @model_validator(mode='after')
    def distinct_peer(self):
        if self.username == self.owner:
            raise ValueError('请选择其他联系人')
        return self


def _read_verified_window_with_anchors(reader, account, username, owner, checkpoint, *, limit):
    with closing(reader(account, username, None, None, descending=True, message_kind='text',
                        page_size=limit, checkpoint=checkpoint)) as pages:
        page = next(pages)
    checkpoint()
    messages = reply_style.verified_messages(page, username, owner, 'text')
    anchors = {msg['source']: msg.get('anchor') for msg in page['messages'] if msg.get('source')}
    return [msg | {'anchor': anchors.get(msg['source'])} for msg in messages], page['has_more']


def _load_contact_assist_config(store, scope):
    raw = store.get(CONFIG_KIND, scope.account)
    if raw is None:
        return 0, None
    if not isinstance(raw, dict) or raw.get('account') != scope.account or not isinstance(raw.get('sessions'), list):
        raise RelationGraphCorruptError('自动回复配置损坏或与当前账号不匹配')
    if not all(isinstance(s, dict) for s in raw['sessions']):
        raise RelationGraphCorruptError('自动回复会话名单配置损坏')
    version = raw.get('version', 0)
    if type(version) is not int or version < 0:
        raise RelationGraphCorruptError('自动回复配置版本损坏')
    session = next((s for s in raw['sessions'] if s.get('session_id') == scope.username), None)
    if session is None:
        return version, None
    if type(session.get('enabled')) is not bool:
        raise RelationGraphCorruptError('联系人自动回复开关配置损坏')
    if session.get('enabled') is not True or session.get('assist') is None:
        return version, None
    try:
        assist = reply_assist.Assistance.model_validate(session['assist'])
    except ValidationError:
        raise RelationGraphCorruptError('联系人拟人回复资料配置损坏') from None
    return version, assist


def _load_latest_used_references(store, scope):
    with store.connection() as db:
        row = db.execute(
            """SELECT body FROM records
               WHERE kind=? AND account=? AND json_extract(body,'$.session_id')=?
                 AND json_extract(body,'$.assisted')=1
                 AND coalesce(json_extract(body,'$.history_hidden'),0)=0
                 AND json_extract(body,'$.status') IN ('awaiting_approval','pending','submitting','completed')
               ORDER BY updated DESC, id DESC LIMIT 1""",
            (ATTEMPT_KIND, scope.account, scope.username),
        ).fetchone()
    if not row:
        return []
    try:
        attempt = json.loads(row[0])
    except json.JSONDecodeError:
        raise RelationGraphCorruptError('回复引用记录损坏') from None
    if attempt.get('account') != scope.account or attempt.get('owner') != scope.owner:
        return []
    refs = attempt.get('references')
    return refs if isinstance(refs, list) else []


def _group_is_visible(root, group_id):
    try:
        reply_context._visible_sessions(root, [group_id])
    except reply_style.StyleConflict:
        return False
    return True


def _check_selected_version(selected: NodeSelection, current_version):
    if selected.version is not None and selected.version != current_version:
        raise RelationGraphAccessError(409, '所选资料版本已变化，请刷新关系图后再查看')


def _collect_graph(root, body: RelationGraphRequest, store, reader, epoch: int, cancelled: threading.Event, checkpoint):
    vault = get_credential_vault()
    checkpoint()
    reply_style.verify_scope(root, body, checkpoint)
    db_dir = resolve_account_database_dir(root)
    contact_db = db_dir / 'contact.db'
    contact_rows = _load_contact_rows(contact_db, [body.username])
    contact_label = _pick_display_name(contact_rows.get(body.username), body.username)

    config_version, assist = _load_contact_assist_config(store, body)
    used_refs = _load_latest_used_references(store, body)

    nodes = []
    edges = []
    detail = None
    selected = body.selected
    selected_error = None

    def add_node(node):
        nodes.append(node)
        edges.append(dict(
            id=f"contact:{body.username}->{node['kind']}:{node['id']}",
            from_id=body.username,
            to_kind=node['kind'],
            to_id=node['id'],
            relation=_RELATION_LABELS[node['kind']],
        ))

    # 1. Authorized common groups ONLY (never scan address book, never expand other members).
    configured_groups = [s for s in assist.sources.sessions if s.endswith('@chatroom')] if assist else []
    shared = reply_style.shared_groups(root, body, cancelled) if configured_groups else set()
    authorized_groups = []
    group_names = {}
    if configured_groups:
        candidate_groups = [g for g in configured_groups if g in shared]
        if candidate_groups:
            group_names = _load_contact_rows(contact_db, candidate_groups)

    for group_id in configured_groups:
        checkpoint()
        if group_id not in shared:
            if selected and selected.kind == 'session' and selected.id == group_id:
                selected_error = RelationGraphAccessError(403, '该群不再是当前联系人的共同群聊，无法查看')
            continue
        if not _group_is_visible(root, group_id):
            if selected and selected.kind == 'session' and selected.id == group_id:
                selected_error = RelationGraphAccessError(409, '关联群聊已隐藏或不可见，无法查看原资料')
            continue
        try:
            owner_match = reply_style.verified_owner(root, group_id, checkpoint) == body.owner
        except reply_style.StyleConflict:
            owner_match = False
        if not owner_match:
            if selected and selected.kind == 'session' and selected.id == group_id:
                selected_error = RelationGraphAccessError(409, '关联群聊的本人身份或消息表已变化，请刷新')
            continue

        messages, truncated_window = _read_verified_window_with_anchors(
            reader, body.account, group_id, body.owner, checkpoint, limit=reply_context.RELATED
        )
        # Strictly retain ONLY the current private contact's own messages in this authorized group.
        peer_messages = [m for m in messages if m['sender'] == body.username]
        msg_refs = [
            dict(
                kind='session',
                chat=group_id,
                id=m['source'],
                version=digest([m['time'], m['text']]),
                time=m['time'],
                anchor=m.get('anchor'),
                text=m['text'],
            )
            for m in peer_messages
        ]
        group_version = digest([body.snapshotGeneration, group_id, [[r['id'], r['version']] for r in msg_refs]])
        group_used = any(
            r.get('kind') == 'session' and r.get('chat') == group_id
            and any(mr['id'] == r.get('id') and mr['version'] == r.get('version') for mr in msg_refs)
            for r in used_refs
        )
        group_state = 'used' if group_used else 'unused'
        group_label = _pick_display_name(group_names.get(group_id), group_id)
        authorized_groups.append(group_id)

        add_node(dict(
            kind='session',
            id=group_id,
            chat=group_id,
            version=group_version,
            state=group_state,
            label=group_label,
            basis='已授权关联共同群（仅读取当前联系人发言）',
            validity='valid',
            available=True,
            message_count=len(msg_refs),
            source_refs=[
                dict(kind='session', chat=group_id, id=r['id'], version=r['version'])
                for r in msg_refs
            ],
        ))

        if selected and selected.kind == 'session':
            if selected.id == group_id:
                _check_selected_version(selected, group_version)
                detail = dict(
                    kind='session',
                    id=group_id,
                    chat=group_id,
                    version=group_version,
                    state=group_state,
                    label=group_label,
                    basis='已授权关联共同群（仅读取当前联系人发言，不展开其他群成员对话）',
                    validity='valid',
                    validity_label='已获准且可见',
                    can_open_chat=True,
                    truncated_window=truncated_window,
                    messages=[
                        dict(
                            kind='session',
                            chat=group_id,
                            id=r['id'],
                            version=r['version'],
                            time=r['time'],
                            anchor=r['anchor'],
                            excerpt=r['text'][:EXCERPT_LENGTH],
                            text=r['text'],
                            truncated=len(r['text']) > EXCERPT_LENGTH,
                        )
                        for r in msg_refs
                    ],
                )
            else:
                matched_msg = next((r for r in msg_refs if r['id'] == selected.id), None)
                if matched_msg is not None:
                    _check_selected_version(selected, matched_msg['version'])
                    msg_used = any(
                        r.get('kind') == 'session' and r.get('chat') == group_id
                        and r.get('id') == matched_msg['id'] and r.get('version') == matched_msg['version']
                        for r in used_refs
                    )
                    detail = dict(
                        kind='session',
                        id=matched_msg['id'],
                        chat=group_id,
                        version=matched_msg['version'],
                        state='used' if msg_used else 'unused',
                        label=f'{group_label} · {time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(matched_msg["time"]))}',
                        basis=f'已授权共同群「{group_label}」中的当前联系人发言',
                        validity='valid',
                        validity_label='已获准且原文一致',
                        can_open_chat=True,
                        messages=[
                            dict(
                                kind='session',
                                chat=group_id,
                                id=matched_msg['id'],
                                version=matched_msg['version'],
                                time=matched_msg['time'],
                                anchor=matched_msg['anchor'],
                                excerpt=matched_msg['text'][:EXCERPT_LENGTH],
                                text=matched_msg['text'],
                                truncated=len(matched_msg['text']) > EXCERPT_LENGTH,
                            )
                        ],
                    )

    # 2. Confirmed active contact_memory entries (requires unlocked vault and matching lock_epoch/memory_revision).
    vault_status = vault.get_status(store.root.parent)
    if vault_status['corrupt']:
        raise CredentialVaultCorruptError('应用锁状态损坏，请先修复凭据库')
    if vault_status['locked'] or not vault.request_epoch_is_current(epoch):
        raise CredentialVaultLockedError('应用锁状态已变化，请解锁后重新查看关系图')

    memory_revision = ''
    memory_status = 'app_lock_required'
    if vault_status['enabled']:
        image, mem_epoch, previous = contact_memory.store.load(store, body)
        if mem_epoch != epoch or not vault.request_epoch_is_current(epoch):
            raise CredentialVaultLockedError('应用锁状态已变化，请解锁后重新查看关系图')
        memory_revision = image.revision
        if body.memory_revision is not None and body.memory_revision != memory_revision:
            raise RelationGraphAccessError(409, '联系人记忆已更新或清空，请刷新关系图')
        memory_status = 'ready' if previous else 'empty'
        if previous:
            now = int(time.time())
            with contact_memory.store.database(image.database) as db:
                health = contact_memory.records.health(db, now)
                if health['damaged']:
                    raise RelationGraphAccessError(409, '联系人记忆索引异常，请先在联系人记忆中修复')
                excluded = set(health['conflicts'] + health['expired'])
                active_rows = db.execute("SELECT * FROM memories WHERE status='active' ORDER BY id").fetchall()
                all_by_id = {str(r['id']): r for r in db.execute('SELECT id, status FROM memories').fetchall()}

                for row in active_rows:
                    checkpoint()
                    if row['id'] in excluded:
                        continue
                    key = str(row['id'])
                    mem_used = any(
                        r.get('kind') == 'memory' and r.get('id') == key and r.get('version') == memory_revision
                        for r in used_refs
                    )
                    mem_state = 'used' if mem_used else 'unused'
                    if row['source']:
                        basis = '从当前私聊确认的联系人记忆'
                    else:
                        basis = '手动确认的联系人记忆'
                    if assist and assist.use_memory:
                        basis += '（已允许拟人回复参考）'

                    add_node(dict(
                        kind='memory',
                        id=key,
                        version=memory_revision,
                        state=mem_state,
                        label=row['label'],
                        category=row['category'],
                        basis=basis,
                        validity='valid',
                        available=True,
                        has_original_source=bool(row['source']),
                    ))

                    if selected and selected.kind == 'memory' and selected.id == key:
                        _check_selected_version(selected, memory_revision)
                        original_message = None
                        if row['source']:
                            direct_msgs, _ = _read_verified_window_with_anchors(
                                reader, body.account, body.username, body.owner, checkpoint, limit=reply_style.WINDOW
                            )
                            matched = next(
                                (m for m in direct_msgs if m['source'] == row['source']
                                 and m['sender'] == body.username and m['text'] == row['quote']),
                                None,
                            )
                            if matched is not None:
                                original_message = dict(
                                    available=True,
                                    can_jump=bool(matched.get('anchor')),
                                    chat=body.username,
                                    source_id=matched['source'],
                                    version=digest([matched['time'], matched['text']]),
                                    anchor=matched.get('anchor'),
                                    time=matched['time'],
                                    excerpt=matched['text'][:EXCERPT_LENGTH],
                                    text=matched['text'],
                                    truncated=len(matched['text']) > EXCERPT_LENGTH,
                                )
                            else:
                                original_message = dict(
                                    available=False,
                                    can_jump=False,
                                    chat=body.username,
                                    source_id=row['source'],
                                    anchor=None,
                                    time=row['source_time'],
                                    excerpt=None,
                                    reason='原消息已撤回、变更或超出近期可定位范围',
                                )
                        detail = dict(
                            kind='memory',
                            id=key,
                            version=memory_revision,
                            state=mem_state,
                            label=row['label'],
                            category=row['category'],
                            text=row['text'],
                            due_at=row['due_at'],
                            basis=basis,
                            validity='valid',
                            validity_label='已确认且有效',
                            original_message=original_message,
                        )

                if selected and selected.kind == 'memory' and detail is None:
                    existing = all_by_id.get(selected.id)
                    if existing is not None:
                        selected_error = RelationGraphAccessError(409, '该条联系人记忆已停用、过期、冲突或未确认，无法查看')
                    else:
                        selected_error = RelationGraphAccessError(409, '该条联系人记忆不存在或已清空')
        elif selected and selected.kind == 'memory':
            selected_error = RelationGraphAccessError(409, '该联系人暂无有效的已确认记忆')
    else:
        if body.memory_revision:
            raise RelationGraphAccessError(409, '应用锁未开启，原记忆版本已失效')
        if selected and selected.kind == 'memory':
            raise CredentialVaultError(
                '联系人记忆必须加密，请先在设置中开启并解锁应用锁',
                status_code=409,
                code='APP_LOCK_REQUIRED',
            )

    # 3. Authorized knowledge packs & specialist from assist guidance.
    guidance = assist.guidance if assist else None
    if guidance and guidance.pack_ids:
        checkpoint()
        with store.connection() as db:
            kb_state = knowledge_packs.snapshot(db, body.account)
        enabled_packs = {p['id'] for p in kb_state['packs'] if p['enabled']}
        pack_titles = {p['id']: p['title'] for p in kb_state['packs']}
        kb_revision = kb_state['revision']
        cards_by_id = {c['id']: c for c in kb_state['cards']}

        for card in kb_state['cards']:
            checkpoint()
            if card['pack_id'] not in guidance.pack_ids or card['pack_id'] not in enabled_packs or card['withdrawn']:
                continue
            kb_used = any(
                r.get('kind') == 'knowledge' and r.get('id') == card['id'] and r.get('version') == kb_revision
                for r in used_refs
            )
            kb_state_label = 'used' if kb_used else 'unused'
            pack_title = pack_titles.get(card['pack_id'], card['pack_id'])
            basis = f'已授权知识包「{pack_title}」（版本 {kb_revision}）'
            add_node(dict(
                kind='knowledge',
                id=card['id'],
                version=kb_revision,
                state=kb_state_label,
                label=card['title'],
                pack_id=card['pack_id'],
                pack_title=pack_title,
                basis=basis,
                validity='valid',
                available=True,
            ))
            if selected and selected.kind == 'knowledge' and selected.id == card['id']:
                _check_selected_version(selected, kb_revision)
                detail = dict(
                    kind='knowledge',
                    id=card['id'],
                    version=kb_revision,
                    state=kb_state_label,
                    label=card['title'],
                    pack_id=card['pack_id'],
                    pack_title=pack_title,
                    claim=card['claim'],
                    glossary=card['glossary'],
                    evidence=card['evidence'],
                    text='\n'.join(card[k] for k in ('claim', 'glossary', 'evidence')),
                    basis=basis,
                    validity='valid',
                    validity_label='知识包已启用且策略卡有效',
                )
        if selected and selected.kind == 'knowledge' and detail is None:
            card = cards_by_id.get(selected.id)
            if card and (card['withdrawn'] or card['pack_id'] not in enabled_packs):
                selected_error = RelationGraphAccessError(409, '该知识条目已撤回或所属知识包已停用')
            else:
                selected_error = RelationGraphAccessError(403, '该知识条目未获当前联系人授权')

    if guidance and guidance.specialist_id:
        checkpoint()
        try:
            spec = agent_studio.resolve(store, body.account, guidance.specialist_id)
        except ValueError as exc:
            if '不存在' in str(exc):
                spec = None
            else:
                raise RelationGraphCorruptError(str(exc)) from None
        if spec is not None and spec.get('approval') != 'preview':
            spec_version = digest(spec)
            spec_used = any(
                r.get('kind') == 'specialist' and r.get('id') == spec['id'] and r.get('version') == spec_version
                for r in used_refs
            )
            spec_state = 'used' if spec_used else 'unused'
            basis = '已授权沟通专员'
            add_node(dict(
                kind='specialist',
                id=spec['id'],
                version=spec_version,
                state=spec_state,
                label=spec['title'],
                approval=spec['approval'],
                basis=basis,
                validity='valid',
                available=True,
            ))
            if selected and selected.kind == 'specialist' and selected.id == spec['id']:
                _check_selected_version(selected, spec_version)
                detail = dict(
                    kind='specialist',
                    id=spec['id'],
                    version=spec_version,
                    state=spec_state,
                    label=spec['title'],
                    relationship=spec['relationship'],
                    goal=spec['goal'],
                    boundaries=spec['boundaries'],
                    approval=spec['approval'],
                    text='\n'.join(spec[k] for k in ('relationship', 'goal', 'boundaries')),
                    basis=basis,
                    validity='valid',
                    validity_label='沟通专员已授权且配置有效',
                )
        elif selected and selected.kind == 'specialist':
            selected_error = RelationGraphAccessError(403, '该沟通专员不可用于当前联系人或已失效')

    if selected is not None and detail is None:
        if selected_error is not None:
            raise selected_error
        if selected.kind == 'session':
            raise RelationGraphAccessError(403, '该关联会话未获授权、已取消关联或内容已变化')
        if selected.kind == 'knowledge':
            raise RelationGraphAccessError(403, '该知识条目未获授权或已取消关联')
        if selected.kind == 'specialist':
            raise RelationGraphAccessError(403, '该沟通专员未获授权或已取消关联')
        raise RelationGraphAccessError(409, '所选资料已失效或不在授权范围内')

    checkpoint()
    if not vault.request_epoch_is_current(epoch):
        raise CredentialVaultLockedError('应用锁状态已变化，请解锁后重新查看关系图')

    return dict(
        account=body.account,
        owner=body.owner,
        username=body.username,
        snapshotGeneration=body.snapshotGeneration,
        lock_epoch=epoch,
        memory_revision=memory_revision,
        memory_status=memory_status,
        config_version=config_version,
        center=dict(kind='contact', id=body.username, username=body.username, label=contact_label),
        nodes=nodes,
        edges=edges,
        detail=detail,
    )


async def handle(request, body: RelationGraphRequest, service, *, reader=iter_message_pages):
    from ..routers.chat_contacts import _SessionDetailCancelled

    root = _resolve_account_dir(body.account)
    if root.name != body.account:
        raise HTTPException(409, '数据账号已变化，请重新选择')

    vault = get_credential_vault()
    epoch = getattr(request.state, 'app_lock_request_epoch', None)
    if epoch is None:
        epoch, blocked = vault.authorize_request()
        if blocked:
            raise CredentialVaultLockedError('应用已锁定，请解锁后查看关系图')
    if body.lock_epoch is not None and body.lock_epoch != epoch:
        raise HTTPException(409, '应用锁状态已变化，请重新读取关系图')

    cancelled = threading.Event()

    def checkpoint():
        if cancelled.is_set() or getattr(service, 'stopping', False):
            raise _SessionDetailCancelled()
        if not vault.request_epoch_is_current(epoch):
            raise CredentialVaultLockedError('应用锁状态已变化，请重新解锁')
        if root.name in service.store.revoked_accounts:
            raise reply_style.StyleConflict('账号已移除，关系图已失效')

    worker = asyncio.create_task(
        account_to_thread(root, _collect_graph, root, body, service.store, reader, epoch, cancelled, checkpoint)
    )
    try:
        while not worker.done():
            if await request.is_disconnected():
                cancelled.set()
                worker.cancel()
                raise _SessionDetailCancelled()
            await asyncio.wait({worker}, timeout=0.1)
        result = await worker
        if not vault.request_epoch_is_current(epoch):
            raise CredentialVaultLockedError('应用锁状态已变化，请重新解锁')
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
    except _SessionDetailCancelled as exc:
        raise HTTPException(499, '关系图请求已取消') from exc
    except RelationGraphAccessError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except reply_context.UnsharedGroup as exc:
        raise HTTPException(403, str(exc)) from exc
    except reply_style.StyleConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except CredentialVaultLockedError:
        raise
    except CredentialVaultError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except (RelationGraphCorruptError, knowledge_packs.InvalidRegistry, reply_style.InvalidStyleRecord) as exc:
        raise HTTPException(500, str(exc)) from exc
    except (ValidationError, UnicodeError) as exc:
        raise HTTPException(422, '关系图请求格式不正确') from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (sqlite3.Error, OSError) as exc:
        raise HTTPException(500, '联系人关系图读写失败，请检查本地数据库') from exc
    finally:
        cancelled.set()
        if not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
