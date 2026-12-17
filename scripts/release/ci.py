"""One matrix for GitHub Actions and its required check. All times come from Actions."""

import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

RUNNERS = {
    'linux-x64': 'ubuntu-22.04',
    'macos-arm64': 'macos-15',
    'macos-x64': 'macos-15-intel',
    'windows-x64': 'windows-2025',
}
TARGETS = [{'target': name, 'runner': runner} for name, runner in RUNNERS.items()]
# Limit Mac runner requests. The Intel SSH fixture builds cryptography from
# source, so it can run in parallel with the SDK, worker and Rust checks.
PLATFORM_CHECKS = {
    'macos-arm64': ('platform',),
    'macos-x64': ('platform', 'connections'),
}
CHECKS = [
    dict(target, suite=suite)
    for target in TARGETS
    for suite in PLATFORM_CHECKS.get(target['target'], ('connections', 'worker', 'native', 'distribution'))
] + [
    dict(TARGETS[0], suite=suite)
    for suite in (
        'service',
        'protocol',
        'integration',
        'quality',
        'frontend',
        'docs',
        *(f'sdk-3.{minor}' for minor in range(11, 16)),
    )
]


def verify_jobs(jobs, packages):
    """Count the union of all test intervals on each OS and CPU, including failed jobs."""
    required = {f"Check / {job['target']} / {job['suite']}" for job in CHECKS}
    required.add('Check / linux-x64 / version')
    if packages:
        required.update(f'Check / {target} / installed' for target in RUNNERS)
        required.add('Check / linux-x64 / assets')
    else:
        required.add('Check / linux-x64 / setup')

    errors = []
    intervals = defaultdict(list)
    summary = ['| Job | Result | Start (UTC) | Finish (UTC) | Seconds |', '|---|---|---|---|---:|']
    # A partial rerun retains successful jobs from the preceding attempt.
    by_name = {}
    for job in sorted(jobs, key=lambda row: (row.get('run_attempt', 1), row.get('id', 0))):
        by_name[job['name']] = job
    for name, job in by_name.items():
        if not name.startswith(('Check / ', 'Package / ')):
            continue
        _, target, _ = name.split(' / ', 2)
        if job['conclusion'] == 'skipped' and name not in required:
            continue
        if job['conclusion'] != 'success':
            errors.append(f"{name} ended with {job['conclusion']}")
        if not job['started_at'] or not job['completed_at']:
            errors.append(f'{name} has no completed time interval')
            continue
        start, end = (
            datetime.fromisoformat(job[key].replace('Z', '+00:00')) for key in ('started_at', 'completed_at')
        )
        if name.startswith('Check / '):
            required.discard(name)
            intervals[target].append((start, end))
        summary.append(
            f"| [{name}]({job['html_url']}) | {job['conclusion']} | {start.time()} | "
            f"{end.time()} | {(end - start).total_seconds():g} |"
        )

    summary.append('\nTest time by target, excluding production packaging and runner queues\n')
    for target, spans in sorted(intervals.items()):
        limit = 300
        elapsed = 0.0
        last = min(start for start, _ in spans)
        for start, end in sorted(spans):
            elapsed += max(0.0, (end - max(start, last)).total_seconds())
            last = max(last, end)
        summary.append(f'- {target} used {elapsed:g} of {limit} seconds.')
        if elapsed > limit:
            errors.append(f'{target} exceeded {limit} seconds')
    errors.extend(f'Missing {name}' for name in sorted(required))
    return '\n'.join(summary), errors


if __name__ == '__main__':
    if sys.argv[1] == 'matrix':
        with Path(os.environ['GITHUB_OUTPUT']).open('a') as output:
            matrices = {
                suite: [dict(target, suite=suite) for target in TARGETS] for suite in ('desktop', 'installed')
            }
            matrices['checks'] = CHECKS
            for key, value in matrices.items():
                print(f'{key}={json.dumps({"include": value})}', file=output)
            print(f"version={Path('VERSION').read_text().strip()}", file=output)
    elif sys.argv[1] == 'gate':
        route = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}/jobs"
        pages = json.loads(
            subprocess.check_output(
                ['gh', 'api', '--paginate', '--slurp', route + '?per_page=100&filter=all']
            )
        )
        report, failures = verify_jobs([job for page in pages for job in page['jobs']], sys.argv[2] == 'true')
        Path(os.environ['GITHUB_STEP_SUMMARY']).write_text(report, encoding='utf-8')
        print(report)
        if failures:
            sys.exit('\n'.join(failures))
    else:
        sys.exit('Expected matrix or gate')
