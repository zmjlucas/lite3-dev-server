"""Exercise the same gates used for candidate checks and production publication."""

from datetime import datetime, timedelta, timezone
import json
from unittest.mock import patch

import pytest

from scripts.release.artifacts import BUNDLES, SERVICE, SOURCE, WHEEL, checksums, digest, filename
from scripts.release.ci import CHECKS, RUNNERS, verify_jobs
from scripts.release.linux_notices import appimage_notices
from scripts.release.policy import declaration, suggest, validate_version
from scripts.release.publish import compare_assets, stage_draft, windows_evidence


def action(name, start=0, end=180):
    epoch = datetime(2026, 12, 17, tzinfo=timezone.utc)
    return {
        'name': name,
        'started_at': (epoch + timedelta(seconds=start)).isoformat(),
        'completed_at': (epoch + timedelta(seconds=end)).isoformat(),
        'conclusion': 'success',
        'html_url': 'https://github.com/',
    }


@pytest.fixture
def jobs():
    jobs = [action(f"Check / {item['target']} / {item['suite']}") for item in CHECKS]
    jobs.append(action('Check / linux-x64 / version', 0, 5))
    jobs += [action(f'Check / {target} / installed', 800, 840) for target in RUNNERS]
    jobs += [action('Check / linux-x64 / assets', 790, 815), action('Package / linux-x64 / studio', 180, 780)]
    return jobs


def test_budget_combines_overlaps_and_late_checks_per_platform(jobs):
    summary, failures = verify_jobs(jobs, True)
    assert not failures
    assert 'linux-x64 used 230' in summary
    assert 'windows-x64 used 220' in summary
    jobs += [action('Check / windows-x64 / verification', 910, 990)]
    assert not verify_jobs(jobs, True)[1]
    jobs[-1] = action('Check / windows-x64 / verification', 910, 991)
    assert verify_jobs(jobs, True)[1] == ['windows-x64 exceeded 300 seconds']


def test_nonrelease_setup_is_included_in_the_budget(jobs):
    jobs = [job for job in jobs if not job['name'].endswith(('installed', 'assets'))]
    skipped = action('Check / linux-x64 / assets')
    skipped['conclusion'] = 'skipped'
    jobs.append(skipped)
    jobs.append(action('Check / linux-x64 / setup', 200, 330))
    assert verify_jobs(jobs, False)[1] == ['linux-x64 exceeded 300 seconds']


def test_gate_names_every_missing_failed_or_timed_out_check(jobs):
    omitted = jobs.pop()
    jobs[0]['conclusion'] = 'failure'
    jobs[1]['conclusion'] = 'timed_out'
    jobs.pop(2)
    summary, failures = verify_jobs(jobs, True)
    assert omitted['name'] not in summary
    assert any(item.startswith('Missing Check') for item in failures)
    assert any('failure' in item for item in failures)
    assert any('timed_out' in item for item in failures)


def test_version_suggestion_considers_history_and_ignores_unpublished_failures():
    validate_version('1.0.0', [])
    with pytest.raises(ValueError):
        validate_version('1.0.1', [])
    with pytest.raises(ValueError):
        validate_version('1.0.0', ['1.0.0'])
    assert suggest('1.2.3', 'fix: adjust overlay') == '1.2.4'
    assert suggest('1.2.3', 'chore: merge release\nfeat(cli): add command\nfix: error') == '1.3.0'
    assert suggest('1.2.3', 'chore: merge release\nrefactor(sdk)!: replace API') == '2.0.0'
    assert suggest('1.2.3', 'feat: change call\n\nBREAKING CHANGE: async only') == '2.0.0'


def test_candidate_changes_and_bot_comments_cannot_grant_a_hardware_waiver():
    sha = 'a' * 40
    body = f"""Candidate: {sha}
Components: Studio
Hardware: waived
Evidence: issue 12
Approver: @owner
Reason: Camera unavailable
Results: Capture failed after hot-plug"""
    approval = {
        'author_association': 'OWNER',
        'body': f'Waive hardware {sha}',
        'user': {'type': 'User', 'login': 'owner'},
        'html_url': 'https://github.com/',
    }
    report = declaration(body, sha, [approval])
    assert 'Capture failed after hot-plug' in report
    with pytest.raises(ValueError, match='Candidate'):
        declaration(body, 'b' * 40, [approval])
    approval['user']['type'] = 'Bot'
    with pytest.raises(ValueError, match='human'):
        declaration(body, sha, [approval])


def test_new_draft_upload_uses_creation_response_before_release_list_refreshes(tmp_path):
    archive = tmp_path / 'SDK.zip'
    archive.write_bytes(b'validated archive')
    sha = 'd' * 40
    draft = {
        'id': 51,
        'draft': True,
        'target_commitish': sha,
        'upload_url': 'https://uploads.github.com/repos/owner/project/releases/51/assets{?name,label}',
        'assets': [],
    }
    uploaded = {'name': archive.name, 'digest': 'sha256:' + digest(archive)}
    with patch('scripts.release.publish.subprocess.check_output') as request:
        request.side_effect = [json.dumps(draft), json.dumps(uploaded)]
        result = stage_draft(None, sha, 'Release notes', tmp_path)
        create, upload = request.call_args_list
    assert json.loads(create.kwargs['input'])['target_commitish'] == sha
    assert draft['upload_url'].split('{')[0] + '?name=SDK.zip' in upload.args[0]
    assert not compare_assets(result, tmp_path)
    with patch('scripts.release.publish.subprocess.check_output') as request:
        assert stage_draft(result, sha, 'Release notes', tmp_path) == result
        request.assert_not_called()


def test_draft_retry_detects_incomplete_assets_and_refuses_changed_installer(tmp_path):
    for name in (SERVICE, SOURCE, WHEEL, 'THIRD-PARTY-NOTICES.txt'):
        (tmp_path / name).write_text(name)
    with pytest.raises(ValueError, match='Missing'):
        checksums(tmp_path)
    for target, formats in BUNDLES.items():
        for ext in formats:
            (tmp_path / filename(target, ext)).write_text(target + ext)
    hashes = checksums(tmp_path)
    (tmp_path / 'SHA256SUMS').write_text(hashes)
    assert checksums(tmp_path) == hashes
    installer = tmp_path / filename('windows-x64', 'exe')
    draft = {'assets': [{'name': installer.name, 'digest': 'sha256:' + digest(installer)}]}
    assert WHEEL in compare_assets(draft, tmp_path)
    owner = {'type': 'User', 'login': 'owner'}
    report = {
        'user': owner,
        'body': f'Windows 11 passed {digest(installer)} build 26100.1',
        'html_url': 'https://github.com/',
    }
    assert '26100.1' in windows_evidence([report], 'owner', digest(installer))
    installer.write_bytes(b'updated contents')
    with pytest.raises(ValueError, match='changed'):
        compare_assets(draft, tmp_path)
    with pytest.raises(ValueError, match='Windows 11'):
        windows_evidence([report], 'owner', digest(installer))


def test_relocated_appimage_libraries_and_helpers_get_their_package_notices(tmp_path):
    system = tmp_path / 'system'
    info = system / 'var/lib/dpkg/info'
    doc = system / 'usr/share/doc/webkit'
    common = system / 'usr/share/common-licenses'
    image = tmp_path / 'squashfs-root'
    lib = image / 'usr/lib'
    helpers = lib / 'webkit'
    for path in (info, doc, common, helpers):
        path.mkdir(parents=True)
    (helpers / 'WebKitWebProcess').write_bytes(b'\x7fELF')
    (lib / 'libwebkit.so.1').write_bytes(b'\x7fELF')
    (info / 'webkit:amd64.list').write_text(
        '/usr/lib/x86_64-linux-gnu/libwebkit.so.1\n/usr/lib/webkit/WebKitWebProcess\n'
    )
    (info / 'unrelated.list').write_text('/usr/lib/libunused.so.1\n')
    (doc / 'copyright').write_text('See /usr/share/common-licenses/LGPL-2.1.')
    (common / 'LGPL-2.1').write_text('Shared license text')
    notices = appimage_notices(image, system)
    assert 'WebKitWebProcess' in notices['AppImage package webkit']
    assert 'libwebkit.so.1' in notices['AppImage package webkit']
    assert 'Shared license text' in notices.values()
    (lib / 'orphan.so').write_bytes(b'\x7fELF')
    with pytest.raises(ValueError, match='orphan.so'):
        appimage_notices(image, system)


def test_hardware_declaration_follows_the_actual_release_diff():
    sha = 'b' * 40
    body = f"""Candidate: {sha}
Components: SDK
Hardware: unnecessary
Evidence: API example check
Reason: Only SDK documentation changed"""
    assert 'Only SDK documentation' in declaration(body, sha, [], ['docs/sdk/index.md'])
    with pytest.raises(ValueError, match='requires hardware'):
        declaration(body, sha, [], ['packages/sdk/src/lite3/deployment/service.py'])


def test_version_sync_changes_only_the_studio_packages(tmp_path):
    import json
    from pathlib import Path
    import shutil
    import tomllib

    from scripts.release.version import synchronize

    source = Path('apps/studio')
    (tmp_path / 'src-tauri').mkdir()
    for name in ('package.json', 'package-lock.json', 'src-tauri/Cargo.toml', 'src-tauri/Cargo.lock'):
        shutil.copyfile(source / name, tmp_path / name)
    new_version = '100.1.7'
    before_npm = json.loads((tmp_path / 'package-lock.json').read_text())['packages']
    before_cargo = tomllib.loads((tmp_path / 'src-tauri/Cargo.lock').read_text())['package']
    with pytest.raises(ValueError, match='scripts.release.version'):
        synchronize(tmp_path, new_version, check=True)
    assert json.loads((tmp_path / 'package-lock.json').read_text())['packages'] == before_npm
    synchronize(tmp_path, new_version, check=False)
    synchronize(tmp_path, new_version, check=True)
    before_npm['']['version'] = new_version
    assert json.loads((tmp_path / 'package-lock.json').read_text())['packages'] == before_npm
    for package in before_cargo:
        if package['name'] == 'lite3-studio':
            package['version'] = new_version
    assert tomllib.loads((tmp_path / 'src-tauri/Cargo.lock').read_text())['package'] == before_cargo


def test_partial_retry_keeps_prior_successes_and_replaces_only_the_failed_attempt(jobs):
    failed = jobs[0]
    failed['conclusion'] = 'failure'
    retry = dict(failed, conclusion='success', run_attempt=2)
    assert not verify_jobs([retry, *jobs], True)[1]
    retry['conclusion'] = 'timed_out'
    assert verify_jobs([retry, *jobs], True)[1] == [f"{failed['name']} ended with timed_out"]
