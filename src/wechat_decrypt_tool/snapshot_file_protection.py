"""Read-only Windows snapshot handles and protection for database aliases."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import errno
import os
from pathlib import Path
import shutil
import stat


def readonly_snapshot_file(info: os.stat_result) -> bool:
    return os.name == 'nt' and bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)


def _readonly_fd(path: str, _flags: int) -> int:
    import msvcrt
    import pywintypes
    import win32con
    import win32file

    # The CRT open collapses Windows sharing violations and access denial into EACCES.
    try:
        handle = win32file.CreateFile(str(path), win32con.GENERIC_READ,
                                     win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                                     None, win32con.OPEN_EXISTING, win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
    except pywintypes.error as exc:
        raise OSError(0, exc.strerror, str(path), exc.winerror) from exc
    try:
        fd = msvcrt.open_osfhandle(int(handle), os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        handle.Close()
        raise
    handle.Detach()
    return fd


def open_snapshot_file(path: Path):
    return open(path, 'rb', opener=_readonly_fd if os.name == 'nt' else None)


def seal_snapshot_file(path: Path) -> None:
    path.chmod(stat.S_IREAD)
    with path.open('rb') as stream:
        if not readonly_snapshot_file(os.fstat(stream.fileno())):
            raise OSError(f'Snapshot database was not made read-only: {path}')


def _unlink_readonly_file(path: Path) -> None:
    import pywintypes
    import win32file

    # The read/write-attributes rights authorize ignoring READONLY without clearing it.
    try:
        handle = win32file.CreateFile(str(path), 0x10180, 7, None, win32file.OPEN_EXISTING,
                                      win32file.FILE_FLAG_OPEN_REPARSE_POINT, None)
        try:
            attributes = win32file.GetFileInformationByHandle(handle)[0]
            if attributes & (stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise OSError(f'Refusing read-only file deletion on a directory or reparse point: {path}')
            if not attributes & stat.FILE_ATTRIBUTE_READONLY:
                raise OSError(f'Refusing read-only file deletion on an unprotected file: {path}')
            set_information = ctypes.WinDLL('kernel32', use_last_error=True).SetFileInformationByHandle
            set_information.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
            set_information.restype = wintypes.BOOL
            flags = wintypes.DWORD(0x13)  # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
            if not set_information(int(handle), 21, ctypes.byref(flags), ctypes.sizeof(flags)):
                code = ctypes.get_last_error()
                raise OSError(0, ctypes.FormatError(code).strip(), str(path), code)
        finally:
            handle.Close()
    except pywintypes.error as exc:
        raise OSError(0, exc.strerror, str(path), exc.winerror) from exc


def separate_copy_reason(exc: OSError) -> str | None:
    if exc.errno in (errno.EXDEV, errno.EMLINK, errno.ENOTSUP) or getattr(exc, 'winerror', None) in (1, 17, 50, 1142):
        return f'Hard link unavailable ({exc.strerror}; code {getattr(exc, "winerror", exc.errno)})'
    return None


def snapshot_link_unavailable(staging: Path) -> str | None:
    """Exercise link creation, deletion and write protection on this output volume."""
    if os.name != 'nt':
        return 'Shared snapshots require Windows NTFS'

    import win32api
    import win32file

    volume = win32file.GetVolumePathName(str(staging))
    if win32file.GetDriveType(volume) == win32file.DRIVE_REMOTE:
        return 'Shared snapshots require a local volume'
    _, _, _, capabilities, filesystem = win32api.GetVolumeInformation(volume)
    if filesystem != 'NTFS':
        return f'Shared snapshots require local NTFS (found {filesystem})'
    required = 0x00400000 | 0x00000400  # FILE_SUPPORTS_HARD_LINKS | FILE_SUPPORTS_POSIX_UNLINK_RENAME
    if capabilities & required != required:
        return 'Output volume does not advertise hard links and POSIX unlink'

    original, alias = staging / 'link-check-original', staging / 'link-check-alias'
    with original.open('xb') as stream:
        stream.write(b'x')
    owns_alias = False
    try:
        try:
            os.link(original, alias)
        except OSError as exc:
            if reason := separate_copy_reason(exc):
                return reason
            raise
        owns_alias = True
        seal_snapshot_file(original)
        try:
            _unlink_readonly_file(alias)
        except OSError as exc:
            if getattr(exc, 'winerror', None) in (1, 50, 87):
                return f'Read-only alias removal unavailable ({exc.strerror}; code {exc.winerror})'
            raise
        if alias.exists() or original.read_bytes() != b'x':
            raise OSError('Snapshot link probe failed to preserve the surviving file')
        with original.open('rb') as stream:
            if not readonly_snapshot_file(os.fstat(stream.fileno())):
                raise OSError('Snapshot link probe cleared protection on the surviving file')
        try:
            with original.open('r+b'):
                raise OSError('Snapshot link probe left the surviving file writable')
        except PermissionError as exc:
            if exc.errno != errno.EACCES:
                raise
        return None
    finally:
        # These two disposable probe names never point into a verified generation.
        original.chmod(stat.S_IREAD | stat.S_IWRITE)
        if owns_alias:
            alias.unlink(missing_ok=True)
        original.unlink()


def remove_snapshot_tree(path: Path) -> None:
    def onerror(function, filename, exc_info):
        error = exc_info[1]
        if function is os.unlink and getattr(error, 'winerror', None) == 5:
            file = Path(filename)
            info = file.lstat()
            if stat.S_ISREG(info.st_mode) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                _unlink_readonly_file(file)
                return
        raise error

    if os.name == 'nt':
        shutil.rmtree(path, onerror=onerror)
    else:
        shutil.rmtree(path)
