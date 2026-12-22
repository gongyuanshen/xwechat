"""Streaming projections of already-normalized chat messages for local ZIP exports."""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime
import json
from typing import Literal


ExportFormat = Literal['json', 'txt', 'html', 'excel', 'weclone_csv', 'compact_json', 'chatlab_jsonl']
ZIP_ONLY_CHAT_FORMATS = frozenset({'weclone_csv', 'compact_json', 'chatlab_jsonl'})


def validate_chat_export_format(
    format: str, output_mode: str, *, allow_process_key_extract: bool, directory_layout: str | None,
) -> None:
    if format not in {'json', 'txt', 'html', 'excel'} | ZIP_ONLY_CHAT_FORMATS:
        raise ValueError(f'Unsupported export format: {format}')
    if format in ZIP_ONLY_CHAT_FORMATS:
        if output_mode != 'zip':
            raise ValueError('WeClone CSV、精简 JSON 和 JSONL（流式）仅支持 ZIP 全量导出。')
        if allow_process_key_extract:
            raise ValueError('WeClone CSV、精简 JSON 和 JSONL（流式）仅使用已有的本地媒体密钥。')
    if format == 'weclone_csv' and directory_layout is not None:
        raise ValueError('WeClone CSV 使用固定目录布局，请移除自定义布局后重新创建任务。')


# WeClone uses these labels as text, conversation boundaries, or skipped rows.
_WECLONE_TYPES = {
    'text': '文本', 'image': '图片', 'video': '视频', 'voice': '语音',
    'chatHistory': '合并转发的聊天记录', 'link': '(分享)卡片式链接', 'emoji': '动画表情',
    'location': '位置', 'file': '文件', 'quote': '引用回复', 'transfer': '转账',
    'system': '系统通知', 'voip': '语音通话',
}
_MEDIA_TYPES = {'image', 'video', 'voice', 'file', 'emoji'}


class WeCloneCsvWriter:
    def __init__(self, stream, *, room: str, privacy: bool):
        self.csv = csv.writer(stream)
        self.csv.writerow(('id', 'MsgSvrID', 'type_name', 'is_sender', 'talker', 'room_name', 'msg', 'src', 'CreateTime', 'is_forward'))
        self.room = room
        self.privacy = privacy
        self.count = 0

    def append(self, message: dict) -> None:
        self.count += 1
        render_type = message['renderType']
        revoked = message.get('isRevoked', False)
        label = '消息撤回' if revoked else _WECLONE_TYPES.get(render_type, '未知')
        primary = ''
        if not (self.privacy or revoked) and render_type in _MEDIA_TYPES:
            primary = next((item['path'] for item in message.get('offlineMedia', ()) if item['kind'] == render_type), '')
        self.csv.writerow((
            self.count, str(self.count if self.privacy else message['serverId']), label, int(message['isSent']),
            message['senderUsername'], self.room, label if revoked else message['content'], primary,
            datetime.fromtimestamp(message['createTime']).strftime('%Y-%m-%d %H:%M:%S'),
            render_type == 'chatHistory',
        ))

    def finish(self) -> str:
        return f'messages_0_{self.count}.csv'


def _compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class CompactJsonWriter:
    _REPEATED = frozenset({'senderUsername', 'senderDisplayName', 'senderAvatarPath', 'conversationUsername', 'isGroup',
                           'createTimeText'})

    def __init__(self, stream, *, metadata: dict, privacy: bool):
        self.stream = stream
        self.stream.write(_compact_json({**metadata, 'format': 'compact_json'})[:-1] + ',"messages":[')
        self.privacy = privacy
        self.sender_ids: dict[str, int] = {}
        self.senders: dict[str, dict] = {}
        self.by_type: Counter = Counter()
        self.count = self.sent = 0
        self.first_time = self.last_time = None

    def append(self, message: dict) -> None:
        username = message['senderUsername']
        if username not in self.sender_ids:
            sender_id = len(self.sender_ids) + 1
            self.sender_ids[username] = sender_id
            entry = {'username': username, 'displayName': message['senderDisplayName'], 'messageCount': 0}
            if not self.privacy and message.get('senderAvatarPath'):
                entry['avatarPath'] = message['senderAvatarPath']
            self.senders[str(sender_id)] = entry
        sender_id = self.sender_ids[username]
        self.senders[str(sender_id)]['messageCount'] += 1
        self.by_type[message['renderType']] += 1
        self.sent += int(message['isSent'])
        time = message['createTime']
        self.first_time = time if self.first_time is None else min(self.first_time, time)
        self.last_time = time if self.last_time is None else max(self.last_time, time)

        if self.privacy:
            row = {key: message[key] for key in ('createTime', 'type', 'renderType', 'isSent', 'content')}
            row['id'] = self.count + 1
            if message.get('isRevoked'):
                row['isRevoked'] = True
        else:
            row = {key: value for key, value in message.items()
                   if key not in self._REPEATED and value not in ('', None, [], {})}
            row['serverId'] = str(message['serverId'])
            if 'quoteServerId' in row:
                row['quoteServerId'] = str(row['quoteServerId'])
        row['sender'] = sender_id
        if self.count:
            self.stream.write(',')
        self.stream.write(_compact_json(row))
        self.count += 1

    def finish(self) -> str:
        stats = {'messageCount': self.count, 'sentCount': self.sent, 'receivedCount': self.count - self.sent,
                 'byType': dict(self.by_type), 'firstMessageAt': self.first_time, 'lastMessageAt': self.last_time}
        self.stream.write('],"senders":' + _compact_json(self.senders) + ',"relationshipStats":' + _compact_json(stats) + '}\n')
        return 'messages.compact.json'


def _jsonl_line(value) -> str:
    return _compact_json(value).replace('\u2028', '\\u2028').replace('\u2029', '\\u2029') + '\n'


def _relative_archive_path(path: str) -> str:
    normalized = str(path or '').replace('\\', '/').strip()
    if not normalized or normalized.startswith('/') or ':' in normalized.split('/', 1)[0]:
        raise ValueError(f'Attachment path must be archive-relative: {path!r}')
    if '..' in normalized.split('/'):
        raise ValueError(f'Attachment path must not traverse parent directories: {path!r}')
    return normalized


class ChatLabJsonlWriter:
    _OMIT = frozenset({
        'id', 'localId', 'serverId', 'sortSeq', 'createTime', 'createTimeText', 'type', 'renderType',
        'isSent', 'content', 'senderUsername', 'senderDisplayName', 'senderAvatarPath',
        'conversationUsername', 'isGroup', 'offlineMedia', '_mediaRefs', '_mediaUsername',
        'imageMd5Candidates', 'imageFileIdCandidates', 'isRevoked', 'revokeTime',
        'voiceTranscript', 'voiceTranscriptStatus', 'voiceTranscriptError',
        'voiceTranscriptLanguage', 'voiceTranscriptModel',
    })
    _STRING_IDS = frozenset({'quoteServerId', 'objectId', 'objectNonceId', 'transferId'})

    def __init__(self, stream, *, metadata: dict, privacy: bool):
        self.stream = stream
        self.privacy = bool(privacy)
        self.count = 0
        self.media_ref_count = 0
        if self.privacy:
            conv = metadata.get('conversation') if isinstance(metadata.get('conversation'), dict) else {}
            header_meta = {
                **metadata,
                'account': 'hidden',
                'conversation': {
                    'username': '',
                    'displayName': '已隐藏',
                    'avatarPath': '',
                    'isGroup': bool(conv.get('isGroup')),
                },
            }
        else:
            header_meta = dict(metadata)
            conv = header_meta.get('conversation')
            if isinstance(conv, dict) and conv.get('avatarPath'):
                header_meta['conversation'] = {**conv, 'avatarPath': _relative_archive_path(conv['avatarPath'])}
        header = {
            **header_meta,
            'recordType': 'header',
            'format': 'chatlab_jsonl',
            'privacyMode': self.privacy,
        }
        self.stream.write(_jsonl_line(header))

    def _format_attachments(self, message: dict) -> list[dict]:
        raw_refs = message.get('_mediaRefs')
        attachments: list[dict] = []
        if raw_refs is not None:
            for ref in raw_refs:
                ref_seq = int(ref['refSeq'])
                if ref_seq > self.media_ref_count:
                    self.media_ref_count = ref_seq
                status = str(ref.get('status') or 'archived')
                if status == 'missing':
                    entry: dict = {
                        'refSeq': ref_seq,
                        'kind': str(ref['kind']),
                        'status': 'missing',
                        'path': None,
                        'id': str(ref.get('id') or ''),
                        'missingIndex': int(ref['missingIndex']),
                        'stage': str(ref.get('stage') or 'resolve'),
                        'reasonCode': str(ref.get('reasonCode') or 'SOURCE_NOT_FOUND'),
                    }
                    if ref.get('errorCode'):
                        entry['errorCode'] = str(ref['errorCode'])
                    if ref.get('errorText'):
                        entry['errorText'] = str(ref['errorText'])
                    attachments.append(entry)
                else:
                    entry = {
                        'refSeq': ref_seq,
                        'kind': str(ref['kind']),
                        'status': 'archived',
                        'path': _relative_archive_path(ref['path']),
                    }
                    for key in ('md5', 'fileId', 'title'):
                        if ref.get(key):
                            entry[key] = str(ref[key])
                    if ref.get('serverId'):
                        entry['serverId'] = str(ref['serverId'])
                    attachments.append(entry)
            return attachments

        for item in message.get('offlineMedia') or ():
            self.media_ref_count += 1
            entry = {
                'refSeq': self.media_ref_count,
                'kind': str(item['kind']),
                'status': 'archived',
                'path': _relative_archive_path(item['path']),
            }
            for key in ('md5', 'fileId', 'title'):
                if item.get(key):
                    entry[key] = str(item[key])
            if item.get('serverId'):
                entry['serverId'] = str(item['serverId'])
            attachments.append(entry)
        return attachments

    def append(self, message: dict) -> None:
        self.count += 1
        is_sent = bool(message['isSent'])
        create_time = int(message['createTime'])
        direction = 'out' if is_sent else 'in'

        if self.privacy:
            row: dict = {
                'recordType': 'message',
                'seq': self.count,
                'id': str(self.count),
                'direction': direction,
                'isSent': is_sent,
                'timestamp': create_time,
                'createTime': create_time,
                'type': message['type'],
                'renderType': message['renderType'],
                'sender': {
                    'username': str(message.get('senderUsername') or ('me' if is_sent else 'other')),
                    'displayName': str(message.get('senderDisplayName') or ('我' if is_sent else '对方')),
                },
                'content': str(message.get('content') or ''),
            }
            if message.get('isRevoked'):
                row['isRevoked'] = True
            self.stream.write(_jsonl_line(row))
            return

        sender: dict[str, str] = {
            'username': str(message.get('senderUsername') or ''),
            'displayName': str(message.get('senderDisplayName') or ''),
        }
        if message.get('senderAvatarPath'):
            sender['avatarPath'] = _relative_archive_path(message['senderAvatarPath'])

        row = {
            'recordType': 'message',
            'seq': self.count,
            'id': str(message.get('id') or self.count),
            'serverId': str(message['serverId']),
            'direction': direction,
            'isSent': is_sent,
            'timestamp': create_time,
            'createTime': create_time,
            'type': message['type'],
            'renderType': message['renderType'],
            'sender': sender,
            'content': str(message.get('content') or ''),
        }
        if message.get('localId') is not None:
            row['localId'] = message['localId']
        if message.get('sortSeq') is not None:
            row['sortSeq'] = str(message['sortSeq'])
        if message.get('createTimeText'):
            row['createTimeText'] = str(message['createTimeText'])
        if message.get('isRevoked'):
            row['isRevoked'] = True
            if message.get('revokeTime'):
                row['revokeTime'] = int(message['revokeTime'])

        for key, value in message.items():
            if key in self._OMIT or key.startswith('_') or value in ('', None, [], {}):
                continue
            row[key] = str(value) if key in self._STRING_IDS else value

        transcript_status = str(message.get('voiceTranscriptStatus') or '')
        if transcript_status in {'success', 'error'} or message.get('voiceTranscript'):
            for key in (
                'voiceTranscript', 'voiceTranscriptStatus', 'voiceTranscriptError',
                'voiceTranscriptLanguage', 'voiceTranscriptModel',
            ):
                if message.get(key):
                    row[key] = message[key]

        attachments = self._format_attachments(message)
        if attachments:
            row['attachments'] = attachments

        self.stream.write(_jsonl_line(row))

    def finish(self) -> str:
        return 'messages.jsonl'
