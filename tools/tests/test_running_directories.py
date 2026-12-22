import sys
from pathlib import PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import psutil
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from wechat_decrypt_tool import wechat_detection as detection
from wechat_decrypt_tool.routers.wechat_detection import router


def pair(root):
    return [SimpleNamespace(path=rf"{root}\db_storage\message\message_16.db"),
            SimpleNamespace(path=rf"{root}\db_storage\session\session.db")]


def test_open_directory_proof_does_not_guess_from_a_name_or_mix_accounts():
    root = r"D:\自定义\account_123"
    message, session = pair(root)
    assert detection._open_account_directories([message, message, pair(root.upper())[1]]) == {PureWindowsPath(root)}
    assert not detection._open_account_directories([message, pair(root + "x")[1]])
    for bad in ("relative", r"\\server\share\user", r"D:\data\..\account", "C:"):
        assert not detection._open_account_directories(pair(bad))
    for bad in ("message_16.db-wal", "message_fake.db", "other.db"):
        assert not detection._open_account_directories([SimpleNamespace(path=message.path.replace("message_16.db", bad)), session])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows session boundary")
def test_discovery_checks_session_user_and_process_identity(monkeypatch):
    import win32ts

    def process(pid, files, owner="user", name="Weixin.exe"):
        return SimpleNamespace(info={"name": name}, pid=pid, username=lambda: owner,
                               open_files=Mock(return_value=files), is_running=Mock(return_value=True))

    monkeypatch.setattr(win32ts, "ProcessIdToSessionId", lambda pid: 2 if pid == 99 else 1)
    monkeypatch.setattr(detection.psutil, "Process", lambda: process(1, [], "USER"))
    root = r"C:\data\account"
    files = pair(root)
    processes = [process(99, files), process(2, files, "another"), process(3, files, name="notweixin.exe")]
    monkeypatch.setattr(detection.psutil, "process_iter", lambda attrs: processes)
    assert detection.discover_running_wechat() == {"running": False, "directories": []}
    assert not any(proc.open_files.called for proc in processes)
    processes.extend([process(4, files[:1]), process(5, files[1:])])
    assert detection.discover_running_wechat() == {"running": True, "directories": []}
    processes.extend([process(6, files), process(7, files), process(8, pair(root + "2"))])
    assert detection.discover_running_wechat() == {"running": True, "directories": [root, root + "2"]}
    processes[-1].is_running.side_effect = [True, False]
    with pytest.raises(psutil.NoSuchProcess):
        detection.discover_running_wechat()


def request(host="127.0.0.1", **headers):
    app = FastAPI()
    app.include_router(router)
    with TestClient(app, base_url="http://127.0.0.1", client=(host, 45000)) as client:
        return client.get("/api/wechat/discover", headers=headers)


def test_discovery_is_local_not_cached_even_when_lan_enabled(monkeypatch):
    value = {"running": True, "directories": [r"C:\data\account"]}
    discover = Mock(return_value=value)
    monkeypatch.setattr(detection, "discover_running_wechat", discover)
    monkeypatch.setattr("wechat_decrypt_tool.access_control.remote_calls_enabled", lambda: True)
    assert request("192.0.2.9").status_code == 403
    assert request(origin="https://example.org").status_code == 403
    discover.assert_not_called()
    response = request()
    assert response.json() == value
    assert response.headers["Cache-Control"] == "no-store"
    discover.assert_called_once_with()


@pytest.mark.parametrize("failure,status,code", [
    (NotImplementedError("PRIVATE"), 400, "UNSUPPORTED"),
    (psutil.AccessDenied(1, "PRIVATE"), 403, "DENIED"),
    (psutil.NoSuchProcess(1, "PRIVATE"), 409, "CHANGED"),
    (OSError("PRIVATE"), 503, "FAILED"),
])
def test_probe_errors_are_not_empty_success_or_path_disclosure(monkeypatch, caplog, failure, status, code):
    monkeypatch.setattr(detection, "discover_running_wechat", Mock(side_effect=failure))
    response = request()
    assert response.status_code == status
    assert response.json()["detail"]["code"] == "WECHAT_DISCOVERY_" + code
    assert "PRIVATE" not in response.text + caplog.text
