"""Cancel request-scoped AI work on disconnect, including active provider streams."""
import asyncio

from fastapi import HTTPException, Request

from ..credential_vault import get_credential_vault


async def watch_request(request: Request, work, checkpoint=None):
    # These routes have consumed the request body. A pre-cancelled is_disconnected()
    # probe cannot get past the request-logging middleware's receive checkpoint.
    async def disconnect():
        while True:
            if (await request.receive())['type'] == 'http.disconnect':
                raise HTTPException(499, "请求已取消。")

    monitor = asyncio.create_task(disconnect())
    task = asyncio.create_task(work)
    try:
        while True:
            if checkpoint:
                checkpoint()
            elif not get_credential_vault().request_epoch_is_current(request.state.app_lock_request_epoch):
                raise HTTPException(423, "应用已锁定，请解锁后重新请求。")
            if monitor.done():
                monitor.result()
            if task.done():
                return task.result()
            await asyncio.wait({task, monitor}, timeout=.1, return_when=asyncio.FIRST_COMPLETED)
    finally:
        monitor.cancel()
        task.cancel()
        await asyncio.gather(monitor, task, return_exceptions=True)
