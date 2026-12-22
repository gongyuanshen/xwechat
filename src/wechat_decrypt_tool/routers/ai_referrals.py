"""Only explicit local controls may arm referrals or release one versioned draft."""
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, model_validator

from .ai import account_name, local_only
from .auto_reply import ConfirmedInput, Name, StartInput, StopInput
from ..ai.providers import ProviderFailure
from ..ai.referral_policy import Sample
from ..ai.referrals import Policy, get_referral_service
from ..ai.reply_style import StyleConflict
from ..application_accounts import application_account_work
from ..wechat_ui_bridge import WeChatWindowBinding

router = APIRouter(prefix='/api/ai/referrals', dependencies=[Depends(local_only)])


class Start(StartInput, Policy):
    pass


class Save(StopInput):
    revision: int = Field(strict=True, ge=0)
    policy: Policy


class Trial(StopInput):
    policy: Policy
    sample: Sample


class Selection(StopInput):
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    revision: int = Field(strict=True, gt=0)


class Reception(Selection, ConfirmedInput):
    username: Name


class Decision(Selection):
    action: Literal['approve', 'dismiss', 'edit', 'skip', 'receipt', 'confirm_accepted']
    greeting: str | None = Field(None, max_length=2000)

    @model_validator(mode='after')
    def check_greeting(self):
        if self.action == 'edit':
            if not self.greeting or not self.greeting.strip() or '\x00' in self.greeting:
                raise ValueError('首次问候不能为空或包含空字符')
        elif self.greeting is not None:
            raise ValueError('只能单独编辑首次问候，请先保存再批准')
        return self


@contextmanager
def service(account):
    with application_account_work(account):
        if account_name(account) != account:
            raise HTTPException(409, '转介绍账号已变化，请重新选择')
        try:
            yield get_referral_service()
        except (ProviderFailure, StyleConflict) as exc:
            raise HTTPException(409, str(exc)) from exc


@router.get('')
async def status(account: Name):
    with service(account) as coordinator:
        return coordinator.status(account)


@router.post('/start')
async def start(request: Request, body: Start):
    with service(body.account) as coordinator:
        policy = Policy(mode=body.mode, introducers=body.introducers, profile=body.profile)
        return await coordinator.start(body.account, policy, WeChatWindowBinding(**body.binding.model_dump()),
                                       request.state.app_lock_request_epoch)


@router.post('/save')
async def save(body: Save):
    with service(body.account) as coordinator:
        return coordinator.save(body.account, body.revision, body.policy)


@router.post('/trial')
async def trial(body: Trial):
    with service(body.account) as coordinator:
        try:
            return body.sample.evaluate(body.account, body.policy, int(coordinator.clock()))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post('/stop')
async def stop(body: StopInput):
    with service(body.account) as coordinator:
        await coordinator.stop(body.account)
        return coordinator.status(body.account)


@router.post('/decision')
async def decision(request: Request, body: Decision):
    with service(body.account) as coordinator:
        return await coordinator.decide(body.account, body.id, body.revision, body.action,
                                        request.state.app_lock_request_epoch, body.greeting)


@router.post('/reception')
async def reception(request: Request, body: Reception):
    with service(body.account) as coordinator:
        return await coordinator.reception(body.account, body.id, body.revision, body.username,
                                           request.state.app_lock_request_epoch)
