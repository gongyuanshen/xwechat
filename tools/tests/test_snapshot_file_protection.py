"""Native Windows hard-link protection on disposable files only."""

import os

import pytest

from wechat_decrypt_tool.snapshot_file_protection import (
    readonly_snapshot_file,
    remove_snapshot_tree,
    seal_snapshot_file,
    snapshot_link_unavailable,
)


PAYLOAD = b'synthetic snapshot database'


@pytest.fixture
def sealed_aliases(tmp_path):
    if os.name != 'nt':
        pytest.skip('requires Windows NTFS')

    import win32api
    import win32file

    volume = win32file.GetVolumePathName(str(tmp_path))
    filesystem = win32api.GetVolumeInformation(volume)[4]
    if filesystem != 'NTFS':
        pytest.skip(f'requires Windows NTFS; temporary volume is {filesystem}')
    if win32file.GetDriveType(volume) == win32file.DRIVE_REMOTE:
        pytest.skip('requires local Windows NTFS; temporary volume is remote')
    reason = snapshot_link_unavailable(tmp_path)
    assert reason is None, reason
    assert not list(tmp_path.iterdir())

    live = tmp_path / 'live.db'
    retired = tmp_path / 'retired'
    retired.mkdir()
    alias = retired / 'copy.db'
    live.write_bytes(PAYLOAD)
    os.link(live, alias)
    seal_snapshot_file(live)
    assert alias.samefile(live)
    return live, retired, alias


def _assert_surviving_database_is_read_only(path):
    import pywintypes
    import win32con
    import win32file

    with path.open('rb') as stream:
        info = os.fstat(stream.fileno())
        assert info.st_nlink == 1
        assert readonly_snapshot_file(info)
        assert stream.read() == PAYLOAD

    # Check write access with a new Win32 handle, not cached directory attributes.
    with pytest.raises(pywintypes.error) as refused:
        handle = win32file.CreateFile(
            str(path), win32con.GENERIC_WRITE,
            win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
            None, win32file.OPEN_EXISTING, 0, None,
        )
        handle.Close()
    assert refused.value.winerror == 5  # ERROR_ACCESS_DENIED


def test_removing_read_only_alias_preserves_surviving_file(sealed_aliases):
    live, retired, alias = sealed_aliases

    remove_snapshot_tree(retired)

    assert not retired.exists()
    assert not alias.exists()
    _assert_surviving_database_is_read_only(live)


def test_retiring_alias_handle_without_delete_sharing_blocks_until_closed(sealed_aliases):
    import win32con
    import win32file

    live, retired, alias = sealed_aliases
    handle = win32file.CreateFile(
        str(alias), win32con.GENERIC_READ, win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
        None, win32file.OPEN_EXISTING, 0, None,
    )
    try:
        with pytest.raises(OSError) as blocked:
            remove_snapshot_tree(retired)
        assert blocked.value.winerror == 32  # ERROR_SHARING_VIOLATION
        assert alias.samefile(live)
        assert win32file.ReadFile(handle, len(PAYLOAD)) == (0, PAYLOAD)
    finally:
        handle.Close()

    remove_snapshot_tree(retired)

    assert not retired.exists()
    _assert_surviving_database_is_read_only(live)
