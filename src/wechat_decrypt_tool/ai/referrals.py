"""One explicitly armed account; an independent model may narrow, never expand, the rule."""
import asyncio
from contextvars import Context
from dataclasses import dataclass, field
import logging
import time
from typing import Literal
import uuid

from pydantic import Field, ValidationError, model_validator

from ..credential_vault import get_credential_vault
from ..native_send.errors import NativeValidationError, WeChatBridgeError
from ..native_send.models import (FriendAcceptReceipt, FriendVerificationItem, compute_native_content_sha256, is_valid_identifier,
                                  is_valid_sha256, validate_friend_remark, validate_friend_labels)
from ..wechat_ui_bridge import ControlledTextReceipt, WeChatWindowBinding
from . import referral_policy
from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel
from .referral_records import PENDING, UNKNOWN, Record, ReferralError, records, recover
from . import model_access
from .reply_context import ProfileRef

logger = logging.getLogger(__name__)
POLL_SECONDS = 30
RULES = 'referral_policy'
REMARK_PREFIX = '转介绍 · '


class Policy(StrictModel):
    mode: Literal['always', 'agent']
    introducers: list[Nonblank] = Field(min_length=1, max_length=8)
    profile: ProfileRef | None

    @model_validator(mode='after')
    def verify(self):
        if self.mode != 'agent' and self.profile:
            raise ValueError('仅模型判断模式可以选择判断服务')
        if (len(set(self.introducers)) != len(self.introducers) or any(
                not is_valid_identifier(n) or not referral_policy.private_peer(n)
                for n in self.introducers)):
            raise ValueError('请选择不重复的私聊好友作为介绍人')
        for n in self.introducers:
            try:
                validate_friend_remark(REMARK_PREFIX + n)
            except NativeValidationError as exc:
                raise ValueError(exc.detail) from None
        return self


class SavedPolicy(StrictModel):
    id: Nonblank
    account: Nonblank
    revision: int = Field(gt=0)
    policy: Policy


@dataclass
class Run:
    account: str
    policy: Policy
    binding: WeChatWindowBinding
    epoch: int
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stopped: asyncio.Event = field(default_factory=asyncio.Event)
    source: dict | None = None
    watcher: asyncio.Task | None = None
    accepting: bool = False

    @property
    def owner(self):
        return self.binding.native_account_id


class ReferralService:
    def __init__(self, ai, friends, sender, source, contact_check, *, clock=time.time):
        self.store, self.models = ai.store, ai.models
        self.friends, self.sender, self.source = friends, sender, source
        self.contact_check, self.clock = contact_check, clock
        self.run = None
        self.errors = {}
        self.lock = asyncio.Lock()
        recover(self.store)

    def _guard(self, run):
        if self.run is not run or run.stopped.is_set() or run.account in self.store.revoked_accounts:
            raise ReferralError('本次转介绍已停止或账号已移除')
        if not get_credential_vault().request_epoch_is_current(run.epoch):
            raise ReferralError('应用锁状态已变化，请重新确认转介绍', status_code=423)

    def saved(self, account):
        with self.store.connection() as db:
            rows = db.execute('SELECT id,account,body FROM records WHERE kind=? AND (id=? OR account=?)',
                              (RULES, account, account)).fetchall()
        if not rows:
            return None
        try:
            saved = SavedPolicy.model_validate_json(rows[0]['body'])
        except ValidationError:
            raise ReferralError('保存的转介绍规则损坏，请核对配置') from None
        if len(rows) != 1 or not rows[0]['id'] == rows[0]['account'] == saved.id == saved.account == account:
            raise ReferralError('转介绍规则与当前账号不一致')
        return saved

    def save(self, account, revision, policy):
        with self.store.transaction():
            if self.run and self.run.account == account:
                raise ReferralError('请先停止转介绍再保存规则')
            if account in self.store.revoked_accounts or account in policy.introducers:
                raise ReferralError('账号已移除或介绍人包含本人')
            previous = self.saved(account)
            if (previous.revision if previous else 0) != revision:
                raise ReferralError('转介绍规则已变化，请刷新核对')
            saved = SavedPolicy(id=account, account=account, revision=revision + 1, policy=policy)
            self.store.put(RULES, saved.model_dump())
        return self.status(account)

    def status(self, account):
        run = self.run
        active = run and run.account == account and run.watcher and not run.stopped.is_set()
        policy = run.policy.model_dump() if active else dict(mode='off', introducers=[], profile=None)
        error = self.errors.get(account)
        if run and run.account != account:
            error = '其他账号正在协调转介绍，请先在原账号停止。'
        saved = self.saved(account)
        return dict(account=account, running=bool(active), error=error, **policy,
                    saved=saved.model_dump(exclude={'id'}) if saved else None,
                    items=[row.public() for row in records(self.store, account)])

    async def _verify(self, run):
        self._guard(run)
        await asyncio.to_thread(self.sender.validate_window_binding, run.binding, account=run.account)
        if run.source:
            await self.source.verify(run.account, run.source)
        self._guard(run)

    async def _conversations(self, run):
        current, chats = await self.source.introductions(run.account, run.owner, run.policy.introducers,
                                                        int(self.clock()) - referral_policy.WINDOW, run.source)
        for name in run.policy.introducers:
            if not await asyncio.to_thread(self.contact_check, run.account, name):
                raise ReferralError('介绍人好友关系无法确认，请重新选择')
        self._guard(run)
        run.source = current
        return chats

    async def start(self, account, policy, binding, epoch):
        from ..application_accounts import create_application_account_task
        self.saved(account)
        if self.run:
            raise ReferralError('请先停止正在运行的转介绍')
        if not binding.native_account_id or binding.native_account_id in policy.introducers:
            raise ReferralError('请核对本人原生账号，不能把本人选为介绍人')
        run = self.run = Run(account, policy, binding, epoch)
        try:
            async with self.lock:
                self._guard(run)
                if binding not in await asyncio.to_thread(self.sender.list_send_windows, account):
                    raise ReferralError('微信进程或绑定已变化，请重新选择')
                await self._verify(run)
                if policy.mode == 'agent':
                    self._profile(run)
                await self.source.start(account)
                await self._conversations(run)
                self.errors.pop(account, None)
                # Hold the ordinary deletion lease without retaining the HTTP snapshot pin.
                run.watcher = Context().run(create_application_account_task, account, self._watch, run)
        except BaseException:
            if self.run is run:
                self.run = None
            raise
        return self.status(account)

    async def stop(self, account=None):
        run = self.run
        if not run:
            return
        if account and run.account != account:
            raise ReferralError('不能停止其他账号的转介绍')
        run.stopped.set()
        if run.watcher:
            # Do not interrupt an acceptance already entrusted to the native service.
            if not run.accepting:
                run.watcher.cancel()
            try:
                await run.watcher
            except asyncio.CancelledError:
                if not run.watcher.cancelled():
                    raise
        async with self.lock:
            if self.run is run:
                self.run = None

    async def _watch(self, run):
        try:
            while not run.stopped.is_set():
                async with self.lock:
                    await self.scan(run)
                try:
                    await asyncio.wait_for(run.stopped.wait(), POLL_SECONDS)
                except TimeoutError:
                    continue
        except Exception as exc:
            if not run.stopped.is_set():
                # The model prompt and applicant text must never enter logs or error objects.
                logger.error('Referral observation stopped (%s)', type(exc).__name__)
                self.errors[run.account] = (exc.detail if isinstance(exc, WeChatBridgeError)
                                            else f'转介绍已停止（{type(exc).__name__}），请检查来源和判断服务')
        finally:
            if self.run is run and not run.stopped.is_set():
                self.run = None

    async def _pending(self, run):
        rows = await asyncio.to_thread(self.friends.list_pending, run.account)
        self._guard(run)
        pending = {}
        for item in rows:
            if (not isinstance(item, FriendVerificationItem) or item.account != run.account
                    or not is_valid_identifier(item.username) or not is_valid_sha256(item.fingerprint)
                    or not item.request_id or item.status != 'pending' or item.expired or item.is_friend):
                raise ReferralError('好友申请身份、状态或来源不一致')
            if item.username == run.owner or item.username in run.policy.introducers:
                continue
            pending.setdefault(item.username, []).append(item)
        return pending

    async def scan(self, run):
        await self._verify(run)
        pending = await self._pending(run)
        saved = {r.username: r for r in records(self.store, run.account)}
        for entry in saved.values():
            if entry.state in ('confirm_draft', 'waiting') and entry.username not in pending:
                entry.advance(self.store, 'manual', '申请已不在待处理列表，请人工核对', draft='')
        candidates = [name for name in pending if name not in saved or saved[name].state == 'waiting']
        if not candidates:
            return
        chats = await self._conversations(run)
        for name in candidates:
            self._guard(run)
            item, *duplicates = pending[name]
            evidence = referral_policy.match(item, chats, int(self.clock()))
            record = saved.get(name)
            if record:
                if record.introducer not in run.policy.introducers:
                    continue
                if not self._matches(run, record, item, evidence) or duplicates:
                    record.advance(self.store, 'manual', '申请或介绍依据已变化，请手动处理', draft='')
                    continue
                answer = referral_policy.confirmation(item, chats[record.introducer], record.asked_at,
                                                      introducer=record.introducer)
                if answer == 'no':
                    record.advance(self.store, 'manual', '介绍人未确认该身份，请手动处理')
                    continue
                if answer == 'pending':
                    continue
            else:
                if not evidence:
                    continue
                record = Record.create(run.owner, item, evidence)
                if duplicates or evidence['state'] == 'conflict':
                    record.advance(self.store, 'manual', '有多条申请或多位介绍人，无法唯一核对')
                    continue
                if evidence['state'] == 'contradiction':
                    record.advance(self.store, 'manual', '申请说明与介绍信息矛盾，请手动核对')
                    continue
                if evidence['state'] == 'ambiguous':
                    question = (f'想跟你核对一下：微信号 {name} 是你介绍来加我的人吗？'
                                f'如果是，请回复「确认是 {name}」；如果不是，请回复「不是」。')
                    record.advance(self.store, 'confirm_draft', '需要介绍人明确确认完整微信号', draft=question)
                    continue
            await self._consider(run, record, item, evidence, chats[record.introducer])

    @staticmethod
    def _matches(run, record, item, evidence):
        return (record.owner == run.owner and record.fingerprint == item.fingerprint
                and record.request_id == item.request_id and record.proof == digest(evidence))

    async def _recheck(self, run, record):
        await self._verify(run)
        chats = await self._conversations(run)
        items = (await self._pending(run)).get(record.username, [])
        if len(items) != 1:
            raise ReferralError('待处理申请已变化或重复')
        item = items[0]
        evidence = referral_policy.match(item, chats, int(self.clock()))
        if not self._matches(run, record, item, evidence):
            raise ReferralError('申请或介绍依据已变化')
        messages = chats[record.introducer]
        if record.state == 'waiting' and referral_policy.confirmation(
                item, messages, record.asked_at, introducer=record.introducer) != 'yes':
            raise ReferralError('确认回复已变化')
        return messages

    def _profile(self, run):
        ref = run.policy.profile
        return model_access.target(self.models, run.account, 'referral', source='incoming',
                                   explicit=ref.choice(self.store) if ref else None)

    async def _consider(self, run, record, item, evidence, messages):
        profile = self._profile(run) if run.policy.mode == 'agent' else None
        if profile:
            approved = await referral_policy.assess(self.models, profile, item, evidence, messages,
                                                     checkpoint=lambda: self._guard(run))
            self._guard(run)
            if not approved:
                record.advance(self.store, 'manual', '判断服务未确认，请手动处理')
                return
        # Re-read both the request and the linked messages after any model latency.
        latest = await self._recheck(run, record)
        if profile:
            model_access.check(self.store, profile, run.account)
            if latest != messages:
                record.advance(self.store, 'manual', '判断期间对话发生了变化，请重新核对')
                return
        self._guard(run)
        remark = validate_friend_remark(REMARK_PREFIX + record.introducer)
        labels = validate_friend_labels(['转介绍'])
        op = 'ref-' + record.id
        claimed = record.advance(self.store, 'accepting', '正在处理好友申请', operation_id=op)
        run.accepting = True
        try:
            receipt = await self.friends.accept(
                account=run.account, request_id=item.request_id, fingerprint=item.fingerprint,
                operation_id=op, remark=remark, labels=labels, expected_native_account_id=run.owner,
                expected_db_storage_path=run.source['source_dir'])
        except BaseException:
            claimed.advance(self.store, 'needs_review', UNKNOWN)
            raise
        finally:
            run.accepting = False
        if (not isinstance(receipt, FriendAcceptReceipt) or receipt.account != run.account
                or receipt.username != item.username or receipt.operation_id != op
                or receipt.request_id != item.request_id or receipt.needs_review or receipt.state == 'outcome_unknown'):
            claimed.advance(self.store, 'needs_review', UNKNOWN)
        elif receipt.state == 'not_attempted':
            claimed.advance(self.store, 'manual', '申请未执行，请手动处理')
        elif receipt.state in ('server_accepted', 'confirmed_contact') and not receipt.error_code:
            claimed.advance(self.store, 'icebreaker_draft', '好友申请已受理，首次问候须单独批准',
                            draft='你好，很高兴认识你！方便说说想聊的事吗？')
        else:
            claimed.advance(self.store, 'needs_review', UNKNOWN)

    def _receipt(self, row):
        entry = self.sender.service.ledger.get_message_by_intent(row.account, row.operation_id)
        if (not entry or entry.account != row.account or entry.intent_id != row.operation_id
                or entry.recipient != row.username or entry.content_sha256 != compute_native_content_sha256(row.draft)):
            raise ReferralError('未查到与原账号、好友、正文和请求一致的问候回执，请在微信中核对')
        if (entry.status in ('server_accepted', 'local_outgoing_observed') and entry.attempted
                and entry.confirmation == entry.status and not entry.error_code and not entry.needs_review):
            row.advance(self.store, 'completed', '已核对原回执，首次问候已发出', draft='')
        elif entry.status == 'reviewed_sent':
            row.advance(self.store, 'reviewed_sent', '原问候回执显示人工已核对发出，不会重试', draft='')
        elif entry.status in ('reviewed_not_sent', 'not_attempted', 'rejected'):
            detail = {'reviewed_not_sent': '人工已核对未发出',
                      'not_attempted': '未提交', 'rejected': '发送被拒绝'}[entry.status]
            row.advance(self.store, 'dismissed', f'原问候回执显示{detail}，不会重试', draft='')
        else:
            raise ReferralError('原问候回执仍未确认，请在微信中核对。不会重试')

    async def reception(self, account, id, revision, username, epoch):
        async with self.lock:
            row = next((r for r in records(self.store, account) if r.id == id), None)
            if (not row or row.revision != revision or row.username != username or not row.accepted
                    or not await asyncio.to_thread(self.contact_check, account, username)):
                raise ReferralError('转介绍记录已变化或无法确认好友关系，请重新核对')
            if not get_credential_vault().request_epoch_is_current(epoch):
                raise ReferralError('应用锁状态已变化，请重新核对', status_code=423)
            return dict(account=account, id=id, revision=revision, username=username)

    async def decide(self, account, id, revision, action, epoch, greeting=None):
        async with self.lock:
            row = next((r for r in records(self.store, account) if r.id == id), None)
            if row is None or row.revision != revision or row.state not in PENDING | {'needs_review'}:
                raise ReferralError('该记录已失效或处理过，请重新读取')
            if not get_credential_vault().request_epoch_is_current(epoch):
                raise ReferralError('应用锁状态已变化，请重新核对', status_code=423)
            if action == 'edit' and row.state == 'icebreaker_draft':
                row.advance(self.store, row.state, '已保存首次问候，等待单独批准', draft=greeting)
            elif action == 'skip' and row.state == 'icebreaker_draft':
                row.advance(self.store, 'skipped', '已跳过首次问候，未发送消息', draft='')
            elif action == 'receipt' and row.state == 'needs_review' and row.accepted:
                self._receipt(row)
            elif action == 'confirm_accepted' and row.accept_uncertain:
                if not await asyncio.to_thread(self.contact_check, account, row.username):
                    raise ReferralError('尚未确认该好友关系，请先在微信中核对并刷新本地数据')
                row.advance(self.store, 'skipped', '已人工确认好友申请已通过，未发送首次问候，可设置自动接待', draft='')
            elif action == 'dismiss' and row.state != 'icebreaker_draft':
                reason = '已人工核对，不再重试' if row.state == 'needs_review' else '已放弃本次转介绍'
                row.advance(self.store, 'dismissed', reason, draft='')
            else:
                run = self.run
                if (action != 'approve' or row.state not in ('confirm_draft', 'icebreaker_draft')
                        or not run or account != run.account or run.owner != row.owner
                        or row.introducer not in run.policy.introducers or epoch != run.epoch):
                    raise ReferralError('当前账号或介绍人范围不允许批准该操作')
                await self._send(run, row)
        return self.status(account)

    async def _send(self, run, row):
        asking = row.state == 'confirm_draft'
        target = row.introducer if asking else row.username
        intent = ('ref-ask-' if asking else 'ref-hello-') + row.id
        claimed = None

        async def check():
            if asking:
                await self._recheck(run, row)
            else:
                await self._verify(run)
                if not await asyncio.to_thread(self.contact_check, run.account, target):
                    raise ReferralError('尚未确认新增好友关系，未发送问候')
            self._guard(run)

        def verify():
            self._guard(run)
            self.source.verify_binding(run.account, run.source)

        def claim():
            nonlocal claimed
            verify()
            claimed = row.advance(self.store, 'sending', '正在提交已批准的消息', operation_id=intent)

        await self._verify(run)
        try:
            receipt = await self.sender.send_controlled_text(
                account=run.account, session_id=target, target_name=target, content=row.draft, run_id=run.id,
                binding=run.binding, intent_id=intent, verify_before_submit=verify,
                persist_submission=claim, check_before_send=check)
        except BaseException as exc:
            if claimed or getattr(exc, 'needs_review', False):
                (claimed or row).advance(self.store, 'needs_review', UNKNOWN, operation_id=intent)
            raise
        if (not claimed or not isinstance(receipt, ControlledTextReceipt) or receipt.account != run.account
                or receipt.run_id != run.id or receipt.session_id != target or receipt.interrupted is not False
                or not is_valid_identifier(receipt.operation_id)
                or receipt.status not in ('server_accepted', 'local_outgoing_observed')
                or not isinstance(receipt.evidence, dict) or receipt.evidence.get('status') != receipt.status
                or receipt.evidence.get('needs_review') or receipt.evidence.get('error_code')
                or not isinstance(receipt.segments, list) or len(receipt.segments) != 1
                or not isinstance(receipt.segments[0], dict)
                or receipt.segments[0].get('operation_id') != receipt.operation_id
                or receipt.segments[0].get('confirmation') != receipt.status):
            (claimed or row).advance(self.store, 'needs_review', UNKNOWN, operation_id=intent)
        elif asking:
            claimed.advance(self.store, 'waiting', '已发出核实请求，等待介绍人明确确认完整微信号',
                            draft='', asked_at=int(self.clock()))
        else:
            claimed.advance(self.store, 'completed', '已发出首次问候，不再自动跟进', draft='')


_service = None


def get_referral_service():
    global _service
    if _service is None:
        from ..native_send.friend_service import get_native_friend_service, is_confirmed_contact
        from ..routers.chat_send import get_wechat_bridge
        from .auto_reply_source import AutoReplySource
        from .service import get_ai_service
        _service = ReferralService(get_ai_service(), get_native_friend_service(), get_wechat_bridge(),
                                   AutoReplySource(), is_confirmed_contact)
    return _service
