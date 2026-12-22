"""Storage inventory checks against real account pointers and isolated files."""
import json

import pytest

from wechat_decrypt_tool.snapshot_refresh import SNAPSHOT_REFRESH
from wechat_decrypt_tool.snapshot_registry import SnapshotRegistryError, publish_snapshot
from wechat_decrypt_tool.storage_service import cleanup_search_indexes, storage_summary


ACCOUNT = 'wxid_storage'
ALIAS = 'wxid_storage_7e4a'
OBSERVED = '2026-12-11T08:30:00.123456+00:00'


def _owner(directory, account):
    (directory / 'ownership.json').write_text(json.dumps({
        'version': 1, 'account': account, 'source_db_storage_path': str(directory.parent.parent / 'synthetic-source'),
    }), encoding='utf-8')


def _build(output, account, suffix, observed_at=OBSERVED):
    generation = output / 'verified_snapshots' / ('generation-' + suffix * 32)
    db = generation / 'databases' / account / 'message_0.db'
    db.parent.mkdir(parents=True)
    db.write_bytes(b'unique synthetic database content')
    _owner(generation, account)
    manifest = dict(status='success', account=account, account_path=str(db.parent), generation_path=str(generation),
                    guarantee='stable_observation', source_unchanged=True, total_databases=1,
                    manifest={db.name: {'size': db.stat().st_size}}, db_diagnostics={db.name: {
                        'success': True, 'key_authenticated': True, 'output_path': str(db),
                        'diagnostics': {'integrity_check_ok': True},
                    }})
    if observed_at is not None:
        manifest['observation_completed_at'] = observed_at
    (generation / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return generation, manifest


@pytest.fixture
def output(monkeypatch, tmp_path):
    monkeypatch.setenv('WECHAT_TOOL_OUTPUT_DIR', str(tmp_path))
    for account in (ACCOUNT, ALIAS, 'wxid_foreign'):
        (tmp_path / 'databases' / account).mkdir(parents=True)
    monkeypatch.setattr(SNAPSHOT_REFRESH, 'status', lambda account: dict(
        enabled=False, running=False, user_paused=False, refresh_available=False,
        unavailable_reason='', phase='disabled',
    ))
    return tmp_path


def test_reads_current_family_and_previous_complete_generation_sizes_only(output):
    previous, prior_manifest = _build(output, ACCOUNT, '1', None)
    current, manifest = _build(output, ACCOUNT, '2')
    alias, alias_manifest = _build(output, ALIAS, '3')
    _, foreign_manifest = _build(output, 'wxid_foreign', '4')
    for name, record in ((ACCOUNT, prior_manifest), (ACCOUNT, manifest), (ALIAS, alias_manifest),
                         ('wxid_foreign', foreign_manifest)):
        publish_snapshot(output / 'databases' / name, record)
    for name in ('.snapshot-staging', 'generation-' + '5' * 32):
        staging = output / 'verified_snapshots' / name
        staging.mkdir()
        _owner(staging, ACCOUNT)
        (staging / 'partial').write_bytes(b'not published')
    index = output / 'databases' / ACCOUNT / 'chat_search_index.db'
    index.write_bytes(b'only rebuildable index')
    before = {file: file.read_bytes() for file in output.rglob('*') if file.is_file()}

    data = storage_summary(ACCOUNT)
    rows = []
    for directory, active, date in [
        (current, True, '2026-12-11T08:30:00.123+00:00'),
        (alias, True, '2026-12-11T08:30:00.123+00:00'),
        (previous, False, None),
    ]:
        sizes = [len(body) for path, body in before.items() if path.is_relative_to(directory)]
        rows.append(dict(id=directory.name, active=active, untracked=False, unowned=False, bytes=sum(sizes), files=len(sizes),
                         observed_at=date))
    assert data['snapshot_history'] == rows
    snapshot_category = next(category for category in data['categories'] if category['id'] == 'snapshots')
    assert snapshot_category['bytes'] > sum(row['bytes'] for row in rows), 'partial directories are retained and counted only in the category'
    assert {file: file.read_bytes() for file in output.rglob('*') if file.is_file()} == before

    result = cleanup_search_indexes(ACCOUNT)
    assert result['removed_files'] == 1
    assert {file: file.read_bytes() for file in output.rglob('*') if file.is_file()} == {
        file: body for file, body in before.items() if file != index
    }


def test_history_distinguishes_untracked_directories_and_shows_latest_first(output):
    account = output / 'databases' / ACCOUNT
    legacy, old = _build(output, ACCOUNT, '1', None)
    publish_snapshot(account, old)
    pointer_file = account / '_snapshot_current.json'
    pointer = json.loads(pointer_file.read_bytes())
    del pointer['retention_sequence']
    pointer_file.write_text(json.dumps(pointer), encoding='utf-8')
    tracked, publication = _build(output, ACCOUNT, '2')
    publish_snapshot(account, publication)
    current, publication = _build(output, ACCOUNT, '3')
    publish_snapshot(account, publication)
    standalone, _ = _build(output, ACCOUNT, '4', '2026-12-12T14:30:00+08:00')
    rows = storage_summary(ACCOUNT)['snapshot_history']
    assert [(row['id'], row['active'], row['untracked']) for row in rows] == [
        (current.name, True, False), (standalone.name, False, True),
        (tracked.name, False, False), (legacy.name, False, True),
    ]


def test_history_does_not_mix_prepublication_pointers_with_new_directories(output, monkeypatch):
    from wechat_decrypt_tool import storage_service

    account = output / 'databases' / ACCOUNT
    first, publication = _build(output, ACCOUNT, '1')
    publish_snapshot(account, publication)
    load = storage_service.load_account_keys_store

    def publish_during_scan(**kwargs):
        _, second = _build(output, ACCOUNT, '2')
        publish_snapshot(account, second)
        return load(**kwargs)

    with monkeypatch.context() as during:
        during.setattr(storage_service, 'load_account_keys_store', publish_during_scan)
        rows = storage_summary(ACCOUNT)['snapshot_history']
    assert [(row['id'], row['active'], row['untracked']) for row in rows] == [(first.name, True, False)]
    refreshed = storage_summary(ACCOUNT)['snapshot_history']
    assert [(row['active'], row['untracked']) for row in refreshed] == [(True, False), (False, False)]


def test_invalid_observation_time_surfaces_an_error(output):
    _build(output, ACCOUNT, '1', 'not a capture timestamp')
    with pytest.raises(SnapshotRegistryError, match='Snapshot observation time is invalid'):
        storage_summary(ACCOUNT)


def test_unowned_snapshot_metadata_and_locations_are_exposed_and_account_isolated(output):
    account = output / 'databases' / ACCOUNT
    current, current_manifest = _build(output, ACCOUNT, '1')
    publish_snapshot(account, current_manifest)
    cleanable, _ = _build(output, ACCOUNT, '2')
    unowned, _ = _build(output, ACCOUNT, '3', '2026-12-12T10:00:00+00:00')
    (unowned / 'ownership.json').unlink()

    data = storage_summary(ACCOUNT)
    by_id = {row['id']: row for row in data['snapshot_history']}
    assert by_id[current.name]['active'] is True
    assert by_id[current.name]['untracked'] is False
    assert by_id[current.name]['unowned'] is False
    assert by_id[cleanable.name]['untracked'] is True
    assert by_id[cleanable.name]['unowned'] is False
    assert by_id[unowned.name]['untracked'] is True
    assert by_id[unowned.name]['unowned'] is True

    retention = data['snapshot_retention']
    assert retention['untracked_count'] == 1
    assert retention['untracked_unowned_count'] == 1
    assert retention['untracked_unowned_bytes'] == by_id[unowned.name]['bytes'] > 0
    assert retention['locations'] == [{'path': str((output / 'verified_snapshots').absolute()), 'kind': 'directory'}]

    # Foreign account with no directories in verified_snapshots must not inherit ACCOUNT's snapshot locations.
    foreign_data = storage_summary('wxid_foreign')
    assert foreign_data['snapshot_history'] == []
    assert foreign_data['snapshot_retention']['untracked_unowned_count'] == 0
    assert foreign_data['snapshot_retention']['untracked_unowned_bytes'] == 0
    assert foreign_data['snapshot_retention']['locations'] == []


def test_active_unowned_legacy_snapshot_is_counted_and_not_marked_as_untracked_unowned(output):
    account = output / 'databases' / ACCOUNT
    current, current_manifest = _build(output, ACCOUNT, '1')
    publish_snapshot(account, current_manifest)
    (current / 'ownership.json').unlink()

    data = storage_summary(ACCOUNT)
    assert len(data['snapshot_history']) == 1
    row = data['snapshot_history'][0]
    assert row['id'] == current.name
    assert row['active'] is True
    assert row['untracked'] is False
    assert row['unowned'] is True
    assert row['bytes'] > 0

    retention = data['snapshot_retention']
    assert retention['untracked_count'] == 0
    assert retention['untracked_unowned_count'] == 0
    assert retention['untracked_unowned_bytes'] == 0
    assert retention['locations'] == [{'path': str((output / 'verified_snapshots').absolute()), 'kind': 'directory'}]
    snapshot_category = next(item for item in data['categories'] if item['id'] == 'snapshots')
    assert snapshot_category['bytes'] == row['bytes']
    assert data['total_bytes'] >= row['bytes']
