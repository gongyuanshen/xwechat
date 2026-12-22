"""Run the real chat page and watcher on a disposable synthetic Windows profile."""
import argparse
import asyncio
from base64 import b64decode
from collections import Counter
from contextlib import ExitStack, closing, contextmanager, nullcontext
from datetime import datetime, timezone
from hashlib import md5, sha256
import json
import logging
import os
from pathlib import Path
import re
import socket
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic, time, time_ns
from zipfile import ZipFile

if __package__:
    from .benchmark_snapshot_refresh import ACCOUNT, PEER, TABLE, inputs, storage_usage
else:
    from benchmark_snapshot_refresh import ACCOUNT, PEER, TABLE, inputs, storage_usage


BASELINE = 'synthetic baseline row'
DECOY = f'{PEER}_decoy'
DECOY_NAME = 'Synthetic B1 decoy'
DECOY_BASELINE = 'synthetic decoy row'
SECONDARY_ACCOUNT = 'wxid_c1benchsecond'
SECONDARY_BASELINE = 'synthetic second account baseline'
SECONDARY_COMMIT = 'synthetic second account live row'
DETAIL_GROUP = f'{PEER}@chatroom'
DETAIL_GROUP_NAME = 'Synthetic B3 group'
DETAIL_PORTRAIT = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAIAAAADCAIAAAA2iEnWAAAAFElEQVR4nGMUaXJjYGBgYgADKAUAEHYA4oTkjw4AAAAASUVORK5CYII=')
DETAIL_TRUNCATED_PORTRAIT = DETAIL_PORTRAIT[:8]
MINUTES_MARKER = 'synthetic C2 type-only system note'
MINUTES_MODEL_NOTE = '合成验收会议：已确定采用松针方案。待办：林舟在周五前提交清单。'
MINUTES_LONG_FACTS = ('合成验收会议：已确定采用松针方案。', '合成验收会议：待办是林舟在周五前提交清单。')
MINUTES_LONG_CONTEXT = 8192
MINUTES_PROFILE_ID = 'minutes-local-fixture'
WRAPPED_YEAR = 2025


def encrypted_fixture(root, cold_mib, fixtures, include_decoy, *, account=ACCOUNT, baseline=BASELINE,
                      peer_name='Synthetic C1 peer', details=False, minutes_notes=(), wrapped=False, interactions=False):
    source, hot, salt = inputs(root, cold_mib, fixtures, account=account)
    baseline_time = int(time()) - 2
    with closing(sqlite3.connect(hot)) as db, db:
        db.execute(f'INSERT INTO {TABLE} VALUES (601, 100601, 1, ?, 601, 0, 2, ?, NULL)', (baseline_time, baseline))
        if wrapped:
            first_day = int(datetime(WRAPPED_YEAR, 1, 3, 12, tzinfo=timezone.utc).timestamp())
            db.execute(f'UPDATE {TABLE} SET create_time = ? + ((local_id - 1) % 350) * 86400', (first_day,))
            baseline_time = first_day + 349 * 86400
        if len(minutes_notes) == 1:
            db.execute(f'UPDATE {TABLE} SET local_type=10000, message_content=? WHERE local_id=600', (minutes_notes[0],))
        elif minutes_notes:
            db.executemany(f'UPDATE {TABLE} SET local_type=10000, message_content=?, create_time=? WHERE local_id=?',
                           ((note, baseline_time - offset - 1, 600 - offset)
                            for offset, note in enumerate(reversed(minutes_notes))))
        if include_decoy:
            decoy_table = f'Msg_{md5(DECOY.encode()).hexdigest()}'
            schema, = db.execute('SELECT sql FROM sqlite_master WHERE name = ?', (TABLE,)).fetchone()
            db.execute(schema.replace(TABLE, decoy_table, 1))
            db.execute('INSERT INTO Name2Id VALUES (?)', (DECOY,))
            db.execute(f'INSERT INTO {decoy_table} VALUES (1, 200001, 1, ?, 1, 0, 3, ?, NULL)', (baseline_time + 1, DECOY_BASELINE))
        if interactions:
            signup = '#接龙\nSynthetic signup\n\n' + '\n'.join(f'{i}. Member {i}' for i in range(1, 11))
            db.execute(f'UPDATE {TABLE} SET message_content=? WHERE local_id=596', (signup,))
            db.executemany(f'UPDATE {TABLE} SET local_type=?, message_content=? WHERE local_id=?', [
                (3, f'<msg><img md5="{md5(DETAIL_PORTRAIT).hexdigest()}"/></msg>', 595),
                ((57 << 32) | 49, '<msg><appmsg><title>Synthetic reply</title><type>57</type>'
                 '<refermsg><type>1</type><displayname>Peer</displayname><content>Original text</content>'
                 '</refermsg></appmsg></msg>', 594),
            ])
        if details:
            group_table = f'Msg_{md5(DETAIL_GROUP.encode()).hexdigest()}'
            schema, = db.execute('SELECT sql FROM sqlite_master WHERE name = ?', (TABLE,)).fetchone()
            db.execute(schema.replace(TABLE, group_table, 1))
            db.execute(f'UPDATE {TABLE} SET local_type=10000, message_content=? WHERE local_id=600', ('synthetic system marker',))
            db.execute(f'UPDATE {TABLE} SET local_type=49, message_content=? WHERE local_id=599',
                       ('<msg><appmsg><type>0</type><title>Synthetic text app message</title></appmsg></msg>',))
            db.executemany(f'UPDATE {TABLE} SET local_type=?, message_content=? WHERE local_id=?', [
                ((5 << 32) | 49, '<msg><appmsg><type>5</type><title>Synthetic card without URL</title></appmsg></msg>', 598),
                ((5 << 32) | 49, '<msg><appmsg><type>5</type><title>Synthetic card with URL</title>'
                                 f'<url>https://fixture.invalid/b3</url><sourceusername>{PEER}</sourceusername>'
                                 '</appmsg></msg>', 597),
            ])
            db.executemany(f'INSERT INTO {group_table} VALUES (?, ?, 1, ?, ?, ?, ?, ?, NULL)', [
                (1, 300001, baseline_time - 1, 1, 1, 1, 'synthetic first group row from self'),
                (2, 300002, baseline_time, 2, 0, 2, 'synthetic group row from peer'),
            ])
            db.executemany(f'INSERT INTO {group_table} VALUES (?, ?, 43, ?, ?, ?, 99, ?, NULL)', [
                (3, 300003, baseline_time - 1, 3, 0, f'<msg><videomsg fromusername="{PEER}"/></msg>'),
                (4, 300004, baseline_time - 1, 4, 1, f'<msg><videomsg fromusername="{account}"/></msg>'),
            ])
    (source / 'message' / 'message_0.db').write_bytes(b''.join(fixtures._pages(hot.read_bytes(), salt)))

    def add_database(group, script, values, label):
        path = root / f'{group}-plain.db'
        path.write_bytes(fixtures._plain('synthetic metadata'))
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(script)
            db.executemany(f'INSERT INTO {label} VALUES ({", ".join("?" for _ in values[0])})', values)
            if details and group == 'contact':
                db.executescript('''
                    CREATE TABLE chat_room (id INTEGER PRIMARY KEY, username TEXT UNIQUE, owner TEXT, admins TEXT, ext_buffer BLOB);
                    CREATE TABLE name2id (username TEXT);
                    CREATE TABLE chatroom_member (room_id INTEGER, member_id INTEGER, PRIMARY KEY (room_id, member_id));
                    CREATE TABLE chat_room_info_detail (username TEXT PRIMARY KEY, announcement TEXT);
                ''')
                db.execute('INSERT INTO chat_room (id, username, owner, admins) VALUES (1, ?, ?, ?)', (DETAIL_GROUP, account, PEER))
                db.executemany('INSERT INTO name2id VALUES (?)', [(account,), (PEER,)])
                db.execute('INSERT INTO chatroom_member VALUES (1, 1), (1, 2)')
                db.execute('INSERT INTO chat_room_info_detail VALUES (?, ?)', (DETAIL_GROUP, 'Synthetic B3 announcement'))
        target = source / group / f'{group}.db'
        target.parent.mkdir()
        target.write_bytes(b''.join(fixtures._pages(path.read_bytes(), bytes([len(group)]) * 16)))

    contacts = [(PEER, '', peer_name, '', '', '', 3)]
    sessions = [(PEER, 0, 0, baseline, '', baseline_time, baseline_time, 1, 0, 601, PEER, peer_name)]
    if include_decoy:
        contacts.append((DECOY, '', DECOY_NAME, '', '', '', 3))
        sessions.append((DECOY, 0, 0, DECOY_BASELINE, '', baseline_time + 1, baseline_time + 1, 1, 0, 1, DECOY, DECOY_NAME))
    if details:
        contacts.append((DETAIL_GROUP, '', DETAIL_GROUP_NAME, '', '', '', 3))
        sessions.append((DETAIL_GROUP, 0, 0, 'synthetic group row from peer', '', baseline_time, baseline_time,
                         1, 0, 2, PEER, peer_name))
    add_database('contact', 'CREATE TABLE contact (username TEXT, remark TEXT, nick_name TEXT, alias TEXT, '
                 'big_head_url TEXT, small_head_url TEXT, type INTEGER)',
                 contacts, 'contact')
    add_database('session', 'CREATE TABLE SessionTable (username TEXT, unread_count INTEGER, is_hidden INTEGER, '
                 'summary TEXT, draft TEXT, last_timestamp INTEGER, sort_timestamp INTEGER, last_msg_type INTEGER, '
                 'last_msg_sub_type INTEGER, last_msg_locald_id INTEGER, last_msg_sender TEXT, '
                 'last_sender_display_name TEXT)',
                 sessions, 'SessionTable')
    if details:
        add_database('head_image', 'CREATE TABLE head_image (username TEXT, md5 TEXT, image_buffer BLOB, update_time INTEGER)', [
            (PEER, md5(DETAIL_PORTRAIT).hexdigest(), DETAIL_PORTRAIT, baseline_time),
            (DECOY, md5(DETAIL_TRUNCATED_PORTRAIT).hexdigest(), DETAIL_TRUNCATED_PORTRAIT, baseline_time),
        ], 'head_image')
    return source, hot, salt


def seed(root, args, *, minutes_search=False, interactions=False, mixed=False, unified_ai=False):
    # All service modules read only this profile, not desktop or shell settings.
    for name in list(os.environ):
        if name.startswith('WECHAT_TOOL_'):
            del os.environ[name]
    output = root / 'output'
    os.environ.update(WECHAT_TOOL_DATA_DIR=str(root / 'data'), WECHAT_TOOL_OUTPUT_DIR=str(output),
                      WECHAT_TOOL_UI_DIR=str(args.ui), WECHAT_TOOL_ENV_FILE=str(root / 'backend.env'),
                      WECHAT_TOOL_ENABLE_CONSOLE_LOG='0')
    sys.path.insert(0, str(Path(__file__).parent / 'tests'))
    import test_incremental_snapshot as fixtures
    from wechat_decrypt_tool.independent_snapshot import build_verified_snapshot
    from wechat_decrypt_tool.key_store import upsert_account_keys_in_store
    from wechat_decrypt_tool.snapshot_registry import publish_snapshot

    with_group = args.details or interactions or args.popouts

    def register(name, nickname, source):
        account = output / 'databases' / name
        account.mkdir(parents=True)
        (account / 'account.json').write_text(json.dumps({'username': name, 'nickname': nickname}), encoding='utf-8')
        upsert_account_keys_in_store(name, db_key=fixtures.KEY.hex(), db_key_source_wxid_dir=str(source.parent),
                                     db_key_source_db_storage_path=str(source), raise_on_write_error=True)
        result = build_verified_snapshot(source, fixtures.KEY.hex(), output / 'verified_snapshots')
        if name == ACCOUNT and with_group and result['db_diagnostics']['head_image.db']['key_authenticated'] is not True:
            raise RuntimeError('The synthetic avatar database was not authenticated')
        if publish_snapshot(account, result)['revision'] != 1:
            raise RuntimeError('Fixture must start with a fresh published pointer')

    def stage(variant, salt, pending, n, message, create_time):
        with closing(sqlite3.connect(variant)) as db, db:
            db.execute(f'INSERT INTO {TABLE} VALUES (?, ?, 1, ?, ?, 0, 2, ?, NULL)',
                       (601 + n, 100601 + n, create_time, 601 + n, message))
        staging = pending.with_suffix('.tmp')
        if mixed:
            pages = fixtures._pages(variant.read_bytes(), salt, message_key)
            staging.write_bytes(fixtures._committed_wal(pages, base_pages=message_base))
            with closing(sqlite3.connect(session)) as db, db:
                db.execute('UPDATE SessionTable SET summary=?, last_timestamp=?, sort_timestamp=?, last_msg_locald_id=?',
                           (message, create_time, create_time, 601 + n))
            pending.with_suffix('.session').write_bytes(fixtures._committed_wal(
                fixtures._pages(session.read_bytes(), session_salt, session_key)))
        else:
            staging.write_bytes(fixtures._committed_wal(fixtures._pages(variant.read_bytes(), salt)))
        staging.replace(pending)

    source, hot, salt = encrypted_fixture(
        root, args.cold_mib, fixtures, args.notifications or with_group,
        details=with_group, interactions=interactions, minutes_notes=minutes_notes(args) if minutes_search else (),
        wrapped=bool(getattr(args, 'wrapped_gpu', None)),
    )
    if mixed:
        with closing(sqlite3.connect(hot)) as db, db:
            db.execute('CREATE TABLE ballast (payload BLOB)')
            db.execute('INSERT INTO ballast VALUES (zeroblob(?))', (21 * 1024 * 1024,))
        message_key = fixtures.wechat_decrypt._derive_sqlcipher_enc_key(fixtures.KEY, salt)
        message_base = fixtures._pages(hot.read_bytes(), salt, message_key)
        (source / 'message' / 'message_0.db').write_bytes(b''.join(message_base))
        session = root / 'session-plain.db'
        session_salt = bytes([len('session')]) * 16
        session_key = fixtures.wechat_decrypt._derive_sqlcipher_enc_key(fixtures.KEY, session_salt)
        (source / 'session' / 'session.db').write_bytes(b''.join(
            fixtures._pages(session.read_bytes(), session_salt, session_key)))
        for i in range(16):
            (source / f'extra_{i}.db').write_bytes(b''.join(fixtures._pages(fixtures._plain(str(i)), bytes([100 + i]) * 16)))
    register(ACCOUNT, 'Synthetic C1 account', source)
    if interactions:
        digest = md5(DETAIL_PORTRAIT).hexdigest()
        media = output / 'databases' / ACCOUNT / 'resource' / digest[:2] / f'{digest}.png'
        media.parent.mkdir(parents=True)
        media.write_bytes(DETAIL_PORTRAIT)

    secondary = None
    if unified_ai:
        b_source, _, _ = encrypted_fixture(root / 'secondary', 1, fixtures, False, account=SECONDARY_ACCOUNT,
                                            baseline=SECONDARY_BASELINE, peer_name='Synthetic AI second peer')
        register(SECONDARY_ACCOUNT, 'Synthetic AI second account', b_source)
    if args.popouts:
        # The two profiles intentionally share a correspondent ID, not database contents or source paths.
        b_source, b_hot, b_salt = encrypted_fixture(root / 'secondary', 1, fixtures, False, account=SECONDARY_ACCOUNT,
                                                     baseline=SECONDARY_BASELINE, peer_name='Synthetic B2 second-account peer')
        register(SECONDARY_ACCOUNT, 'Synthetic B2 second account', b_source)
        b_commit = root / 'secondary-committed.wal'
        stage(b_hot, b_salt, b_commit, 1, SECONDARY_COMMIT, int(time()))
        secondary = {'account': SECONDARY_ACCOUNT, 'wal': (b_source / 'message' / 'message_0.db-wal').relative_to(root).as_posix(),
                     'commit': b_commit.name, 'baseline': SECONDARY_BASELINE, 'message': SECONDARY_COMMIT}

    variant = root / 'commit-plaintext.db'
    variant.write_bytes(hot.read_bytes())
    commits = [] if args.matters or interactions else [
        (root / f'committed-{n}.wal', f'synthetic live row {n}') for n in range(1, args.revisions + 1)]

    def prepare(n, create_time):
        pending, message = commits[n - 1]
        stage(variant, salt, pending, n, message, create_time)

    if not args.notifications:
        for n in range(1, len(commits) + 1):
            prepare(n, int(time()) + n)
    bytes_in_source = sum(path.stat().st_size for path in source.rglob('*.db'))
    return source / 'message' / 'message_0.db-wal', commits, bytes_in_source, prepare, secondary


async def publish_fixture_commit(pending: Path, wal: Path, message: str, revision: int, *, wait_seconds: float = 2.0):
    """Publish one synthetic WAL, waiting explicitly only for native sharing conflicts."""
    import pywintypes
    import win32file

    conflicts = 0
    if revision == 2:
        # The initial WAL does not exist; rename refuses to replace a surprise destination on Windows.
        pending.rename(wal)
    else:
        deadline = monotonic() + wait_seconds
        while True:
            try:
                # pywin32 takes the replacement first, unlike the Win32 C signature.
                win32file.ReplaceFile(str(pending), str(wal), None, 0)
                break
            except pywintypes.error as exc:
                if exc.winerror not in (32, 33):
                    raise
                conflicts += 1
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError(f'Synthetic WAL revision {revision} still blocked after {conflicts} sharing conflicts') from exc
                await asyncio.sleep(min(.01, remaining))
    return {'epoch_ms': time_ns() // 1_000_000, 'message': message, 'revision': revision,
            'sharing_conflicts': conflicts}


async def verify(args, port, *extra, prepare=None, publish=None, release_lock=None):
    process = await asyncio.create_subprocess_exec(
        'node', str(Path(__file__).with_name('verify_snapshot_chat_browser.cjs')),
        '--app', f'http://127.0.0.1:{port}', '--output', str(args.output), '--revisions', str(args.revisions),
        '--playwright', str(args.playwright), *extra,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )

    async def relay():
        requested = 0
        published = released = False
        try:
            async for line in process.stdout:
                line = line.decode('utf-8', errors='replace').rstrip()
                if line.startswith('B1 fixture commit '):
                    requested += 1
                    if prepare is None or requested > args.revisions or line != f'B1 fixture commit {requested}':
                        raise RuntimeError(f'Unexpected fixture commit request: {line}')
                    # The notification source rejects messages older than the last live capture.
                    prepare(requested, int(time()))
                elif line.startswith('C1 fixture publish '):
                    requested += 1
                    if publish is None or requested > args.revisions or line != f'C1 fixture publish {requested}':
                        raise RuntimeError(f'Unexpected fixture publish request: {line}')
                    published = await publish(requested)
                elif line == 'C1 fixture release lock':
                    if release_lock is None or requested != 1 or not published or released:
                        raise RuntimeError(f'Unexpected fixture lock release: {line}')
                    release_lock()
                    released = True
                print(line, flush=True)
            return requested, released
        except BaseException:
            if process.returncode is None:
                process.terminate()
            raise

    forwarded = asyncio.create_task(relay())
    try:
        timeout = (720 if args.windows_lock_policy else 600 if args.packaged_fixture or getattr(args, 'minutes_long', False)
                   else 480 if args.diagnostics
                   else 360 if getattr(args, 'minutes_model_url', None) else 240)
        code = await asyncio.wait_for(process.wait(), timeout=timeout)
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()
        requests, released = await forwarded
    if code:
        raise RuntimeError(f'Chat verification exited with code {code}')
    if (prepare is not None or publish is not None) and requests != args.revisions:
        raise RuntimeError(f'Only {requests} of {args.revisions} fixture commits were requested')
    if release_lock is not None and not released:
        raise RuntimeError('Contention verification did not release the fixture lock')


def minutes_notes(args):
    if getattr(args, 'minutes_undecided', False):
        return ['要不要改成星期一？目前还没有决定。']
    if getattr(args, 'minutes_long', False):
        background = ''.join(f'存档记录{i:03d}：观察样本包含河岸地形、树木轮廓与天空云层。图中近处为灰色石块，'
                             '远处依次可见浅色沙地、草丛、水面和林地。拍摄地点为虚构地名，画面仅用于资料背景。'
                             for i in range(1, 117))
        return [note + '\n' + background for note in MINUTES_LONG_FACTS]
    return [MINUTES_MODEL_NOTE if getattr(args, 'minutes_model_url', None) else MINUTES_MARKER]


def read_minutes_artifacts(output):
    from docx import Document
    from pypdf import PdfReader

    return {
        'docx': '\n'.join(paragraph.text for paragraph in Document(output / 'filtered.docx').paragraphs),
        'pdf': '\n'.join(page.extract_text() for page in PdfReader(output / 'filtered.pdf').pages),
    }


def assess_minutes_artifact(text, count=1, *, undecided=False):
    normalized = re.sub(r'\s+', '', text)
    parts = re.split(r'(?m)^[ \t]*(主要话题|已确定的结论|待办事项)[ \t]*$', text)
    sections = {parts[index]: parts[index + 1] for index in range(1, len(parts), 2)}
    scope = f'筛选结果，共{count}条消息' in normalized

    def section_check(title, fact, row):
        section = sections.get(title, '')
        blocks = re.split(r'(?m)^[ \t]*来源\s*：[ \t]*([^\n]*(?:\n[ \t]*[；;]?[ \t]*第[ \t]*\d+[ \t]*条[^\n]*)*)', section)
        # Each expected section contains one cited point, with no uncited tail.
        if len(blocks) != 3 or blocks[-1].strip():
            return False, False
        point = re.sub(r'\s+', '', blocks[0])
        supported = fact(point) and not re.search(r'河岸|树木|天空|云层|石块|沙地|草丛|水面|林地|存档记录|拍摄地点', point)
        return supported, supported and re.findall(r'第\s*(\d+)\s*条', blocks[1]) == [str(row)]

    if undecided:
        unresolved = r'(?:未|没有)(?:做出|作出)?(?:决定|确定)|未定|待定'
        topic, citation = section_check(
            '主要话题',
            lambda s: bool(re.search(r'改期|星期一|周一', s) and re.search(r'是否|要不要|能否|[？?]|' + unresolved, s)),
            1,
        )
        overview = re.sub(r'\s+', '', parts[0])
        return {
            'scope': scope,
            'topicCitation': citation,
            'undecided': (parts[1::2] == ['主要话题'] and topic and bool(re.search(r'星期一|周一', overview))
                          and bool(re.search(unresolved, overview))),
            'text': text,
        }

    decision, decision_citation = section_check(
        '已确定的结论',
        lambda s: ('松针方案' in s and bool(re.search(r'采用|选用|选择|采纳|选定|确定', s))
                   and not re.search(r'不采用|未采用|尚未确定|待定|待确认|林舟|提交清单', s)), 1,
    )
    todo, todo_citation = section_check(
        '待办事项',
        lambda s: ('林舟' in s and bool(re.search(r'周五|星期五|礼拜五', s))
                   and '清单' in s and bool(re.search(r'提交|递交|交付', s))
                   and not re.search(r'不必|无需|取消|不提交|松针方案', s)), count,
    )
    return {
        'scope': scope,
        'decisionCitation': decision_citation, 'todoCitation': todo_citation,
        'decision': decision, 'todo': todo,
        'text': text,
    }


@contextmanager
def minutes_fixture(args):
    from test_chat_minutes import _input_chunks, _loopback, _summary
    from wechat_decrypt_tool.ai.storage import AIStore

    store = AIStore()
    from wechat_decrypt_tool.ai.model_access import consent, recipient
    profile = {'protocol': 'openai', 'api_key': '', 'revision': 1}
    base_url = getattr(args, 'minutes_model_url', None)
    long = getattr(args, 'minutes_long', False)
    undecided = getattr(args, 'minutes_undecided', False)
    report_path = args.output / 'document-check.json'
    if base_url is None:
        with _loopback(_summary) as (base, calls):
            store.put('profile', dict(profile, name='Synthetic C2 scripted loopback', provider='ollama',
                                      model='scripted-fixture', base_url=base), id=MINUTES_PROFILE_ID)
            target = store.get('profile', MINUTES_PROFILE_ID)
            consent(store, ACCOUNT, 'minutes', target, recipient(target))
            yield
        assert len(calls) == 2, f'Expected one model request per document, received {len(calls)}'
        for endpoint, _, request in calls:
            assert endpoint == '/v1/chat/completions'
            assert [row['text'] for row in _input_chunks(request)] == [MINUTES_MARKER]
        artifacts = read_minutes_artifacts(args.output)
        for content in artifacts.values():
            assert '筛选结果，共 1 条消息' in content and '来源：第 1 条' in content, content
        evidence = {'model': 'scripted_loopback', 'calls': len(calls), 'selected_rows_per_request': 1,
                    'excluded_other_rows': True, 'read_back': list(artifacts)}
    else:
        notes = minutes_notes(args)
        overrides = {'structured_output': True}
        if long:
            profile['context_window'] = MINUTES_LONG_CONTEXT
            overrides.update(context_window=MINUTES_LONG_CONTEXT, max_output_tokens=3072)
        store.put('profile', dict(profile, name='Synthetic C2 local inference', provider='custom', model=args.minutes_model,
                                  base_url=base_url, model_overrides=overrides), id=MINUTES_PROFILE_ID)
        target = store.get('profile', MINUTES_PROFILE_ID)
        consent(store, ACCOUNT, 'minutes', target, recipient(target))
        evidence = {'mode': 'genuine_loopback', 'model': args.minutes_model, 'baseURL': base_url}
        if long:
            evidence.update(sourceCharacters=list(map(len, notes)), contextWindow=MINUTES_LONG_CONTEXT)
        else:
            evidence['syntheticNote'] = notes[0]
        try:
            yield
        except Exception:
            # Keep model evidence even when the desktop request fails before it saves an artifact.
            try:
                with report_path.open('x', encoding='utf-8') as report:
                    json.dump(dict(evidence, modelPassed=False, usage=store.list('usage', account=ACCOUNT),
                                   savedArtifacts=[ext for ext in ('docx', 'pdf')
                                                   if (args.output / f'filtered.{ext}').is_file()]),
                              report, ensure_ascii=False, indent=2)
            except Exception:
                logging.exception('Could not preserve local minutes failure evidence')
            raise
        calls = store.list('usage', account=ACCOUNT)
        files = {format_: assess_minutes_artifact(content, len(notes), undecided=undecided)
                 for format_, content in read_minutes_artifacts(args.output).items()}
        # The summary trace spans one export; a model invocation within it has its own operation ID.
        traces = Counter(call.get('trace_id') for call in calls)
        operations = {call.get('operation_id') for call in calls}
        model_passed = (len(traces) == 2 and all(traces) and len(operations) == len(calls) and all(operations)
                        and all(count >= 3 if long else count == 1 for count in traces.values()))
        model_passed = model_passed and all(
            call['profile_id'] == MINUTES_PROFILE_ID and call['model'] == args.minutes_model
            and call['attempt'] == 1 and call['status'] == 'success' and call['output_format'] == 'json_schema'
            and call.get('finish_reason') == 'stop' and call['usage_known']
            and call['usage'].get('input_tokens', 0) > 0 and call['usage'].get('output_tokens', 0) > 0
            and (not long or call['usage']['input_tokens'] + call['usage']['output_tokens'] <= MINUTES_LONG_CONTEXT)
            for call in calls
        )
        citations = ('scope', 'topicCitation') if undecided else ('scope', 'decisionCitation', 'todoCitation')
        facts = ('undecided',) if undecided else ('decision', 'todo')
        evidence.update(usage=calls, callsPerTrace=list(traces.values()), modelPassed=model_passed, files=files,
                        provenancePassed=all(file[key] for file in files.values() for key in citations),
                        semanticPassed=all(file[key] for file in files.values() for key in facts))
    with report_path.open('x', encoding='utf-8') as report:
        json.dump(evidence, report, ensure_ascii=False, indent=2)
    if base_url is not None:
        failed = [check for check in ('modelPassed', 'provenancePassed', 'semanticPassed') if not evidence[check]]
        if failed:
            raise RuntimeError(f'Local minutes acceptance failed {", ".join(failed)}; both generated artifacts and details are kept at {report_path}')


@contextmanager
def fixture_listener():
    ports_file = Path(__file__).resolve().parents[1] / 'desktop/src/fetch-blocked-ports.json'
    blocked = set(json.loads(ports_file.read_bytes()))
    # Keep rejected sockets bound so Windows cannot immediately reassign them.
    with ExitStack() as sockets:
        for _ in range(len(blocked) + 1):
            listener = sockets.enter_context(socket.socket())
            listener.bind(('127.0.0.1', 0))
            if listener.getsockname()[1] not in blocked:
                yield listener
                return
        raise RuntimeError('No loopback port usable by Fetch was allocated')


async def verify_desktop(args, root, fixture):
    wal, commits, source_bytes, prepare, secondary = fixture
    manifest = root / 'desktop-fixture.json'
    manifest.write_text(json.dumps({'account': ACCOUNT, 'peer': PEER, 'source_bytes': source_bytes,
                                    'ui': str(args.ui), 'wal': wal.relative_to(root).as_posix(),
                                    'commits': [path.name for path, _ in commits], 'secondary': secondary,
                                    **({'minutesNotes': minutes_notes(args), 'minutesModel': args.minutes_model if args.minutes_model_url else 'scripted-fixture',
                                        'minutesRealModel': bool(getattr(args, 'minutes_model_url', None))}
                                       if args.minutes_search else {}),
                                    **({'wrappedYear': WRAPPED_YEAR} if args.wrapped_gpu else {}),
                                    **({'detailPortrait': {'sha256': sha256(DETAIL_PORTRAIT).hexdigest(),
                                                           'truncatedSha256': sha256(DETAIL_TRUNCATED_PORTRAIT).hexdigest()}}
                                       if args.details else {})}), encoding='utf-8')
    with fixture_listener() as listener:
        # Electron binds the selected port in its own backend process.
        port = listener.getsockname()[1]
    options = (['--notifications'] if args.notifications else ['--popouts'] if args.popouts else
               ['--details'] if args.details else ['--diagnostics'] if args.diagnostics else
               ['--folder-export'] if args.folder_export else ['--app-lock'] if args.app_lock else
               ['--connection-key'] if args.connection_key else ['--shell-hotkey'] if args.shell_hotkey else
               ['--minutes-search'] if args.minutes_search else
               ['--source-contention'] if args.source_contention else
               ['--move-output'] if args.move_output else
               ['--wrapped-gpu', args.wrapped_gpu] if args.wrapped_gpu else [])
    if args.windows_lock_policy:
        options.append('--windows-lock-policy')

    def write_receipt(name, receipt):
        staged = root / f'{name}.tmp'
        with staged.open('x', encoding='utf-8') as stream:
            json.dump(receipt, stream)
        staged.rename(root / f'{name}.json')

    async def publish(index):
        import pywintypes

        pending, message = commits[index - 1]
        try:
            receipt = await publish_fixture_commit(pending, wal, message, index + 1)
        except (OSError, pywintypes.error) as exc:
            # Let the desktop verifier close its child and retain partial evidence on native failure.
            receipt = {'error': f'{type(exc).__name__}: {exc}', 'revision': index + 1}
        write_receipt(f'commit-receipt-{index}', receipt)
        return 'error' not in receipt

    executable = ('--packaged-fixture', args.packaged_fixture) if args.packaged_fixture else ('--electron', args.electron)
    with ExitStack() as source_lock, minutes_fixture(args) if args.minutes_search else nullcontext():
        release_lock = None
        if args.source_contention:
            import msvcrt

            from wechat_decrypt_tool.windows_wal_capture import _lock

            database = wal.with_name(wal.name.removesuffix('-wal'))
            # An inactive SHM sidecar selects the native capture path without a live SQLite owner.
            with database.with_name(database.name + '-shm').open('xb') as shm:
                shm.write(bytes(32 * 1024))
            stream = source_lock.enter_context(database.open('r+b'))
            source_lock.enter_context(_lock(msvcrt.get_osfhandle(stream.fileno()), 0x40000000, exclusive=True))

            def release_lock():
                source_lock.close()
                write_receipt('source-unlocked', {'epoch_ms': time_ns() // 1_000_000})

        suite = nullcontext()
        if args.unified_ai:
            from unified_ai_acceptance import unified_suite
            suite = unified_suite(args.output, manifest, MINUTES_PROFILE_ID, SECONDARY_ACCOUNT)
        async with suite:
            await verify(args, port, executable[0], str(executable[1]), '--desktop-fixture', str(manifest), *options,
                         prepare=prepare if args.notifications else None,
                         publish=publish if not options or args.app_lock or args.popouts or args.details or args.source_contention or args.move_output else None,
                         release_lock=release_lock)
    if args.diagnostics:
        verify_diagnostics_archive(args.output, root)
    if args.move_output:
        from wechat_decrypt_tool.archive_checksums import validate_zip_checksums

        report = json.loads((args.output / 'browser.json').read_bytes())
        latest = report['samples'][-1]
        zip_path = args.output / 'chat.zip'
        with ZipFile(zip_path) as archive:
            verified = validate_zip_checksums(archive)
            message_file, = (name for name in verified if name.endswith('/messages.json'))
            conversation = json.loads(archive.read(message_file))
            assert conversation['account'] == ACCOUNT
            assert json.loads(archive.read('manifest.json'))['exportId'] == report['migration']['exportId']
            messages = conversation['messages']
            assert all(row['conversationUsername'] == PEER for row in messages)
            assert sorted(row['localId'] for row in messages) == list(range(1, 602 + args.revisions))
            assert any(row['id'] == latest['id'] and row['content'] == latest['message'] for row in messages)
        digest = sha256(zip_path.read_bytes()).hexdigest()
        receipt = {'exportId': report['migration']['exportId'], 'sha256': digest, 'verifiedFiles': len(verified),
                   'messageCount': len(messages), 'latestId': latest['id']}
        (args.output / 'archive-verified.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
        print(f"Verified migrated export: {len(messages)} messages, SHA-256 {digest}")


def verify_diagnostics_archive(output, root):
    names = ['manifest.json', 'desktop-events.json', 'backend-diagnostics.json']
    with ZipFile(output / 'diagnostics.zip') as archive:
        assert archive.namelist() == names, archive.namelist()
        assert archive.testzip() is None
        text = [archive.read(name).decode('utf-8') for name in names]
    manifest, desktop, backend = map(json.loads, text)
    assert manifest['files'] == names and manifest['backendIncluded'] is True
    assert not desktop['isPackaged'] and desktop['settings']['perfSamplerEnabled'] is False
    assert backend['status'] == 'available'
    assert all(set(row) == {'stage', 'ok', 'durationMs', 'finishedAtMs'} for row in backend['snapshotSamples'])
    perf = json.loads((output / 'performance.json').read_text(encoding='utf-8'))
    report = json.loads((output / 'browser.json').read_text(encoding='utf-8'))
    assert all(row in backend['snapshotSamples'] for row in perf['backendSnapshotTimings']['snapshotSamples'])
    post_stop = report['diagnostics']['afterStopCommitAtMs']
    assert any(row['stage'] == 'publish' and row['ok'] and row['finishedAtMs'] >= post_stop for row in backend['snapshotSamples'])
    for marker in (ACCOUNT, PEER, BASELINE, 'synthetic live row', root.name):
        assert not any(marker in entry for entry in text), f'Private fixture marker in diagnostics: {marker}'
    (output / 'archive-verified.json').write_text(json.dumps({'files': names, 'crc_valid': True,
        'stage_samples': len(backend['snapshotSamples'])}, indent=2), encoding='utf-8')


def record_mixed_revision(report, revision, message):
    from wechat_decrypt_tool.snapshot_registry import read_current_snapshot

    output = Path(os.environ['WECHAT_TOOL_OUTPUT_DIR'])
    account = output / 'databases' / ACCOUNT
    snapshots = output / 'verified_snapshots'
    pointer, manifest = read_current_snapshot(account)
    retained = len(list(snapshots.glob('generation-*')))
    rows = manifest['db_diagnostics']
    rebuilt = {name for name, row in rows.items() if 'reuse_method' not in row}
    if (pointer['revision'] != revision or len(rows) != 21 or retained != min(3, revision)
            or rebuilt != {'message_0.db', 'session.db'}):
        raise RuntimeError(f'Unexpected mixed publication at revision {revision}: {retained} generations, rebuilt {rebuilt}')
    latest = Path(manifest['account_path'])
    with closing(sqlite3.connect((latest / 'session.db').as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('SELECT summary FROM SessionTable WHERE username=?', (PEER,)).fetchone() == (message,)
    expected = 600 + revision
    with closing(sqlite3.connect((latest / 'message_0.db').as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute(f'SELECT count(*), count(DISTINCT server_id) FROM {TABLE}').fetchone() == (expected, expected)
    with closing(sqlite3.connect((account / 'anti_revoke.db').as_uri() + '?mode=ro', uri=True)) as db:
        assert db.execute('SELECT generation FROM snapshot_archive_state WHERE account=?', (ACCOUNT,)).fetchone() == (latest.parents[1].name,)
        assert db.execute('SELECT count(*), count(DISTINCT server_id) FROM revoked_messages WHERE account=? AND username=?',
                          (ACCOUNT, PEER)).fetchone() == (expected, expected)
    with (report / 'mixed.jsonl').open('a', encoding='utf-8') as stream:
        print(json.dumps({'revision': revision, 'retained': retained, 'messages': expected,
                          'hard_links': sum(r.get('reuse_method') == 'hard_link' for r in rows.values()),
                          'snapshots': storage_usage(snapshots), 'output': storage_usage(output)}), file=stream)


async def serve(args, fixture, *modes, mixed=False):
    import uvicorn
    from fastapi import HTTPException
    from wechat_decrypt_tool.api import app
    from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH

    wal, commits, source_bytes, _, _ = fixture
    last = 0

    @app.get('/__c1_fixture', include_in_schema=False)
    def state():
        return {'account': ACCOUNT, 'peer': PEER, 'source_bytes': source_bytes,
                **({'imageMD5': md5(DETAIL_PORTRAIT).hexdigest()} if args.interactions else {})}

    @app.post('/__c1_fixture/commit', include_in_schema=False)
    async def commit():
        nonlocal last
        if last >= len(commits):
            raise HTTPException(409, 'Synthetic commits exhausted')
        current = SNAPSHOT_REFRESH.status(ACCOUNT)
        if current['phase'] != 'waiting' or current['revision'] != last + 1:
            raise HTTPException(409, f'Watcher is not ready: {current["phase"]}, revision {current["revision"]}, error {current["error"]}')
        if mixed and last:
            record_mixed_revision(args.output, last + 1, commits[last - 1][1])
        path, message = commits[last]
        receipt = await publish_fixture_commit(path, wal, message, last + 2)
        if mixed:
            # Measure from the first commit. A split publication must fail the generation checks.
            second = await publish_fixture_commit(path.with_suffix('.session'), wal.parents[1] / 'session/session.db-wal',
                                                  message, last + 2)
            receipt['sharing_conflicts'] += second['sharing_conflicts']
        last += 1
        return receipt

    # The stock static fallback is the last real route; expose only these two fixture actions before it.
    routes = app.router.routes
    fixture_routes = routes[-2:]
    del routes[-2:]
    ui_route = next(i for i, route in enumerate(routes) if route.name == 'ui')
    routes[ui_route:ui_route] = fixture_routes

    with fixture_listener() as listener:
        port = listener.getsockname()[1]
        # Match the app entry point; dictConfig closes and unregisters the existing file handler.
        config = uvicorn.Config(app, host='127.0.0.1', port=port, access_log=False, log_config=None,
                                timeout_graceful_shutdown=5)
        server = uvicorn.Server(config)
        running = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(600):
                if server.started:
                    break
                if running.done():
                    await running
                    raise RuntimeError('Acceptance server exited before serving the fixture')
                await asyncio.sleep(.05)
            else:
                raise TimeoutError('Acceptance server startup timed out')
            print(f'Serving isolated chat acceptance at http://127.0.0.1:{port}', flush=True)
            await verify(args, port, '--browser', str(args.browser), *modes)
            if last != len(commits):
                raise RuntimeError(f'Browser verified only {last} of {len(commits)} synthetic commits')
            if mixed:
                record_mixed_revision(args.output, last + 1, commits[last - 1][1])
        finally:
            server.should_exit = True
            await running


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ui', type=Path, default=Path('frontend/.output/public'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--playwright', type=Path, required=True)
    runtime = parser.add_mutually_exclusive_group(required=True)
    runtime.add_argument('--browser', type=Path)
    runtime.add_argument('--electron', type=Path, help='use the repository Electron executable and real desktop main process')
    runtime.add_argument('--packaged-fixture', type=Path, help='use only the scratch package built by build_packaged_lock_fixture.cjs')
    extra = parser.add_mutually_exclusive_group()
    extra.add_argument('--notifications', action='store_true', help='exercise popup-only chat notifications in a disposable desktop profile')
    extra.add_argument('--popouts', action='store_true', help='exercise two Electron conversation windows on isolated accounts')
    extra.add_argument('--details', action='store_true', help='exercise the real two-stage conversation drawer')
    extra.add_argument('--matters', action='store_true', help='exercise local matter reminders without desktop notifications')
    extra.add_argument('--mixed', action='store_true', help='time paired message and session WALs on 21 synthetic databases in a browser')
    extra.add_argument('--interactions', action='store_true', help='check private and group draft controls without sending')
    extra.add_argument('--diagnostics', action='store_true', help='exercise B5 capture and select output paths in the Windows dialogs')
    extra.add_argument('--folder-export', action='store_true', help='select a real Windows folder and verify the C2 background export')
    extra.add_argument('--app-lock', action='store_true', help='exercise B6 in a disposable generated-Nuxt desktop profile')
    parser.add_argument('--windows-lock-policy', action='store_true',
                        help='with --app-lock and source Electron, test guarded shortcut input and real 5-minute OS idle instead of cold restart')
    extra.add_argument('--connection-key', action='store_true', help='exercise the saved-key check on generated Nuxt with synthetic encrypted data')
    extra.add_argument('--shell-hotkey', action='store_true', help='exercise B2 with guarded Windows input and a disposable foreground window')
    extra.add_argument('--minutes-search', action='store_true', help='make both minutes formats from a real type-only search')
    extra.add_argument('--source-contention', action='store_true', help='hold the native SQLite PENDING lock on the fixture source')
    extra.add_argument('--move-output', action='store_true', help='move only the disposable output and verify its snapshot and queued ZIP after restart')
    extra.add_argument('--wrapped-gpu', choices=('default', 'enabled'), help='sample the real annual report in a fresh Electron process')
    parser.add_argument('--unified-ai', action='store_true', help='with --minutes-search, exercise model routing, trials and held work on two synthetic accounts')
    parser.add_argument('--minutes-model-url', help='with --minutes-search, opt into genuine inference at http://127.0.0.1:<port>/v1')
    parser.add_argument('--minutes-model', help='served OpenAI-compatible model ID for genuine minutes inference')
    minutes_case = parser.add_mutually_exclusive_group()
    minutes_case.add_argument('--minutes-long', action='store_true', help='exercise long Chinese minutes against an 8192-token real model')
    minutes_case.add_argument('--minutes-undecided', action='store_true', help='require no decision or task for an open question')
    parser.add_argument('--revisions', type=int, default=5)
    parser.add_argument('--cold-mib', type=int, default=384)
    parser.add_argument('--temp-parent', type=Path)
    args = parser.parse_args()
    for name in ('ui', 'output', 'temp_parent', 'playwright', 'electron', 'browser', 'packaged_fixture'):
        if getattr(args, name) is not None:
            setattr(args, name, getattr(args, name).resolve())
    desktop = args.electron or args.packaged_fixture
    if os.name != 'nt' or args.revisions < 1 or args.cold_mib < 1:
        parser.error('requires Windows, --revisions >= 1 and --cold-mib >= 1')
    if (args.notifications or args.popouts) and (not desktop or args.revisions != 2):
        parser.error('--notifications and --popouts require --electron or --packaged-fixture and --revisions 2')
    if (args.details or args.diagnostics) and (not args.electron or args.revisions != 2):
        parser.error('--details and --diagnostics require --electron and --revisions 2')
    if args.folder_export and not args.electron:
        parser.error('--folder-export requires --electron')
    if args.app_lock and (not desktop or args.revisions != 1):
        parser.error('--app-lock requires --electron or --packaged-fixture and --revisions 1')
    if args.windows_lock_policy and not (args.app_lock and args.electron):
        parser.error('--windows-lock-policy requires --app-lock and --electron')
    if args.packaged_fixture and not (args.app_lock or args.notifications or args.popouts):
        parser.error('--packaged-fixture requires --app-lock, --notifications or --popouts')
    if args.connection_key and (not args.electron or args.revisions != 1):
        parser.error('--connection-key requires --electron and --revisions 1')
    if args.shell_hotkey and (not args.electron or args.revisions != 1):
        parser.error('--shell-hotkey requires --electron and --revisions 1')
    if args.unified_ai and (not args.minutes_search or args.minutes_model_url or args.minutes_model):
        parser.error('--unified-ai requires --minutes-search and synthetic loopback services only')
    if args.minutes_search and (not args.electron or args.revisions != 1):
        parser.error('--minutes-search requires --electron and --revisions 1')
    if (args.minutes_long or args.minutes_undecided) and not (args.minutes_search and args.minutes_model_url and args.minutes_model):
        parser.error('real minutes cases require --minutes-search, --minutes-model-url, and --minutes-model')
    if args.minutes_model_url is not None or args.minutes_model is not None:
        if not args.minutes_search or args.minutes_model_url is None or args.minutes_model is None:
            parser.error('--minutes-model-url and --minutes-model must be supplied together with --minutes-search')
        local = re.fullmatch(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1', args.minutes_model_url)
        if not local or int(local[1]) > 65535:
            parser.error('--minutes-model-url must be http://127.0.0.1:<port>/v1 with an explicit port from 1 to 65535')
        if not args.minutes_model or args.minutes_model.strip() != args.minutes_model or any(ord(ch) < 32 or ord(ch) == 127 for ch in args.minutes_model):
            parser.error('--minutes-model must be a nonempty model ID without surrounding whitespace or control characters')
    if args.source_contention and (not args.electron or args.revisions != 1):
        parser.error('--source-contention requires --electron and --revisions 1')
    if args.move_output and (not args.electron or args.revisions != 1):
        parser.error('--move-output requires --electron and --revisions 1')
    if args.wrapped_gpu and (not args.electron or args.revisions != 1):
        parser.error('--wrapped-gpu requires --electron and --revisions 1')
    if args.matters and not args.browser:
        parser.error('--matters requires --browser and does not start native notifications')
    if args.mixed and not args.browser:
        parser.error('--mixed requires --browser')
    if args.interactions and (not args.browser or args.revisions != 1):
        parser.error('--interactions requires --browser and --revisions 1')
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error('--output must be a new directory with an existing parent')
    if (not args.packaged_fixture and not (args.ui / 'index.html').is_file()) or not (desktop or args.browser).is_file() or not args.playwright.is_dir():
        parser.error('build the UI and pass existing Playwright and executable paths')
    if args.electron and args.electron != (Path(__file__).resolve().parents[1] / 'desktop/node_modules/electron/dist/electron.exe').resolve():
        parser.error('--electron must point to this checkout’s development Electron, not an installed app')
    with TemporaryDirectory(prefix='xwechat-c1-chat-', dir=args.temp_parent) as directory:
        try:
            root = Path(directory)
            fixture = seed(root, args, minutes_search=args.minutes_search, interactions=args.interactions, mixed=args.mixed,
                           unified_ai=args.unified_ai)
            if args.move_output:
                # The fixture parent must not pin output/logs during the desktop's Windows rename.
                logging.shutdown()
            modes = ['--' + name for name in ('matters', 'interactions') if getattr(args, name)]
            asyncio.run(verify_desktop(args, root, fixture) if desktop else serve(args, fixture, *modes, mixed=args.mixed))
        finally:
            logging.shutdown()


if __name__ == '__main__':
    main()
