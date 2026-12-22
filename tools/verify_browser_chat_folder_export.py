"""Run generated chat exports in Edge with native-picker or confirmation checks."""

import argparse
import asyncio
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import serve_snapshot_chat_acceptance as fixture


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui', type=Path, default=repo / 'frontend/.output/public')
    parser.add_argument('--edge', type=Path, required=True)
    parser.add_argument('--playwright', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--temp-parent', type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--cancel-only', action='store_true', help='cancel the first native picker without granting access')
    modes.add_argument('--immediate-confirmation', action='store_true', help='use OPFS to check two immediate-save acknowledgement failures')
    parser.add_argument('--worker', choices=('stage', 'save'), help=argparse.SUPPRESS)
    parser.add_argument('--fixture-root', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name != 'nt' or args.edge.name.lower() != 'msedge.exe' or not args.edge.is_file():
        parser.error('requires an existing Windows Edge executable')
    if not (args.ui / 'index.html').is_file() or not args.playwright.is_dir():
        parser.error('generate the UI and locate the Playwright module first')
    parent = args.temp_parent.resolve(strict=True)
    args.output = args.output.absolute()
    if args.worker is None:
        args.output.mkdir()
        with TemporaryDirectory(dir=parent, prefix='xwechat-c2-edge-') as name:
            phases = ('stage',) if args.cancel_only or args.immediate_confirmation else ('stage', 'save')
            for phase in phases:
                subprocess.run([sys.executable, __file__, *sys.argv[1:], '--worker', phase,
                                '--fixture-root', name], check=True, timeout=615)
        return

    root = args.fixture_root.resolve(strict=True)
    if root.parent != parent or not root.name.startswith('xwechat-c2-edge-'):
        parser.error('worker requires the disposable fixture root')
    args.browser = args.edge.resolve(strict=True)
    args.details = args.notifications = args.popouts = args.matters = False
    args.cold_mib, args.revisions = 1, 0
    if args.worker == 'stage':
        if not args.immediate_confirmation:
            selected = root / f'{root.name}-destination'
            selected.mkdir()
            (selected / 'unrelated.txt').write_text('unowned fixture note', encoding='utf-8')
        seeded = fixture.seed(root, args)
    else:
        for name in list(os.environ):
            if name.startswith('WECHAT_TOOL_'):
                del os.environ[name]
        os.environ.update(WECHAT_TOOL_DATA_DIR=str(root / 'data'), WECHAT_TOOL_OUTPUT_DIR=str(root / 'output'),
                          WECHAT_TOOL_UI_DIR=str(args.ui.resolve()), WECHAT_TOOL_ENV_FILE=str(root / 'backend.env'),
                          WECHAT_TOOL_ENABLE_CONSOLE_LOG='0')
        seeded = (root / 'unused.wal', [], 0, None, None)

    async def verify(_args, port, *_extra):
        script = (Path(__file__).with_name('verify_browser_chat_immediate_confirmation.cjs') if args.immediate_confirmation
                  else Path(__file__).with_suffix('.cjs'))
        process = await asyncio.create_subprocess_exec(
            'node', str(script), str(args.playwright.resolve()), str(args.browser),
            str(args.output), str(root), str(port), fixture.ACCOUNT, fixture.PEER, args.worker,
            *(['cancel'] if args.cancel_only else []),
        )
        try:
            result = await asyncio.wait_for(process.wait(), 600)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if result:
            raise RuntimeError(f'Edge directory acceptance failed ({result})')

    fixture.verify = verify
    try:
        asyncio.run(fixture.serve(args, seeded))
    finally:
        logging.shutdown()


if __name__ == '__main__':
    main()
