"""Server-side comparison of two published contact snapshots for one account."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import threading
from typing import Any, Callable, Optional

from . import snapshot_retention
from .account_identity import canonical_account_name
from .account_source_policy import source_metadata_is_imported_snapshot
from .app_paths import get_output_dir
from .snapshot_registry import (
    SnapshotDatabaseBusy,
    SnapshotRegistryError,
    _GENERATION_NAME,
    _account_root,
    _check_ancestors,
    _generation_account,
    _read_json,
    _reject_link,
    _validate_generation,
    hold_snapshot_generation_pair,
    parse_snapshot_observed_at,
    read_current_snapshot,
    read_snapshot_ownership,
    require_account_available,
    snapshot_publication_scope,
)
from .storage_service import resolve_snapshot_account_root


VALID_CHANGE_CATEGORIES = frozenset({"all", "added", "absent", "changed"})
_CATEGORY_SORT_ORDER = {"changed": 0, "added": 1, "absent": 2}
_FACTUAL_NOTICE = "仅比较两次已发布本地快照的通讯录记录，不推断删除、拉黑或准确修改时间，不比较头像链接。"


class SnapshotDiffCancelled(RuntimeError):
    """Raised when a contact snapshot comparison is cancelled."""


class SnapshotDiffError(RuntimeError):
    """Structured error raised when snapshot comparison cannot safely complete."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = str(message)


class _SnapshotExpiredDuringRace(RuntimeError):
    """Internal signal that the target baseline generation retired before lease acquisition."""


@dataclass(frozen=True)
class _ResolvedGeneration:
    generation_id: str
    generation_path: Path
    database_dir: Path
    contact_db_path: Path
    generation_account: str
    canonical_account: str
    source_key: str
    observed_at: Optional[str]
    published_at: Optional[str]
    revision: Optional[int]
    sequence: Optional[int]
    guarantee: str
    active: bool
    dir_dev: int
    dir_ino: int
    contact_fingerprint: Optional[dict[str, Any]] = None

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.generation_id,
            "account": self.generation_account,
            "observedAt": self.observed_at,
            "publishedAt": self.published_at,
            "revision": self.revision,
            "sequence": self.sequence,
            "guarantee": self.guarantee,
            "active": self.active,
        }


def _normalize_source_path(raw: str) -> str:
    return os.path.normcase(os.path.normpath(str(Path(raw))))


def _validate_generation_id_param(value: Optional[str], *, param_name: str) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    if not _GENERATION_NAME.fullmatch(cleaned):
        raise SnapshotDiffError(
            422,
            "invalid_snapshot_generation",
            f"无效的快照版本标识（{param_name}），不允许传入路径。",
        )
    return cleaned


def _inspect_generation(
    account_dir: Path,
    generation_path: Path,
    generation_account: str,
    *,
    expected_identity: Optional[tuple[int, int]] = None,
    active: bool = False,
    published_at: Optional[str] = None,
    revision: Optional[int] = None,
    sequence: Optional[int] = None,
    expected_source_key: Optional[str] = None,
    strict_lineage: bool = True,
) -> Optional[_ResolvedGeneration]:
    path = Path(generation_path).absolute()
    _check_ancestors(path)
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise SnapshotRegistryError(f"Published generation is missing: {path.name}") from exc
    except OSError as exc:
        raise SnapshotRegistryError(f"Cannot inspect snapshot generation {path.name}: {exc}") from exc
    _reject_link(path, info)
    if not stat.S_ISDIR(info.st_mode):
        raise SnapshotRegistryError(f"Snapshot generation is not a directory: {path.name}")
    if expected_identity is not None and (info.st_dev, info.st_ino) != expected_identity:
        raise SnapshotRegistryError(f"Snapshot generation directory identity changed: {path.name}")

    owner = read_snapshot_ownership(path)
    owner_account = owner["account"]
    if owner_account != generation_account:
        raise SnapshotRegistryError(f"Snapshot ownership account disagrees with publication: {path.name}")
    _generation_account(account_dir, owner_account)
    source_key = _normalize_source_path(owner["source_db_storage_path"])

    database_dir = path / "databases" / generation_account
    source_meta_path = database_dir / "_source.json"
    _check_ancestors(source_meta_path)
    if source_meta_path.exists():
        source_meta = _read_json(source_meta_path)
        if source_metadata_is_imported_snapshot(source_meta):
            if strict_lineage:
                raise SnapshotDiffError(
                    409,
                    "mismatched_snapshot_lineage",
                    "导入快照不属于同源已发布快照序列，无法参与通讯录变更对比。",
                )
            return None
        meta_db_storage = source_meta.get("db_storage_path")
        if meta_db_storage is not None:
            if not isinstance(meta_db_storage, str) or not Path(meta_db_storage).is_absolute():
                raise SnapshotRegistryError(f"Snapshot _source.json path is invalid: {path.name}")
            if _normalize_source_path(meta_db_storage) != source_key:
                raise SnapshotRegistryError(f"Snapshot _source.json disagrees with ownership.json: {path.name}")

    if expected_source_key is not None and source_key != expected_source_key:
        if strict_lineage:
            raise SnapshotDiffError(
                409,
                "mismatched_snapshot_lineage",
                "所选快照与当前快照来源不一致，无法对比。",
            )
        return None

    manifest = _validate_generation(account_dir, path, generation_account)
    diagnostics = manifest.get("db_diagnostics") or {}
    contact_diag = diagnostics.get("contact.db")
    if not isinstance(contact_diag, dict):
        raise SnapshotRegistryError(f"Snapshot generation lacks verified contact.db diagnostics: {path.name}")
    contact_source_path = contact_diag.get("source_db_path")
    if contact_source_path is not None:
        if not isinstance(contact_source_path, str) or not Path(contact_source_path).is_absolute():
            raise SnapshotRegistryError(f"Snapshot contact.db source path is invalid: {path.name}")
        normalized_contact_source = Path(_normalize_source_path(contact_source_path))
        normalized_root = Path(source_key)
        if not normalized_contact_source.is_relative_to(normalized_root):
            raise SnapshotRegistryError(f"Snapshot contact.db source does not match ownership lineage: {path.name}")

    observed_at = parse_snapshot_observed_at(manifest, path)
    contact_db_path = database_dir / "contact.db"
    raw_fingerprint = contact_diag.get("output_fingerprint")
    contact_fingerprint = dict(raw_fingerprint) if isinstance(raw_fingerprint, dict) else None
    return _ResolvedGeneration(
        generation_id=path.name,
        generation_path=path,
        database_dir=database_dir,
        contact_db_path=contact_db_path,
        generation_account=generation_account,
        canonical_account=canonical_account_name(generation_account),
        source_key=source_key,
        observed_at=observed_at,
        published_at=published_at,
        revision=revision,
        sequence=sequence,
        guarantee=str(manifest["guarantee"]),
        active=active,
        dir_dev=info.st_dev,
        dir_ino=info.st_ino,
        contact_fingerprint=contact_fingerprint,
    )


def _check_untracked_or_foreign_explicit(
    verified_root: Path,
    requested_id: str,
    account_dir: Path,
    *,
    retiring_ids: set[str],
    mismatched_source_ids: set[str],
    other_alias_ids: set[str],
) -> Optional[str]:
    """Return 'expired_history' if retired/missing after prior revisions, or raise on mismatched/untracked."""
    if requested_id in retiring_ids:
        return "expired_history"
    if requested_id in mismatched_source_ids or requested_id in other_alias_ids:
        raise SnapshotDiffError(
            409,
            "mismatched_snapshot_lineage",
            "指定的快照属于其他来源或别名目录，无法与当前账号快照对比。",
        )
    candidate = verified_root / requested_id
    if candidate.exists():
        # Present on disk but not an eligible tracked generation for this account/source:
        # could be another account's snapshot, an untracked directory, or an unrelated import.
        raise SnapshotDiffError(
            409,
            "mismatched_snapshot_lineage",
            "指定的快照未登记在当前账号的同源已发布历史中，已拒绝对比。",
        )
    return None


def _resolve_comparison_plan_locked(
    account_dir: Path,
    *,
    requested_current: Optional[str],
    requested_previous: Optional[str],
) -> tuple[str, str, Optional[_ResolvedGeneration], Optional[_ResolvedGeneration], list[_ResolvedGeneration]]:
    """Resolve current/previous generations strictly under _PUBLISH_LOCK."""
    root = _account_root(account_dir)
    require_account_available(root)
    verified_root = (get_output_dir() / "verified_snapshots").absolute()
    family = canonical_account_name(root.name)

    current_pair = read_current_snapshot(root)
    if current_pair is None:
        if requested_current or requested_previous:
            requested = requested_previous or requested_current
            assert requested is not None
            if (verified_root / requested).exists():
                raise SnapshotDiffError(
                    409,
                    "mismatched_snapshot_lineage",
                    "当前账号没有已发布快照，拒绝读取未登记或其他账号的快照目录。",
                )
        account_source_path = root / "_source.json"
        _check_ancestors(account_source_path)
        if account_source_path.exists() and source_metadata_is_imported_snapshot(_read_json(account_source_path)):
            return (
                "no_baseline",
                "当前账号为手动导入快照，缺少同源已发布历史，无法进行通讯录变更对比。",
                None,
                None,
                [],
            )
        return (
            "no_baseline",
            "当前账号尚无已发布的通讯录快照，无法进行变更对比。",
            None,
            None,
            [],
        )

    pointer, _manifest = current_pair
    current_path = get_output_dir().absolute() / pointer["generation_path"]
    current_account = pointer["generation_account"]
    current_spec = _inspect_generation(
        root,
        current_path,
        current_account,
        active=True,
        published_at=pointer.get("published_at"),
        revision=pointer.get("revision"),
        sequence=pointer.get("retention_sequence"),
        strict_lineage=True,
    )
    assert current_spec is not None

    ledger = snapshot_retention._load(snapshot_retention._retention_root())
    if current_spec.sequence is not None and current_spec.sequence > ledger["sequence"]:
        raise SnapshotRegistryError("Current publication is ahead of the retention ledger")

    published_rows: dict[str, dict[str, Any]] = ledger["published"]
    eligible_prior: list[_ResolvedGeneration] = []
    retiring_ids: set[str] = set()
    mismatched_source_ids: set[str] = set()
    other_alias_ids: set[str] = set()

    prior_candidates = [
        (name, row)
        for name, row in published_rows.items()
        if name != current_spec.generation_id and canonical_account_name(row["account"]) == family
    ]
    prior_candidates.sort(key=lambda item: item[1]["sequence"], reverse=True)

    for name, row in prior_candidates:
        if row["retiring"]:
            retiring_ids.add(name)
            continue
        if row["account"] not in {root.name, family}:
            other_alias_ids.add(name)
            continue
        if current_spec.sequence is not None and row["sequence"] >= current_spec.sequence:
            raise SnapshotRegistryError(f"Snapshot retention sequence order is inconsistent: {name}")
        gen_path = verified_root / name
        inspected = _inspect_generation(
            root,
            gen_path,
            row["account"],
            expected_identity=(row["device"], row["inode"]),
            active=False,
            published_at=None,
            revision=None,
            sequence=row["sequence"],
            expected_source_key=current_spec.source_key,
            strict_lineage=False,
        )
        if inspected is None:
            mismatched_source_ids.add(name)
            continue
        eligible_prior.append(inspected)

    available = [current_spec, *eligible_prior]
    eligible_by_id = {item.generation_id: item for item in available}
    has_prior_revisions = int(pointer.get("revision") or 1) > 1

    target_spec = current_spec
    if requested_current is not None:
        if requested_current in eligible_by_id:
            target_spec = eligible_by_id[requested_current]
        else:
            outcome = _check_untracked_or_foreign_explicit(
                verified_root,
                requested_current,
                root,
                retiring_ids=retiring_ids,
                mismatched_source_ids=mismatched_source_ids,
                other_alias_ids=other_alias_ids,
            )
            if outcome == "expired_history" or has_prior_revisions:
                return (
                    "expired_history",
                    "指定的目标快照已过期或已被清理，无法完成对比。",
                    current_spec,
                    None,
                    available,
                )
            raise SnapshotDiffError(404, "invalid_snapshot_generation", "指定的目标快照不存在。")

    if requested_previous is not None:
        if requested_previous == target_spec.generation_id:
            raise SnapshotDiffError(
                422,
                "invalid_snapshot_generation",
                "基线快照与目标快照不能为同一版本。",
            )
        if requested_previous in eligible_by_id:
            base_spec = eligible_by_id[requested_previous]
            if (
                base_spec.sequence is not None
                and target_spec.sequence is not None
                and base_spec.sequence >= target_spec.sequence
            ):
                raise SnapshotDiffError(
                    422,
                    "invalid_snapshot_generation",
                    "基线快照必须早于目标快照。",
                )
            return ("ready", "", target_spec, base_spec, available)

        outcome = _check_untracked_or_foreign_explicit(
            verified_root,
            requested_previous,
            root,
            retiring_ids=retiring_ids,
            mismatched_source_ids=mismatched_source_ids,
            other_alias_ids=other_alias_ids,
        )
        if outcome == "expired_history" or has_prior_revisions:
            return (
                "expired_history",
                "指定的历史基线快照已过期或已被清理，无法完成对比。",
                target_spec,
                None,
                available,
            )
        raise SnapshotDiffError(404, "invalid_snapshot_generation", "指定的历史基线快照不存在。")

    # Default selection: immediately preceding eligible published generation before target_spec.
    older_candidates = [
        item
        for item in available
        if item.generation_id != target_spec.generation_id
        and (
            target_spec.sequence is None
            or item.sequence is None
            or item.sequence < target_spec.sequence
        )
    ]
    if older_candidates:
        return ("ready", "", target_spec, older_candidates[0], available)

    if retiring_ids or (has_prior_revisions and not mismatched_source_ids):
        return (
            "expired_history",
            "历史快照已过期或已被清理，当前没有可用于对比的上一份合格快照。",
            target_spec,
            None,
            available,
        )
    if mismatched_source_ids:
        return (
            "no_baseline",
            "当前仅有一份同源已发布快照（其余历史快照来源不同，已自动排除），尚无可供对比的基线快照。",
            target_spec,
            None,
            available,
        )
    return (
        "no_baseline",
        "当前仅有一份已发布快照，尚无可供对比的上一份基线快照。",
        target_spec,
        None,
        available,
    )


def _recheck_pair_identities_locked(
    account_dir: Path,
    target_spec: _ResolvedGeneration,
    base_spec: _ResolvedGeneration,
) -> None:
    """Recheck both generations' identities and active non-retiring status under _PUBLISH_LOCK."""
    root = _account_root(account_dir)
    require_account_available(root)
    ledger = snapshot_retention._load(snapshot_retention._retention_root())
    published_rows: dict[str, dict[str, Any]] = ledger["published"]
    current_pointer = read_current_snapshot(root)
    current_active_id = (
        Path(current_pointer[0]["generation_path"]).name if current_pointer is not None else None
    )

    for role, spec in (("current", target_spec), ("previous", base_spec)):
        row = published_rows.get(spec.generation_id)
        if row is not None and row["retiring"]:
            raise _SnapshotExpiredDuringRace(f"Snapshot generation is retiring: {spec.generation_id}")
        if spec.generation_id != current_active_id and row is None:
            raise _SnapshotExpiredDuringRace(f"Snapshot generation is no longer retained: {spec.generation_id}")
        _check_ancestors(spec.generation_path)
        try:
            info = spec.generation_path.lstat()
        except FileNotFoundError as exc:
            if role == "previous" or row is None:
                raise _SnapshotExpiredDuringRace(f"Snapshot generation retired: {spec.generation_id}") from exc
            raise SnapshotRegistryError(f"Snapshot generation disappeared: {spec.generation_id}") from exc
        _reject_link(spec.generation_path, info)
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (spec.dir_dev, spec.dir_ino):
            raise SnapshotRegistryError(f"Snapshot generation identity changed: {spec.generation_id}")
        _check_ancestors(spec.contact_db_path)
        try:
            db_info = spec.contact_db_path.lstat()
        except FileNotFoundError as exc:
            raise SnapshotRegistryError(f"Snapshot contact.db disappeared: {spec.generation_id}") from exc
        _reject_link(spec.contact_db_path, db_info)
        if not stat.S_ISREG(db_info.st_mode):
            raise SnapshotRegistryError(f"Snapshot contact.db is not a regular file: {spec.generation_id}")


def _verify_contact_db_fingerprint(
    spec: _ResolvedGeneration,
    *,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    expected = spec.contact_fingerprint
    if expected is None:
        return
    digest = hashlib.sha256()
    consumed = 0
    with spec.contact_db_path.open("rb") as stream:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise SnapshotDiffCancelled()
            chunk = stream.read(256 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            consumed += len(chunk)
    if consumed != expected.get("size") or digest.hexdigest() != expected.get("sha256"):
        raise SnapshotRegistryError(f"Snapshot contact.db failed fingerprint verification: {spec.generation_id}")


def _build_contact_diff_items(
    previous_contacts: dict[str, dict[str, Any]],
    current_contacts: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Compare two normalized contact maps strictly by stable username."""
    items: list[dict[str, Any]] = []
    added_count = 0
    absent_count = 0
    changed_count = 0
    changed_fields_count = 0
    nickname_changed_count = 0
    remark_changed_count = 0

    for username in previous_contacts.keys() | current_contacts.keys():
        prev = previous_contacts.get(username)
        curr = current_contacts.get(username)
        if prev is None and curr is not None:
            added_count += 1
            items.append(
                {
                    "username": username,
                    "category": "added",
                    "contactType": curr["type"],
                    "officialAccountKind": curr.get("officialAccountKind", ""),
                    "displayName": curr["displayName"],
                    "previousDisplayName": "",
                    "alias": curr["alias"],
                    "previousNickname": "",
                    "currentNickname": curr["nickname"],
                    "previousRemark": "",
                    "currentRemark": curr["remark"],
                    "inCurrentSnapshot": True,
                    "changes": [],
                }
            )
            continue

        if prev is not None and curr is None:
            absent_count += 1
            items.append(
                {
                    "username": username,
                    "category": "absent",
                    "contactType": prev["type"],
                    "officialAccountKind": prev.get("officialAccountKind", ""),
                    "displayName": prev["displayName"],
                    "previousDisplayName": prev["displayName"],
                    "alias": prev["alias"],
                    "previousNickname": prev["nickname"],
                    "currentNickname": "",
                    "previousRemark": prev["remark"],
                    "currentRemark": "",
                    "inCurrentSnapshot": False,
                    "changes": [],
                }
            )
            continue

        assert prev is not None and curr is not None
        field_changes: list[dict[str, Any]] = []
        if prev["nickname"] != curr["nickname"]:
            nickname_changed_count += 1
            field_changes.append(
                {
                    "field": "nickname",
                    "label": "昵称",
                    "oldValue": prev["nickname"],
                    "newValue": curr["nickname"],
                    "cleared": bool(prev["nickname"] and not curr["nickname"]),
                }
            )
        if prev["remark"] != curr["remark"]:
            remark_changed_count += 1
            field_changes.append(
                {
                    "field": "remark",
                    "label": "备注",
                    "oldValue": prev["remark"],
                    "newValue": curr["remark"],
                    "cleared": bool(prev["remark"] and not curr["remark"]),
                }
            )

        if field_changes:
            changed_count += 1
            changed_fields_count += len(field_changes)
            items.append(
                {
                    "username": username,
                    "category": "changed",
                    "contactType": curr["type"],
                    "officialAccountKind": curr.get("officialAccountKind", ""),
                    "displayName": curr["displayName"],
                    "previousDisplayName": prev["displayName"],
                    "alias": curr["alias"] or prev["alias"],
                    "previousNickname": prev["nickname"],
                    "currentNickname": curr["nickname"],
                    "previousRemark": prev["remark"],
                    "currentRemark": curr["remark"],
                    "inCurrentSnapshot": True,
                    "changes": field_changes,
                }
            )

    items.sort(
        key=lambda row: (
            _CATEGORY_SORT_ORDER.get(row["category"], 9),
            str(row.get("displayName") or "").lower(),
            str(row.get("username") or "").lower(),
        )
    )
    counts = {
        "total": len(items),
        "added": added_count,
        "absent": absent_count,
        "changed": changed_count,
        "changedFields": changed_fields_count,
        "nicknameChanged": nickname_changed_count,
        "remarkChanged": remark_changed_count,
        "previousContactCount": len(previous_contacts),
        "currentContactCount": len(current_contacts),
    }
    return items, counts


def _matches_diff_keyword(item: dict[str, Any], keyword: str) -> bool:
    kw = str(keyword or "").strip().lower()
    if not kw:
        return True
    haystacks = [
        item.get("username", ""),
        item.get("alias", ""),
        item.get("displayName", ""),
        item.get("previousDisplayName", ""),
        item.get("previousNickname", ""),
        item.get("currentNickname", ""),
        item.get("previousRemark", ""),
        item.get("currentRemark", ""),
    ]
    for change in item.get("changes") or ():
        haystacks.append(change.get("oldValue", ""))
        haystacks.append(change.get("newValue", ""))
    return any(kw in str(value or "").lower() for value in haystacks)


def _empty_counts(
    *,
    previous_contact_count: Optional[int] = None,
    current_contact_count: Optional[int] = None,
) -> dict[str, Any]:
    return {
        "total": 0,
        "added": 0,
        "absent": 0,
        "changed": 0,
        "changedFields": 0,
        "nicknameChanged": 0,
        "remarkChanged": 0,
        "previousContactCount": previous_contact_count,
        "currentContactCount": current_contact_count,
    }


def _empty_filtered_counts() -> dict[str, int]:
    return {"total": 0, "added": 0, "absent": 0, "changed": 0}


def compare_account_contact_snapshots(
    account: str,
    *,
    category: str = "all",
    keyword: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    current_generation: Optional[str] = None,
    previous_generation: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    contact_loader: Optional[Callable[..., dict[str, dict[str, Any]]]] = None,
    before_lease_hook: Optional[Callable[[], None]] = None,
) -> dict[str, Any]:
    """Resolve and compare two eligible published contact snapshots for *account*."""
    category_norm = str(category or "all").strip().lower() or "all"
    if category_norm not in VALID_CHANGE_CATEGORIES:
        raise SnapshotDiffError(422, "invalid_parameter", f"不支持的变更分类筛选：{category}")
    if limit < 1 or limit > 200 or offset < 0:
        raise SnapshotDiffError(422, "invalid_parameter", "分页参数无效。")

    requested_current = _validate_generation_id_param(current_generation, param_name="current_generation")
    requested_previous = _validate_generation_id_param(previous_generation, param_name="previous_generation")
    keyword_norm = str(keyword or "").strip()

    if cancel_event is not None and cancel_event.is_set():
        raise SnapshotDiffCancelled()

    account_dir = resolve_snapshot_account_root(account)
    canonical = canonical_account_name(account_dir.name)

    try:
        with snapshot_publication_scope():
            plan_status, plan_message, target_spec, base_spec, available = _resolve_comparison_plan_locked(
                account_dir,
                requested_current=requested_current,
                requested_previous=requested_previous,
            )
    except SnapshotDatabaseBusy as exc:
        raise SnapshotDiffError(409, "snapshot_busy", f"快照数据库正被占用，请稍后重试：{exc}") from exc
    except SnapshotRegistryError as exc:
        raise SnapshotDiffError(500, "read_failed", f"快照校验失败，已停止对比：{exc}") from exc

    available_summaries = [item.to_summary() for item in available]
    if plan_status != "ready":
        return {
            "status": plan_status,
            "account": account_dir.name,
            "canonicalAccount": canonical,
            "message": plan_message,
            "currentSnapshot": target_spec.to_summary() if target_spec is not None else None,
            "previousSnapshot": None,
            "availableSnapshots": available_summaries,
            "counts": _empty_counts(),
            "filteredCounts": _empty_filtered_counts(),
            "category": category_norm,
            "keyword": keyword_norm,
            "filteredTotal": 0,
            "limit": limit,
            "offset": offset,
            "hasMore": False,
            "nextOffset": offset,
            "items": [],
            "notice": _FACTUAL_NOTICE,
        }

    assert target_spec is not None and base_spec is not None
    if before_lease_hook is not None:
        before_lease_hook()

    if cancel_event is not None and cancel_event.is_set():
        raise SnapshotDiffCancelled()

    if contact_loader is None:
        from .routers.chat_contacts import load_snapshot_contacts_map

        loader = load_snapshot_contacts_map
    else:
        loader = contact_loader

    def _recheck() -> None:
        _recheck_pair_identities_locked(account_dir, target_spec, base_spec)

    try:
        with hold_snapshot_generation_pair(
            account_dir,
            target_spec.generation_path,
            base_spec.generation_path,
            before_acquire=_recheck,
        ):
            if cancel_event is not None and cancel_event.is_set():
                raise SnapshotDiffCancelled()
            _verify_contact_db_fingerprint(base_spec, cancel_event=cancel_event)
            previous_contacts = loader(
                base_spec.contact_db_path,
                cancel_event=cancel_event,
                on_cancelled=SnapshotDiffCancelled,
            )
            if cancel_event is not None and cancel_event.is_set():
                raise SnapshotDiffCancelled()
            _verify_contact_db_fingerprint(target_spec, cancel_event=cancel_event)
            current_contacts = loader(
                target_spec.contact_db_path,
                cancel_event=cancel_event,
                on_cancelled=SnapshotDiffCancelled,
            )
    except _SnapshotExpiredDuringRace:
        return {
            "status": "expired_history",
            "account": account_dir.name,
            "canonicalAccount": canonical,
            "message": "历史快照在准备读取前已过期或进入清理，已停止对比。",
            "currentSnapshot": target_spec.to_summary(),
            "previousSnapshot": None,
            "availableSnapshots": [target_spec.to_summary()],
            "counts": _empty_counts(),
            "filteredCounts": _empty_filtered_counts(),
            "category": category_norm,
            "keyword": keyword_norm,
            "filteredTotal": 0,
            "limit": limit,
            "offset": offset,
            "hasMore": False,
            "nextOffset": offset,
            "items": [],
            "notice": _FACTUAL_NOTICE,
        }
    except SnapshotDiffCancelled:
        raise
    except SnapshotDatabaseBusy as exc:
        raise SnapshotDiffError(409, "snapshot_busy", f"快照数据库正被占用，请稍后重试：{exc}") from exc
    except (SnapshotRegistryError, sqlite3.Error, OSError) as exc:
        raise SnapshotDiffError(500, "read_failed", f"读取通讯录快照失败，已停止对比：{exc}") from exc

    if cancel_event is not None and cancel_event.is_set():
        raise SnapshotDiffCancelled()

    all_items, counts = _build_contact_diff_items(previous_contacts, current_contacts)
    status = "no_changes" if counts["total"] == 0 else "ok"
    message = "两次快照之间未发现通讯录变更。" if status == "no_changes" else ""

    keyword_matched = (
        [item for item in all_items if _matches_diff_keyword(item, keyword_norm)]
        if keyword_norm
        else all_items
    )
    filtered_counts = {
        "total": len(keyword_matched),
        "added": sum(1 for item in keyword_matched if item["category"] == "added"),
        "absent": sum(1 for item in keyword_matched if item["category"] == "absent"),
        "changed": sum(1 for item in keyword_matched if item["category"] == "changed"),
    }
    category_matched = (
        keyword_matched
        if category_norm == "all"
        else [item for item in keyword_matched if item["category"] == category_norm]
    )
    filtered_total = len(category_matched)
    page_items = category_matched[offset : offset + limit]
    has_more = (offset + len(page_items)) < filtered_total

    return {
        "status": status,
        "account": account_dir.name,
        "canonicalAccount": canonical,
        "message": message,
        "currentSnapshot": target_spec.to_summary(),
        "previousSnapshot": base_spec.to_summary(),
        "availableSnapshots": available_summaries,
        "counts": counts,
        "filteredCounts": filtered_counts,
        "category": category_norm,
        "keyword": keyword_norm,
        "filteredTotal": filtered_total,
        "limit": limit,
        "offset": offset,
        "hasMore": has_more,
        "nextOffset": offset + len(page_items),
        "items": page_items,
        "notice": _FACTUAL_NOTICE,
    }
