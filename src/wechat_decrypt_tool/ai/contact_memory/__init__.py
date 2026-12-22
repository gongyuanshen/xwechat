"""Local contact memory commands. The same scoped store serves the drawer and reply engine."""
import logging
import time
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator

from ...account_workers import account_to_thread
from ...credential_vault import CONTACT_MEMORY, CredentialVaultLockedError, get_credential_vault
from ...snapshot_registry import account_work, resolve_account_database_dir, snapshot_read_scope
from .. import reply_style as style
from ..diagnostics import event
from ..insight_schemas import Nonblank, StrictModel
from . import records, store


class Simple(StrictModel):
    action: Literal['state', 'health', 'extract', 'repair', 'snapshot', 'rollback', 'clear']


class Configure(StrictModel):
    action: Literal['configure']
    observe: bool
    automatic: bool


class Add(StrictModel):
    action: Literal['add']
    entry: records.Statement


class Edit(StrictModel):
    action: Literal['edit']
    id: int = Field(gt=0, le=2**63-1)
    entry: records.Statement


class Review(StrictModel):
    action: Literal['approve', 'reject']
    id: int = Field(gt=0, le=2**63-1)


class Search(StrictModel):
    action: Literal['search']
    query: Nonblank = Field(max_length=500)


class Export(StrictModel):
    action: Literal['export']
    password: SecretStr = Field(min_length=8, max_length=256)

    @field_validator('password')
    @classmethod
    def password_not_blank(cls, value):
        if not value.get_secret_value().strip():
            raise ValueError('快照口令不能为空')
        return value


class Restore(Export):
    action: Literal['restore']
    snapshot: Nonblank = Field(max_length=store.MAX_TRANSFER)


class Request(style.StyleScope):
    revision: str = Field(pattern=r'^([a-f0-9]{32})?$')
    command: Annotated[Simple | Configure | Add | Edit | Review | Search | Export | Restore, Field(discriminator='action')]


def _state(db, now):
    options = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
    if not options or options['observe'] not in (0, 1) or options['automatic'] not in (0, 1):
        raise ValueError('联系人记忆设置损坏')
    items = [records.Entry.model_validate(dict(row)).model_dump()
             for row in db.execute("SELECT * FROM memories ORDER BY status='pending' DESC, updated DESC, id DESC")]
    history = [dict(row) for row in db.execute('SELECT * FROM history ORDER BY id DESC LIMIT 40')]
    return dict(observe=bool(options['observe']), automatic=bool(options['automatic']), checked=options['checked'],
                items=items, history=history, health=records.health(db, now))


def _read(service, scope, checkpoint):
    return style.read_window(service.reader, scope.account, scope.username, scope.owner, checkpoint)


def execute(root, body, service, checkpoint):
    image, epoch, previous = store.load(service.store, body)
    command = body.command
    action = command.action
    if action != 'state' and body.revision != image.revision:
        raise style.StyleConflict('记忆已更新，请重新读取')
    style.verify_scope(root, body, checkpoint)
    if not previous and action not in ('state', 'health', 'add', 'extract', 'configure', 'restore', 'search'):
        raise ValueError('该联系人暂无已保存记忆')
    if action == 'clear':
        store.save(service.store, image, epoch, previous, checkpoint, clear=True)
        return dict(revision='', cleared=True)
    if action == 'rollback':
        if image.rollback is None:
            raise ValueError('没有可用的回滚点')
        image.database, image.rollback = image.rollback, image.database
    now = int(time.time())
    extra = {}
    with store.database(image.database) as db:
        write = action not in ('state', 'search', 'export')
        if action in ('repair', 'snapshot', 'restore'):
            image.rollback = image.database
        if action == 'add':
            records.add(db, command.entry, now)
        elif action in ('approve', 'reject', 'edit'):
            records.change(db, command, now)
        elif action == 'configure':
            db.execute('UPDATE settings SET observe=?,automatic=?', (command.observe, command.automatic))
            records.history(db, 'configure', now)
        elif action == 'extract':
            messages, extra['has_more'] = _read(service, body, checkpoint)
            extra['added'] = records.extract(db, messages, body.username, now)
            write = extra['added'] > 0
        elif action == 'search':
            extra['hits'] = records.search(db, command.query, now)
        elif action == 'repair':
            records.repair(db, records.health(db, now), now)
        elif action in ('snapshot', 'rollback'):
            if action == 'rollback':
                # A historical snapshot cannot grant permission to resume automatic writes.
                db.execute('UPDATE settings SET observe=0,automatic=0')
            records.history(db, action, now)
        elif action == 'health':
            write = bool(previous)
            if write:
                records.history(db, 'health', now)
        elif action == 'export':
            extra['snapshot'] = store.export_snapshot(body, db, command.password)
        elif action == 'restore':
            store.restore_snapshot(body, db, command.password, command.snapshot)
            records.history(db, 'restore', now)
        if action in ('health', 'repair'):
            db.execute('UPDATE settings SET checked=?', (now,))
        result = _state(db, now)
        if write:
            image.database = store.serialize(db)
            store.save(service.store, image, epoch, previous, checkpoint)
    checkpoint()
    return result | extra | dict(revision=image.revision, can_rollback=image.rollback is not None)


async def handle(root, body, service, cancelled, checkpoint):
    return await account_to_thread(root, execute, root, body, service, checkpoint)


def recall(storage, scope, query, checkpoint):
    image, epoch, _ = store.load(storage, scope)
    with store.database(image.database) as db:
        hits = records.search(db, query, int(time.time()))
    checkpoint()
    if not get_credential_vault().request_epoch_is_current(epoch):
        raise CredentialVaultLockedError('应用已重新锁定，已中止记忆检索')
    return hits, epoch, image.revision


def verify_version(storage, scope, epoch, revision):
    image, current, _ = store.load(storage, scope)
    if current != epoch or image.revision != revision:
        raise style.StyleConflict('应用锁或联系人记忆已变化，草稿已失效')


def maintain(storage):
    """Run on the existing six-hour store maintenance loop. No inference, network or automatic repair."""
    from ...chat_helpers import _resolve_account_dir
    from ...routers.chat_contacts import _session_detail_snapshot_generation
    from ..messages import iter_message_pages
    vault = get_credential_vault()
    status = vault.get_status(storage.root.parent)
    if not status['enabled'] or status['locked']:
        return
    epoch = store.access(storage)

    def checkpoint():
        if not vault.request_epoch_is_current(epoch):
            raise CredentialVaultLockedError('记忆体检期间应用锁状态已变化')

    with storage.connection() as conn:
        keys = conn.execute('SELECT id,account FROM records WHERE kind=?', (CONTACT_MEMORY,)).fetchall()
    for key, account in keys:
        try:
            checkpoint()
            with storage.connection() as conn:
                row = conn.execute('SELECT body FROM records WHERE kind=? AND id=? AND account=?',
                                   (CONTACT_MEMORY, key, account)).fetchone()
            if not row:
                continue  # The user cleared this contact since enumeration.
            image = store.decode(storage, key, account, row['body'])
            now = int(time.time())
            with store.database(image.database) as db:
                if db.execute('SELECT observe FROM settings').fetchone()[0]:
                    root = _resolve_account_dir(account)
                    with account_work(root), snapshot_read_scope():
                        scope = style.StyleScope(account=account, owner=image.owner, username=image.username,
                            snapshotGeneration=_session_detail_snapshot_generation(root, resolve_account_database_dir(root)))
                        style.verify_scope(root, scope, checkpoint)
                        messages, _ = style.read_window(iter_message_pages, account, scope.username, scope.owner, checkpoint)
                        records.extract(db, messages, image.username, now)
                report = records.health(db, now)
                db.execute('UPDATE settings SET checked=?', (now,))
                records.history(db, 'issues' if any(report.values()) else 'health', now)
                image.database = store.serialize(db)
                store.save(storage, image, epoch, row['body'], checkpoint)
        except CredentialVaultLockedError:
            return
        except Exception as exc:
            event('memory.maintenance.failed', level=logging.ERROR, account=account, error=exc)
