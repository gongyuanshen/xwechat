"""Local application-owned records: download and restore missing live data."""
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from ..access_control import local_only
from ..application_accounts import application_account_name as account_name, application_account_work as account_work
from ..ai.service import get_ai_service
from ..application_backup import ApplicationBackupError, ApplicationBackupConflict, export_backup, restore_backup, apply_backup
from ..credential_vault import CredentialVaultLockedError, get_credential_vault
from ..library_service import LibraryService


router = APIRouter(prefix='/api/data-backup', dependencies=[Depends(local_only)])


class BackupDownload(FileResponse):
    def __init__(self, path, temporary):
        super().__init__(path, filename='xwechat-application-data.zip', media_type='application/zip')
        self.temporary = temporary

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.temporary.cleanup()


def _check_lock_epoch(request: Request, message: str):
    epoch = getattr(request.state, 'app_lock_request_epoch', None)
    if epoch is not None and not get_credential_vault().request_epoch_is_current(epoch):
        raise CredentialVaultLockedError(message)
    return epoch


@router.post('/export')
def export(request: Request, account: str = Query(min_length=1, pattern=r'\S')):
    _check_lock_epoch(request, '应用锁状态已变化，请解锁后重新导出备份')
    owner = account_name(account)
    temporary = TemporaryDirectory(prefix='xwechat-data-backup-')
    try:
        destination = Path(temporary.name) / 'application-data.zip'
        # A synchronous route retains its worker and lease until copying ends.
        # The completed ZIP is independent of the account while downloading.
        with account_work(owner):
            export_backup(LibraryService(get_ai_service(), account_name), owner, destination)
        _check_lock_epoch(request, '应用锁状态已变化，请解锁后重新导出备份')
        return BackupDownload(destination, temporary)
    except BaseException as error:
        temporary.cleanup()
        if isinstance(error, ApplicationBackupError):
            raise HTTPException(422, f'资料备份校验失败：{error}') from error
        if isinstance(error, OSError):
            raise HTTPException(500, f'资料备份读写失败：{error}') from error
        raise


@router.post('/restore')
def restore(request: Request, file: UploadFile):
    epoch = _check_lock_epoch(request, '应用锁状态已变化，请解锁后重试恢复')
    commit_guard = (
        (lambda commit: get_credential_vault().run_if_request_epoch_current(epoch, commit))
        if epoch is not None else None
    )
    restored = None
    try:
        # The staging copy is an internal verification step. Only committed live
        # records make this operation a restore from the user's perspective.
        with TemporaryDirectory(prefix='xwechat-data-restore-') as temporary:
            destination = Path(temporary) / 'verified'
            verified = restore_backup(file.file, destination)
            _check_lock_epoch(request, '应用锁状态已变化，请解锁后重试恢复')
            with account_work(verified['account']):
                restored = apply_backup(
                    LibraryService(get_ai_service(), account_name),
                    destination,
                    commit_guard=commit_guard,
                )
        return restored
    except ApplicationBackupConflict as error:
        raise HTTPException(409, f'资料恢复冲突，未写入：{error}') from error
    except ApplicationBackupError as error:
        raise HTTPException(422, f'资料恢复校验失败：{error}') from error
    except OSError as error:
        if restored is not None:
            raise HTTPException(500, {'code': 'restore_cleanup_failed', 'restored': restored,
                'message': f'资料已恢复，但临时校验文件清理失败：{error}'}) from error
        raise HTTPException(500, f'资料恢复读写失败：{error}') from error
