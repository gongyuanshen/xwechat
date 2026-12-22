"""Durable journal for introductions. Never persist a ticket or the conversation itself."""
import time
from typing import Literal

from pydantic import Field, ValidationError

from ..native_send.errors import WeChatBridgeError
from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel

KIND = 'friend_referral'
PENDING = {'confirm_draft', 'waiting', 'icebreaker_draft'}
UNKNOWN = '上次操作结果不明确，请在微信中核对。不会自动重试。'


class ReferralError(WeChatBridgeError):
    code = 'REFERRAL_CONFLICT'
    status_code = 409


class Record(StrictModel):
    id: Nonblank
    account: Nonblank
    owner: Nonblank
    username: Nonblank
    nickname: str
    introducer: str
    request_id: Nonblank
    fingerprint: Nonblank
    proof: Nonblank
    revision: int = Field(ge=0)
    state: Literal['new', 'manual', 'confirm_draft', 'waiting', 'accepting', 'icebreaker_draft',
                   'sending', 'completed', 'reviewed_sent', 'dismissed', 'needs_review', 'skipped']
    draft: str = ''
    detail: str = ''
    asked_at: int | None = None
    updated_at: float = 0
    operation_id: str = ''

    @classmethod
    def create(cls, owner, item, evidence):
        # A second request or a changed fingerprint must not restart an uncertain
        # acceptance or create another icebreaker for the same contact.
        return cls(id=digest([item.account, item.username]), account=item.account, owner=owner,
                   username=item.username, nickname=item.nickname, introducer=evidence.get('introducer', ''),
                   request_id=item.request_id, fingerprint=item.fingerprint, proof=digest(evidence),
                   revision=0, state='new')

    @classmethod
    def read(cls, row):
        try:
            record = cls.model_validate_json(row['body'])
        except ValidationError:
            raise ReferralError('转介绍记录损坏，已停止处理') from None
        if (row['account'] != record.account or row['id'] != record.id or not record.revision
                or record.id != digest([record.account, record.username]) or record.state == 'new'):
            raise ReferralError('转介绍记录与账号或申请人不一致')
        return record

    @property
    def accepted(self):
        return self.state in ('icebreaker_draft', 'completed', 'reviewed_sent', 'skipped') or self.operation_id == 'ref-hello-' + self.id

    @property
    def accept_uncertain(self):
        return self.state == 'needs_review' and not self.accepted and self.operation_id == 'ref-' + self.id

    def public(self):
        data = self.model_dump(include={'id', 'revision', 'username', 'nickname', 'introducer',
                                        'state', 'draft', 'detail', 'updated_at'})
        return dict(data, accepted=self.accepted, can_confirm_accepted=self.accept_uncertain)

    def advance(self, store, state, detail, **changes):
        result = Record.model_validate(self.model_dump() | changes | dict(
            revision=self.revision + 1, updated_at=time.time(), state=state, detail=detail))
        with store.connection() as db:
            if self.account in store.revoked_accounts:
                raise ReferralError('已删除账号的转介绍操作已失效')
            args = result.model_dump_json(), result.updated_at, KIND, self.id, self.account
            if self.revision:
                count = db.execute("UPDATE records SET body=?,updated=? WHERE kind=? AND id=? AND account=? "
                                   "AND json_extract(body,'$.revision')=?", (*args, self.revision)).rowcount
            else:
                count = db.execute("INSERT INTO records(body,updated,kind,id,account) VALUES(?,?,?,?,?) "
                                   "ON CONFLICT(kind,id) DO NOTHING", args).rowcount
            if count != 1:
                raise ReferralError('转介绍状态已变化，请刷新')
        return result


def records(store, account):
    with store.connection() as db:
        return [Record.read(row) for row in db.execute(
            'SELECT id,account,body FROM records WHERE kind=? AND account=? ORDER BY updated DESC', (KIND, account))]


def recover(store):
    with store.connection() as db:
        interrupted = [Record.read(row) for row in db.execute(
            "SELECT id,account,body FROM records WHERE kind=? AND json_extract(body,'$.state') IN ('accepting','sending')",
            (KIND,))]
    for record in interrupted:
        record.advance(store, 'needs_review', UNKNOWN)
