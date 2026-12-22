"""Verify immediate ZIP saves against generated Nuxt and two isolated accounts."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import serve_snapshot_chat_acceptance as fixture


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui', type=Path, default=repo / 'frontend/.output/public')
    parser.add_argument('--edge', type=Path, required=True)
    parser.add_argument('--playwright', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--temp-parent', type=Path, required=True)
    args = parser.parse_args()
    args.browser = args.edge.resolve(strict=True)
    if args.browser.name.lower() != 'msedge.exe' or not (args.ui / 'index.html').is_file():
        parser.error('use a Windows Edge executable and generated UI')
    args.output = args.output.absolute()
    args.output.mkdir()
    args.popouts = True  # Reuse the independent synthetic account from the dual-window fixture.
    args.details = args.notifications = args.matters = False
    args.cold_mib, args.revisions = 1, 0

    async def verify(_args, port, *_extra):
        child = await asyncio.create_subprocess_exec(
            'node', str(Path(__file__).with_suffix('.cjs')), str(args.playwright.resolve(strict=True)), str(args.browser),
            str(args.output), str(port), fixture.ACCOUNT, fixture.SECONDARY_ACCOUNT, fixture.PEER,
            fixture.BASELINE, fixture.SECONDARY_BASELINE,
        )
        try:
            result = await asyncio.wait_for(child.wait(), 120)
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
        if result:
            raise RuntimeError(f'Edge ZIP save verifier failed ({result})')

    fixture.verify = verify
    with TemporaryDirectory(prefix='xwechat-c2-zip-', dir=args.temp_parent.resolve(strict=True)) as root:
        try:
            seeded = fixture.seed(Path(root), args)
            asyncio.run(fixture.serve(args, seeded))
        finally:
            logging.shutdown()

    from wechat_decrypt_tool.archive_checksums import validate_zip_checksums
    for filename, account, expected in [
        ('old-backend-response.zip', fixture.ACCOUNT, fixture.BASELINE),
        ('current-browser-save.zip', fixture.SECONDARY_ACCOUNT, fixture.SECONDARY_BASELINE),
    ]:
        other, = {fixture.BASELINE, fixture.SECONDARY_BASELINE} - {expected}
        with ZipFile(args.output / filename) as archive:
            members = validate_zip_checksums(archive)
            manifest = json.loads(archive.read('manifest.json'))
            assert manifest['account'] == account and 'accountsAvailable' not in manifest
            document, = (name for name in members if name.endswith('/messages.json'))
            messages = json.loads(archive.read(document))['messages']
            assert len(messages) == 601
            assert sum(row['content'] == expected for row in messages) == 1
            assert not any(row['content'] == other for row in messages)
        print(f'{filename}: {len(messages)} messages; archive checksums valid')


if __name__ == '__main__':
    main()
