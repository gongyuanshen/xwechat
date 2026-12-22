"""Frozen QA launcher: use the real local app and only the bundled synthetic profile."""
import json
import multiprocessing
import os
from pathlib import Path
import sys


def prepare():
    from seed_ui_search import A, B, seed_empty

    resources = Path(sys.executable).resolve().parents[1]
    root = resources.parent / 'QA-profile'
    data = root / 'data'
    output = data / 'output'
    build = json.loads((resources / 'qa/build.json').read_text('utf-8'))
    if (root / 'source.txt').read_text('utf-8') != build['source']:
        raise RuntimeError('QA profile build does not match the executable')
    for key, path in [('DATA_DIR', data), ('OUTPUT_DIR', output), ('ENV_FILE', data / 'backend.env')]:
        if Path(os.environ['WECHAT_TOOL_' + key]).resolve() != path:
            raise RuntimeError(f'Unexpected QA {key}')
    if os.environ['WECHAT_TOOL_HOST'] != '127.0.0.1' or not os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID'):
        raise RuntimeError('Launch the portable QA application on loopback')
    marker = data / 'seeded.txt'
    if not marker.exists():
        seed_empty(output)
    expected = json.loads((resources / 'qa/expected.json').read_text('utf-8'))
    if json.loads((data / 'expected.json').read_text('utf-8')) != expected:
        raise RuntimeError('Unexpected QA sample manifest')
    databases = output / 'databases'
    if {d.name for d in databases.iterdir() if d.is_dir()} != {A, B}:
        raise RuntimeError('Unexpected accounts in the QA profile')
    for account in (A, B):
        directory = databases / account
        source = json.loads((directory / '_source.json').read_text('utf-8'))
        if source != {'wxid_dir': str(directory / 'synthetic')} or (directory / 'synthetic').resolve() != directory / 'synthetic':
            raise RuntimeError('Unexpected QA media path; extract a new copy instead of moving a used profile')
    if not marker.exists():
        marker.write_text(build['source'], encoding='utf-8')
    return expected


def restrict(app, expected):
    from starlette.responses import JSONResponse
    from wechat_decrypt_tool.routers.chat_export import ChatExportCreateRequest

    # Scope is enforced at the HTTP boundary; no fake successful providers or sends.
    @app.middleware('http')
    async def offline(request, call_next):
        path = request.url.path.removeprefix('/api/').rstrip('/')
        if not request.url.path.startswith('/api/'):
            return await call_next(request)
        allowed = False
        if request.method in {'GET', 'HEAD'}:
            allowed = (path.split('/')[0] in {
                'admin', 'ai', 'app-lock', 'attachments', 'chat', 'favorites', 'general', 'health',
                'library', 'local-search', 'matters', 'search', 'sns', 'storage', 'time-machine', 'wrapped',
            } or path in {'decrypt/snapshot-refresh/status', 'decrypt/snapshot-refresh/events', 'system/platform', 'keys'})
            if path.startswith('chat/send'):
                allowed = path == 'chat/send/operations'
        elif request.method == 'PATCH':
            allowed = path == 'chat/exports/queue'
        elif request.method == 'DELETE':
            allowed = (path.startswith('chat/exports/') and path.count('/') == 2 and
                       request.query_params.get('account') in {None, *expected['青杉']})
        elif request.method == 'POST':
            allowed = path.startswith('app-lock/') or path in {
                'ai/diagnostics/events', 'ai/insights/live/state', 'chat/search-index/build',
                'admin/log-frontend-server-error', 'system/desktop-diagnostics',
            } or (path.startswith('chat/exports/') and path.endswith(('/pause', '/resume')) and
                  request.query_params.get('account') in expected['青杉'])
            try:
                if path == 'attachments/extract':
                    payload = await request.json()
                    allowed = (request.query_params.get('account') == expected['owner'] and isinstance(payload, dict)
                               and payload.get('anchor') == expected['松针']['documents'][0]
                               and payload.get('username') == 'wxid_linzhou')
                if path == 'chat/exports':
                    job = ChatExportCreateRequest.model_validate(await request.json())
                    allowed = (job.account in expected['青杉'] and job.scope == 'selected' and len(job.usernames) == 1
                               and job.output_mode == 'zip' and not job.download_remote_media
                               and not job.allow_process_key_extract and not job.transcribe_voice)
            except ValueError:
                return JSONResponse({'detail': '离线 QA 请求参数无效。'}, 422)
        if not allowed:
            return JSONResponse({'detail': '独立离线 QA 包只开放合成资料查询、指定 TXT 提取和单会话 ZIP 导出。'}, 403)
        return await call_next(request)


def offline_network(event, args):
    if event == 'socket.connect' and isinstance(args[1], tuple) and args[1][0] not in {'127.0.0.1', '::1'}:
        raise PermissionError('The synthetic QA backend is offline')


if __name__ == '__main__':
    multiprocessing.freeze_support()
    sys.addaudithook(offline_network)
    oracle = prepare()
    from wechat_decrypt_tool.api import app
    from wechat_decrypt_tool.backend_entry import main

    restrict(app, oracle)
    main()
