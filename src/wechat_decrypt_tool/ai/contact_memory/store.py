"""Never open a plaintext database file. Only authenticated, application-created images enter SQLite."""
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import os
import sqlite3
import time
from typing import Literal
from uuid import uuid4

from pydantic import ValidationError

from ...credential_vault import (
    CONTACT_DRAFT, CONTACT_MEMORY, CredentialVaultCorruptError, CredentialVaultError, CredentialVaultLockedError,
    get_credential_vault, is_sealed_envelope, seal_envelope, unseal_envelope,
)
from ...local_search.index import load_vectors
from ..insight_live import digest
from ..insight_schemas import Nonblank, StrictModel
from ..reply_style import StyleConflict
from . import records

MAX_BYTES = 16 * 1024 * 1024
MAX_TRANSFER = 32 * 1024 * 1024


class MemoryImage(StrictModel):
    format: Literal[1]
    account: Nonblank
    owner: Nonblank
    username: Nonblank
    revision: str
    database: str | None
    rollback: str | None


def identity(scope):
    return digest([scope.account, scope.username])


def access(store):
    vault = get_credential_vault()
    epoch, _ = vault.authorize_request()
    status = vault.get_status(store.root.parent)
    if status['corrupt']:
        raise CredentialVaultCorruptError('应用锁状态损坏，请先修复凭据库')
    if not status['enabled']:
        raise CredentialVaultError('联系人记忆必须加密，请先在设置中开启并解锁应用锁',
                                   status_code=409, code='APP_LOCK_REQUIRED')
    if status['locked'] or not vault.request_epoch_is_current(epoch):
        raise CredentialVaultLockedError('应用锁状态已变化，请解锁后重新读取记忆')
    return epoch


def decode(store, key, account, raw):
    try:
        body = json.loads(raw)
        if not isinstance(body, dict) or set(body) != {'payload'} or not is_sealed_envelope(body['payload']):
            raise CredentialVaultCorruptError('联系人记忆不是密文')
        data = get_credential_vault().unseal_value(body['payload'], scope=f'{CONTACT_MEMORY}:{key}',
                                                    field='payload', output_dir=store.root.parent)
        image = MemoryImage.model_validate(data)
    except (ValidationError, json.JSONDecodeError, UnicodeError):
        raise CredentialVaultCorruptError('联系人记忆封包损坏') from None
    if image.account != account or identity(image) != key or not image.revision or not image.database:
        raise CredentialVaultCorruptError('联系人记忆的来源或版本不正确')
    return image


def load(store, scope):
    epoch = access(store)
    key = identity(scope)
    with store.connection() as conn:
        if scope.account in store.revoked_accounts:
            raise StyleConflict('该账号已被移除')
        row = conn.execute('SELECT account,body FROM records WHERE kind=? AND id=?', (CONTACT_MEMORY, key)).fetchone()
    if row is None:
        image = MemoryImage(format=1, account=scope.account, owner=scope.owner, username=scope.username,
                            revision='', database=None, rollback=None)
    else:
        image = decode(store, key, row['account'], row['body'])
        if (image.account, image.owner, image.username) != (scope.account, scope.owner, scope.username):
            raise StyleConflict('联系人记忆与当前身份不匹配')
    return image, epoch, row['body'] if row else None


@contextmanager
def database(encoded=None):
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        load_vectors(db)
        if encoded is not None:
            try:
                raw = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise CredentialVaultCorruptError('联系人记忆数据库编码损坏') from None
            if not raw or len(raw) > MAX_BYTES:
                raise CredentialVaultCorruptError('联系人记忆数据库大小无效')
            db.deserialize(raw)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('PRAGMA secure_delete=ON')
        db.execute('PRAGMA journal_mode=MEMORY')
        if encoded is None:
            db.executescript(records.SCHEMA)
            db.execute(records.VECTOR_SQL)
        elif db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise CredentialVaultCorruptError('联系人记忆库完整性检查失败')
        yield db


def serialize(db):
    db.commit()
    raw = db.serialize()
    if len(raw) > MAX_BYTES:
        raise ValueError('单个联系人的记忆超过 16 MiB，请导出后整理')
    return base64.b64encode(raw).decode('ascii')


def save(store, image, epoch, previous, checkpoint, *, clear=False):
    vault = get_credential_vault()
    key = identity(image)
    if not clear:
        image.revision = uuid4().hex
        payload = vault.seal_value(image.model_dump(), scope=f'{CONTACT_MEMORY}:{key}',
                                   field='payload', output_dir=store.root.parent)
        if not is_sealed_envelope(payload):
            raise CredentialVaultLockedError('记忆未加密，已停止写入')
        encoded = json.dumps({'payload': payload}, separators=(',', ':'))

    def commit():
        checkpoint()
        with store.connection() as conn:
            if image.account in store.revoked_accounts:
                raise StyleConflict('该账号已被移除')
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT account,body FROM records WHERE kind=? AND id=?', (CONTACT_MEMORY, key)).fetchone()
            if (row['body'] if row else None) != previous or row and row['account'] != image.account:
                raise StyleConflict('记忆已变化，请重新读取后核对')
            if clear:
                if conn.execute("""SELECT 1 FROM records WHERE kind='auto_reply_attempt' AND account=?
                                    AND json_extract(body,'$.session_id')=? AND json_extract(body,'$.assisted')=1
                                    AND json_extract(body,'$.status') IN
                                    ('collecting','generating','pending','awaiting_approval','submitting','needs_review')""",
                                (image.account, image.username)).fetchone():
                    raise StyleConflict('该联系人还有进行中或待核对回复，请先停止并核对')
                conn.execute('DELETE FROM records WHERE kind=? AND account=? AND id GLOB ?',
                             (CONTACT_DRAFT, image.account, key + ':*'))
                conn.execute("""UPDATE records SET body=json_set(body,'$.memory_cleared',json('true'))
                                WHERE kind='auto_reply_attempt' AND account=? AND json_extract(body,'$.session_id')=?
                                AND json_extract(body,'$.protected_draft')=1""", (image.account, image.username))
                conn.execute('DELETE FROM records WHERE kind=? AND id=?', (CONTACT_MEMORY, key))
            else:
                conn.execute('INSERT OR REPLACE INTO records(kind,id,account,body,updated) VALUES(?,?,?,?,?)',
                             (CONTACT_MEMORY, key, image.account, encoded, time.time()))
            checkpoint()

    # Lock/rekey cannot interleave the final epoch check and the SQLite commit.
    with store.lock:
        if not vault.run_if_request_epoch_current(epoch, commit):
            raise CredentialVaultLockedError('应用锁状态已变化，未写入记忆')


def _draft_id(item):
    return digest([item['account'], item['session_id']]) + ':' + item['id']


def seal_draft(storage, item, draft):
    key = _draft_id(item)
    sealed = get_credential_vault().seal_value(draft, scope=f'{CONTACT_DRAFT}:{key}', field='payload',
                                               output_dir=storage.root.parent)
    if not is_sealed_envelope(sealed):
        raise CredentialVaultLockedError('记忆草稿加密失败')
    return CONTACT_DRAFT, key, item['account'], json.dumps({'payload': sealed}), time.time()


def reveal_draft(storage, item):
    key = _draft_id(item)
    body = storage.get(CONTACT_DRAFT, key)
    if body is None:
        return None
    if not is_sealed_envelope(body.get('payload')):
        raise CredentialVaultCorruptError('记忆草稿不是密文')
    return get_credential_vault().unseal_value(body['payload'], scope=f'{CONTACT_DRAFT}:{key}', field='payload',
                                                output_dir=storage.root.parent)


class Transfer(StrictModel):
    version: Literal[1]
    items: list[records.Entry]


def _transfer_key(password, salt):
    return hashlib.pbkdf2_hmac('sha256', password.get_secret_value().encode('utf-8'), salt, 600_000, dklen=32)


def _transfer_scope(scope):
    return 'memory-export:' + digest([scope.account, scope.owner, scope.username])


def export_snapshot(scope, db, password):
    salt = os.urandom(16)
    data = Transfer(version=1, items=[dict(r) for r in db.execute('SELECT * FROM memories ORDER BY id')])
    sealed = seal_envelope(data.model_dump(), key=_transfer_key(password, salt), key_id='memory-export-v1',
                           scope=_transfer_scope(scope), field='items')
    result = json.dumps(dict(salt=salt.hex(), sealed=sealed), separators=(',', ':'))
    if len(result) > MAX_TRANSFER:
        raise ValueError('记忆快照超过导入大小限制')
    return result


def restore_snapshot(scope, db, password, transfer):
    # Do not deserialize a user-supplied SQLite file, even after passphrase authentication.
    try:
        envelope = json.loads(transfer)
        if not isinstance(envelope, dict) or set(envelope) != {'salt', 'sealed'}:
            raise ValueError('snapshot')
        salt = bytes.fromhex(envelope['salt'])
        if len(salt) != 16:
            raise ValueError('salt')
        raw = unseal_envelope(envelope['sealed'], key=_transfer_key(password, salt), expected_key_id='memory-export-v1',
                              scope=_transfer_scope(scope), field='items')
        data = Transfer.model_validate(raw)
    except (TypeError, ValueError, CredentialVaultError, RecursionError):
        raise ValueError('加密快照损坏、口令错误或不属于该联系人') from None
    db.execute('DELETE FROM memories')
    db.execute('UPDATE settings SET observe=0, automatic=0, checked=NULL')
    db.execute('DROP TABLE IF EXISTS vectors')
    db.execute(records.VECTOR_SQL)
    for entry in data.items:
        row = entry.model_dump()
        db.execute('INSERT INTO memories(id,category,label,text,due_at,status,source,quote,source_time,created,updated) '
                   'VALUES(:id,:category,:label,:text,:due_at,:status,:source,:quote,:source_time,:created,:updated)', row)
        records._index(db, row)
