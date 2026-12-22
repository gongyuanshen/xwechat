"""Local strategy registry and a non-persisting, human-reviewed document import."""
from hashlib import sha256
import hmac
from pathlib import Path
import secrets
import sqlite3
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import Field

from .ai import local_only
from ..ai import knowledge_packs as packs
from ..ai.insight_schemas import Nonblank, StrictModel
from ..ai.service import get_ai_service
from ..application_accounts import application_account_name, application_account_work
from ..attachment_service import document_text, safe_filename
from ..credential_vault import get_credential_vault
from ..library_service import LibraryService

router = APIRouter(prefix='/api/ai/knowledge', dependencies=[Depends(local_only)])
MAX_UPLOAD = 10 * 1024 * 1024
# Preview proof expires on restart or lock, without persisting the document or a preview queue.
_PREVIEW_KEY = secrets.token_bytes(32)


class _Edit(StrictModel):
    account: Nonblank
    revision: int = Field(ge=0)


class Toggle(_Edit, packs.Toggle):
    """A pack or card change against a specific registry revision."""


class Rollback(_Edit, packs.Rollback):
    """Restore a previous state without reusing its revision."""


class Import(_Edit):
    source: packs.Source
    receipt: str = Field(pattern=r'^[a-f0-9]{64}$')
    confirmed: bool
    card: packs.Card


def _account(account):
    if application_account_name(account) != account:
        raise HTTPException(409, '资料账号已变化，请重新选择')
    return account


def _registry(request, account, revision=None, event=None, *, options_only=False):
    library = LibraryService(get_ai_service(), _account)
    try:
        with application_account_work(account), library.transaction(account) as (db, owner):
            result = packs.snapshot(db, owner, revision, event, options_only=options_only)
            if event is not None:
                epoch = request.state.app_lock_request_epoch
                if not get_credential_vault().run_if_request_epoch_current(epoch, db.commit):
                    raise HTTPException(423, '应用锁状态已变化，未修改知识包')
            return result
    except packs.InvalidRegistry as exc:
        raise HTTPException(500, str(exc)) from exc
    except packs.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(500, '知识包数据库读写失败') from exc


@router.get('')
def registry(request: Request, account: str):
    return _registry(request, account)


@router.get('/options')
def options(request: Request, account: str):
    return _registry(request, account, options_only=True)


@router.post('/change')
def change(request: Request, body: Annotated[Toggle | Rollback, Body(discriminator='action')]):
    event = (packs.Rollback(action=body.action, target=body.target) if isinstance(body, Rollback)
             else packs.Toggle(action=body.action, id=body.id))
    return _registry(request, body.account, body.revision, event)


def _receipt(epoch, account, source):
    data = f'{epoch}:{account}:{source.model_dump_json()}'.encode()
    return hmac.new(_PREVIEW_KEY, data, sha256).hexdigest()


def _preview(account, filename, data, epoch):
    with application_account_work(account):
        _account(account)
        result = document_text(data, Path(filename).suffix.lower(), max_characters=200_000)
        if not result['text'] or '\x00' in result['text']:
            raise HTTPException(422, '未提取到可校对的正文，请检查文件；图片和扫描件不做 OCR')
        source = packs.Source(filename=filename, file_hash=result['file_hash'])
        return dict(account=account, source=source, text=result['text'], skipped_images=result['skipped_images'],
                    receipt=_receipt(epoch, account, source))


@router.post('/preview')
async def preview(request: Request, account: str, x_document_name: Annotated[str, Header(max_length=2160)]):
    # No path or multipart spool file: the bounded request body is parsed only in memory.
    try:
        filename = unquote(x_document_name, errors='strict')
    except UnicodeError as exc:
        raise HTTPException(422, '文件名编码无效') from exc
    if filename != safe_filename(filename) or Path(filename).suffix.lower() not in {'.pdf', '.docx', '.txt'}:
        raise HTTPException(422, '仅支持 PDF、DOCX 和 TXT，请使用不含路径的文件名（最多 180 字）')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, '单个知识包文档不能超过 10 MiB')
        data.extend(chunk)
    if not data:
        raise HTTPException(422, '文档不能为空')
    return await run_in_threadpool(_preview, account, filename, bytes(data), request.state.app_lock_request_epoch)


@router.post('/import')
def import_card(request: Request, body: Import):
    if not body.confirmed:
        raise HTTPException(422, '请先逐项核对策略卡并确认入库')
    expected = _receipt(request.state.app_lock_request_epoch, body.account, body.source)
    if not hmac.compare_digest(expected, body.receipt):
        raise HTTPException(409, '文档来源或解锁会话已变化，请重新预览')
    event = packs.Imported(action='import', card=body.card, source=body.source)
    return _registry(request, body.account, body.revision, event)
