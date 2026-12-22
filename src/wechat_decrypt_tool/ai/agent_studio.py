"""Immutable, account-bound communication preferences, not executable prompts."""
import json
import re
import time
import uuid
from typing import Literal

from pydantic import Field, ValidationError, field_validator

from .insight_live import digest
from .insight_schemas import Nonblank, StrictModel

TEMPLATE_VERSION = 1
MAX_TEMPLATE_BYTES = 64 * 1024
_NONCE_RE = re.compile(r'^[0-9a-f]{32}$')


class Specialist(StrictModel):
    title: Nonblank = Field(max_length=48)
    relationship: Nonblank = Field(max_length=160)
    goal: Nonblank = Field(max_length=400)
    boundaries: Nonblank = Field(max_length=400)
    approval: Literal['preview', 'manual', 'review']


class SpecialistTemplate(StrictModel):
    template_version: Literal[1]
    title: Nonblank = Field(max_length=48)
    relationship: Nonblank = Field(max_length=160)
    goal: Nonblank = Field(max_length=400)
    boundaries: Nonblank = Field(max_length=400)
    approval: Literal['preview', 'manual', 'review']

    @field_validator('template_version', mode='before')
    @classmethod
    def reject_bool_version(cls, value):
        if type(value) is not int or value != TEMPLATE_VERSION:
            raise ValueError('模板版本必须为整数 1')
        return value


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'模板包含重复字段（{key}），已拒绝导入')
        result[key] = value
    return result


def _reject_nonstandard_constant(token):
    raise ValueError(f'模板包含非法数值（{token}），已拒绝导入')


def _read(row, account):
    if row is None:
        raise ValueError('当前账号的沟通专员不存在')
    try:
        raw = json.loads(row['body'])
    except (TypeError, json.JSONDecodeError):
        raise ValueError('沟通专员配置损坏') from None
    if not isinstance(raw, dict):
        raise ValueError('沟通专员配置损坏')
    nonce = None
    if 'import_nonce' in raw:
        nonce = raw['import_nonce']
        if not isinstance(nonce, str) or not _NONCE_RE.fullmatch(nonce):
            raise ValueError('沟通专员配置损坏')
        payload = {k: v for k, v in raw.items() if k != 'import_nonce'}
    else:
        payload = raw
    try:
        fields = Specialist.model_validate(payload).model_dump()
    except ValidationError:
        raise ValueError('沟通专员配置损坏') from None
    expected = digest([account, fields, nonce])[:32] if nonce is not None else digest([account, fields])[:32]
    if expected != row['id']:
        raise ValueError('沟通专员配置与保存版本不一致')
    return dict(id=row['id'], **fields)


def _get(db, account, specialist_id):
    row = db.execute("SELECT id,body FROM records WHERE kind='agent_specialist' AND account=? AND id=?",
                     (account, specialist_id)).fetchone()
    return _read(row, account)


def resolve(store, account: str, specialist_id: str):
    with store.connection() as db:
        return _get(db, account, specialist_id)


def specialists(store, account):
    with store.connection() as db:
        return [_read(row, account) for row in db.execute(
            "SELECT id,body FROM records WHERE kind='agent_specialist' AND account=? ORDER BY updated DESC", (account,))]


def export_template(store, account: str, specialist_id: str) -> dict:
    spec = resolve(store, account, specialist_id)
    template = SpecialistTemplate(
        template_version=TEMPLATE_VERSION,
        title=spec['title'],
        relationship=spec['relationship'],
        goal=spec['goal'],
        boundaries=spec['boundaries'],
        approval=spec['approval'],
    )
    return template.model_dump()


def parse_template(raw: bytes | str | dict) -> SpecialistTemplate:
    if isinstance(raw, bytes):
        if len(raw) > MAX_TEMPLATE_BYTES:
            raise ValueError('模板文件体积超出限制，已拒绝导入')
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ValueError('模板文件不是有效的 UTF-8 JSON，已拒绝导入') from None
        try:
            data = json.loads(
                text,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_nonstandard_constant,
            )
        except json.JSONDecodeError:
            raise ValueError('模板文件损坏或不是有效的 JSON 格式，已拒绝导入') from None
    elif isinstance(raw, str):
        if len(raw.encode('utf-8')) > MAX_TEMPLATE_BYTES:
            raise ValueError('模板文件体积超出限制，已拒绝导入')
        try:
            data = json.loads(
                raw,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_nonstandard_constant,
            )
        except json.JSONDecodeError:
            raise ValueError('模板文件损坏或不是有效的 JSON 格式，已拒绝导入') from None
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError('模板内容必须为 JSON 对象，已拒绝导入')

    if not isinstance(data, dict):
        raise ValueError('模板内容必须为 JSON 对象，已拒绝导入')

    try:
        return SpecialistTemplate.model_validate(data)
    except ValidationError as exc:
        extra_keys = sorted({
            str(err['loc'][0])
            for err in exc.errors()
            if err.get('type') == 'extra_forbidden' and err.get('loc')
        })
        if extra_keys:
            raise ValueError(f"模板包含不允许的额外字段（{'、'.join(extra_keys)}），已拒绝导入") from None
        version_err = any(err.get('loc') == ('template_version',) for err in exc.errors())
        if version_err:
            raise ValueError('模板版本不受支持或缺失（仅支持 template_version=1），已拒绝导入') from None
        raise ValueError('模板字段缺失、类型无效或长度超出限制，已拒绝导入') from None


def preview_import(store, account: str, raw: bytes | str | dict) -> dict:
    template = parse_template(raw)
    existing = specialists(store, account)
    target_title = template.title.strip()
    matches = [item for item in existing if item['title'].strip() == target_title]
    return {
        **template.model_dump(),
        'duplicate_title': bool(matches),
        'existing_count': len(matches),
    }


def save(db, account, specialist: Specialist, *, create_new: bool = False):
    fields = specialist.model_dump()
    key = digest([account, fields])[:32]
    if not create_new:
        # Identical retries after a lost response refer to the same immutable record.
        db.execute("INSERT INTO records(kind,id,account,body,updated) VALUES('agent_specialist',?,?,?,?) "
                   "ON CONFLICT(kind,id) DO NOTHING", (key, account, json.dumps(fields, ensure_ascii=False), time.time()))
        return _get(db, account, key)

    stored_body = dict(fields)
    exists = db.execute("SELECT 1 FROM records WHERE kind='agent_specialist' AND id=?", (key,)).fetchone()
    if exists is not None:
        while True:
            nonce = uuid.uuid4().hex
            candidate = digest([account, fields, nonce])[:32]
            if db.execute("SELECT 1 FROM records WHERE kind='agent_specialist' AND id=?", (candidate,)).fetchone() is None:
                key = candidate
                stored_body['import_nonce'] = nonce
                break
    db.execute(
        "INSERT INTO records(kind,id,account,body,updated) VALUES('agent_specialist',?,?,?,?)",
        (key, account, json.dumps(stored_body, ensure_ascii=False), time.time()),
    )
    return _get(db, account, key)


def import_specialist(db, account: str, raw: bytes | str | dict) -> dict:
    template = parse_template(raw)
    spec = Specialist(
        title=template.title,
        relationship=template.relationship,
        goal=template.goal,
        boundaries=template.boundaries,
        approval=template.approval,
    )
    return save(db, account, spec, create_new=True)
