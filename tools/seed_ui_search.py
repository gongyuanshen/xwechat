"""Build the U0 offline acceptance profile. Never open an existing output directory."""
import argparse
from base64 import b64decode
from contextlib import closing
from datetime import datetime, timezone
from hashlib import md5, sha256
import json
import os
from pathlib import Path
import sqlite3

if __package__:
    from .serve_snapshot_chat_acceptance import DETAIL_PORTRAIT
else:
    from serve_snapshot_chat_acceptance import DETAIL_PORTRAIT


A, B, NOTES = 'wxid_ui_a', 'wxid_ui_b', 'wxid_ui_notes'
PEER, OTHER, SECOND = 'wxid_linzhou', 'wxid_design', 'wxid_ui_b_peer'
DATE = '2025-06-18'
EPOCH = int(datetime(2025, 6, 18, 10, tzinfo=timezone.utc).timestamp())
POST = 9007199254740993
SAMPLE = '松针-青瓦.txt'
# Padded 150 x 100 text card; keep both glyphs fully visible in the message thumbnail.
CARD = b64decode(
    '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'
    'AAAAAElFTkSuQmCC'
)


def table(username):
    return 'Msg_' + md5(username.encode()).hexdigest()


def anchor(username, number):
    return f'message_0:{table(username)}:{number}'


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def _messages(root, account):
    directory = root / 'databases' / account
    media = directory / 'synthetic'
    files = media / 'msg' / 'file' / '2025-06'
    files.mkdir(parents=True)
    # Only the synthetic media root is bound. There is no live database to refresh.
    _write(directory / '_source.json', {'wxid_dir': str(media)})
    _write(directory / 'account.json', {'username': account, 'nickname': '合成测试 ' + account[-1].upper()})
    names = {PEER: '林舟', OTHER: '设计小组'} if account == A else {SECOND: '另一组 B'}
    if account == A:
        names.update({f'wxid_peer_{i:03}': f'合成联系人 {i:03} · 项目协作与反馈' for i in range(32)})
    expected = []
    with (closing(sqlite3.connect(directory / 'message_0.db')) as db, db,
          closing(sqlite3.connect(directory / 'session.db')) as sessions, sessions,
          closing(sqlite3.connect(directory / 'contact.db')) as contacts, contacts,
          closing(sqlite3.connect(directory / 'general.db')) as general, general,
          closing(sqlite3.connect(directory / 'hardlink.db')) as links, links):
        db.execute('CREATE TABLE Name2Id (user_name TEXT NOT NULL)')
        db.executemany('INSERT INTO Name2Id VALUES (?)', [(user,) for user in (account, *names)])
        sessions.execute('''CREATE TABLE SessionTable (username TEXT, unread_count INTEGER, is_hidden INTEGER,
            summary TEXT, draft TEXT, last_timestamp INTEGER, sort_timestamp INTEGER, last_msg_type INTEGER,
            last_msg_sub_type INTEGER, last_msg_locald_id INTEGER, last_msg_sender TEXT, last_sender_display_name TEXT)''')
        contacts.execute('''CREATE TABLE contact (username TEXT, remark TEXT, nick_name TEXT, alias TEXT,
            big_head_url TEXT, small_head_url TEXT, type INTEGER, local_type INTEGER, flag INTEGER)''')
        general.execute('''CREATE TABLE FMessageTable (user_name_, type_, timestamp_, encrypt_user_name_,
            content_, is_sender_, ticket_, scene_, fmessage_detail_buf_, remark_, label_ids_)''')
        general.execute('CREATE TABLE SearchRecent (username, query, score, last_click_time)')
        general.execute('CREATE TABLE brand_search_record (keyword, pay_load_, create_time)')
        general.execute('CREATE TABLE websearch_record (keyword, pay_load_, create_time)')
        if account == A:
            general.execute("INSERT INTO SearchRecent VALUES (?, '林舟', 1, ?)", (PEER, EPOCH))
        links.execute('''CREATE TABLE file_hardlink_info (md5 TEXT, dir1 INTEGER, dir2 INTEGER,
            file_name TEXT, file_size INTEGER, modify_time INTEGER)''')
        for user, name in names.items():
            db.execute(f'''CREATE TABLE {table(user)} (local_id INTEGER PRIMARY KEY, server_id INTEGER,
                local_type INTEGER, create_time INTEGER, sort_seq INTEGER, is_sender INTEGER, real_sender_id INTEGER,
                message_content TEXT, compress_content BLOB, packed_info_data BLOB)''')
            contacts.execute("INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)", (user, name))
        if account == A:
            contacts.executemany("INSERT INTO contact VALUES (?,'',?,'','','',3,1,3)",
                                 [(f'wxid_peer_{i:03}', f'合成联系人 {i:03}') for i in range(32, 120)])
            contacts.execute("INSERT INTO contact VALUES ('wxid_twin','松针项目组','林舟','','','',3,1,3)")

        def message(user, number, kind, body, timestamp):
            sender = list(names).index(user) + 2
            db.execute(f'INSERT INTO {table(user)} VALUES (?,?,?,?,?,0,?,?,NULL,NULL)',
                       (number, sender * 100000 + number, kind, timestamp, number, sender, body))

        def document(user, number, name, body, timestamp):
            data = body.encode()
            digest = md5(data).hexdigest()
            physical = f'{number}.txt'
            (files / physical).write_bytes(data)
            links.execute('INSERT INTO file_hardlink_info VALUES (?,0,0,?,?,?)', (digest, physical, len(data), timestamp))
            message(user, number, (6 << 32) | 49, f'<msg><appmsg><title>{name}</title><type>6</type>'
                    f'<appattach><totallen>{len(data)}</totallen><fileext>txt</fileext></appattach>'
                    f'<md5>{digest}</md5></appmsg></msg>', timestamp)

        for rank in range(1, 46 if account == A else 2):
            user = (PEER if rank % 2 else OTHER) if account == A else SECOND
            name = '青杉-清单.txt' if rank in (1, 2) else f'青杉-{rank:02}.txt'
            number = 100 - rank
            timestamp = EPOCH - rank * 60
            document(user, number, name, f'{account} · {user} · 第 {rank} 份交接单', timestamp)
            expected.append(dict(rank=rank, account=account, username=user, id=anchor(user, number), name=name,
                                 timestamp=timestamp, fields=['filename'], target='/chat'))
        if account == A:
            document(PEER, 101, SAMPLE, '松针项目，白桦负责记录。', EPOCH + 1)
            message(PEER, 102, 1, '定了，用松针方案。林舟在周五前提交清单。', EPOCH + 2)
            for number, data in [(103, CARD), (104, DETAIL_PORTRAIT)]:
                digest = md5(data).hexdigest()
                folder = directory / 'resource' / digest[:2]
                folder.mkdir(parents=True, exist_ok=True)
                (folder / f'{digest}.png').write_bytes(data)
                message(OTHER, number, 3, f'<msg><img md5="{digest}"/></msg>', EPOCH + number - 100)
        for i, (user, name) in enumerate(names.items()):
            latest = EPOCH + 10 + i if i < 2 else EPOCH - i * 86400
            message(user, 110, 1, '收到，周五见。', latest)
            sessions.execute("INSERT INTO SessionTable VALUES (?,0,0,?,'',?,?,1,0,110,?,?)",
                             (user, '收到，周五见。', latest, latest, user, name))
        with closing(sqlite3.connect(directory / 'head_image.db')) as avatars, avatars:
            avatars.execute('CREATE TABLE head_image (username TEXT, md5 TEXT, image_buffer BLOB, update_time INTEGER)')
            users = [account, *(row[0] for row in contacts.execute('SELECT username FROM contact'))]
            avatars.executemany('INSERT INTO head_image VALUES (?,?,?,?)',
                                [(user, md5(DETAIL_PORTRAIT).hexdigest(), DETAIL_PORTRAIT, EPOCH) for user in users])
    return expected


def _archives(directory):
    with closing(sqlite3.connect(directory / 'favorite.db')) as favorites, favorites:
        favorites.execute('''CREATE TABLE fav_db_item (local_id INTEGER PRIMARY KEY, server_id INTEGER, type INTEGER,
            update_time INTEGER, content TEXT, source_id TEXT, sync_status INTEGER, upload_status INTEGER,
            fromusr TEXT, realchatname TEXT)''')
        for i in range(125):
            title = '松针配色参考' if not i else f'收藏卡片 {i}'
            favorites.execute("INSERT INTO fav_db_item VALUES (?,?,1,?,?,'',0,0,?,'')",
                              (i + 1, 6001 + i, EPOCH + i, f'<favitem><title>{title}</title><desc>调色记录 {i}</desc></favitem>', PEER))
    with closing(sqlite3.connect(directory / 'sns.db')) as moments, moments:
        moments.execute('CREATE TABLE SnsTimeLine (tid INTEGER PRIMARY KEY, user_name TEXT, content TEXT)')
        for i in range(125):
            text = '松针系列的第一张海报' if not i else f'合成动态 {i}'
            moments.execute('INSERT INTO SnsTimeLine VALUES (?,?,?)', (POST + i, PEER,
                            f'<TimelineObject><username>{PEER}</username><createTime>{EPOCH+i}</createTime>'
                            f'<contentDesc>{text}</contentDesc><ContentObject><contentStyle>2</contentStyle></ContentObject></TimelineObject>'))


def seed(output):
    output.mkdir(parents=True, exist_ok=False)
    return seed_empty(output)


def seed_empty(output):
    if any(output.iterdir()) or (output.parent / 'expected.json').exists():
        raise FileExistsError(f'Not an empty acceptance profile: {output}')
    from wechat_decrypt_tool.ai.storage import AIStore
    from wechat_decrypt_tool.ai.agent_tools import attachment_message_signature, normalize
    from wechat_decrypt_tool.attachment_service import attachment_key
    from wechat_decrypt_tool.chat_search_index import _build_worker, get_chat_search_index_db_path, get_chat_search_index_status
    from wechat_decrypt_tool.library_service import LibraryService

    expected = {'date': DATE, '青杉': {name: _messages(output, name) for name in (A, B)}, '松针': {
        'chat': [anchor(PEER, 102), ['content'], '/chat'],
        'documents': [anchor(PEER, 101), ['filename', 'extracted_text'], '/chat'],
        'contacts': ['wxid_twin', ['remark'], '/contacts'],
        'ocr': [anchor(OTHER, 103), ['extracted_text'], '/chat'],
        'notes': ['note-' + A, ['title'], '/library'],
        'favorites': ['1:6001', ['title'], '/favorites'],
        'sns': [str(POST), ['contentDesc'], '/sns']},
        'owner': A, 'unrecognized': anchor(OTHER, 104), 'notes_only': NOTES,
        'ocr_image_sha256': sha256(CARD).hexdigest(),
        'before_extraction': {'松针': ['filename'], '白桦': [], '青瓦 白桦': []},
        'missing': {B: ['favorites', 'sns']}}
    directory = output / 'databases' / A
    _archives(directory)
    _write(output.parent / 'expected.json', expected)
    for name in (A, B):
        path = output / 'databases' / name
        _build_worker(path, rebuild=True)
        status = get_chat_search_index_status(path)['index']
        if not status['ready']:
            raise RuntimeError(status['build'])
    store = AIStore(output / 'ai')
    with store.connection() as records:
        for account in (A, NOTES):
            info = dict(account=account, created_at=EPOCH, updated_at=EPOCH)
            LibraryService.put(records, 'library_folder', dict(info, id='folder-' + account, name='项目资料'))
            LibraryService.put(records, 'library_item', dict(info, id='note-' + account, kind='message',
                folder_id='folder-' + account, title='松针项目会议纪要' if account == A else '松针 · 仅有资料',
                content='离线保存的会议记录', notes='记得交接', tags=['项目'], verified=False, report=None,
                source={'username': PEER, 'anchor': anchor(PEER, 1), 'text': '离线保存的会议记录',
                        'sender': PEER, 'create_time': EPOCH, 'render_type': 'text'}))
        with closing(sqlite3.connect(get_chat_search_index_db_path(directory))) as db:
            raw, = db.execute("SELECT payload_json FROM message_fts WHERE username=? AND local_id=103", (OTHER,)).fetchone()
        message = json.loads(raw)
        if message['id'] != anchor(OTHER, 103) or message['imageMd5'] != md5(CARD).hexdigest():
            raise ValueError('Image fixture provenance mismatch')
        cached = dict(text='松针', complete=True, status='complete', version=2, file_hash=expected['ocr_image_sha256'],
                      extraction_method='local_ocr', ocr_units=1, ocr_engine='synthetic-cached-no-inference',
                      username=OTHER, anchor=message['id'], message_signature=attachment_message_signature(normalize(A, OTHER, message)))
        records.execute('INSERT INTO records VALUES (?,?,?,?,?)',
                        ('local_media_text', attachment_key(A, OTHER, message['id']), A, json.dumps(cached), EPOCH))
    return expected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path, help='new profile directory')
    parser.add_argument('--serve', type=Path, metavar='UI', help='serve a generated Nuxt directory on a private loopback port')
    args = parser.parse_args()
    root = args.profile.resolve()
    root.mkdir(parents=True, exist_ok=False)
    for key in list(os.environ):
        if key.startswith('WECHAT_TOOL_'):
            del os.environ[key]
    os.environ.update(WECHAT_TOOL_OUTPUT_DIR=str(root / 'output'), WECHAT_TOOL_DATA_DIR=str(root),
                      WECHAT_TOOL_ENV_FILE=str(root / 'backend.env'))
    if args.serve:
        os.environ['WECHAT_TOOL_UI_DIR'] = str(args.serve.resolve())
    seed(root / 'output')
    if args.serve:
        import uvicorn
        from serve_snapshot_chat_acceptance import fixture_listener
        from wechat_decrypt_tool.api import app
        with fixture_listener() as sock:
            port = sock.getsockname()[1]
            _write(root / 'server.json', {'port': port, 'pid': os.getpid()})
            uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, access_log=False, log_config=None)).run(sockets=[sock])
