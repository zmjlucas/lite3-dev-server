"""Check robot control and preserve an existing deployment over SSH."""
import json
import os
from pathlib import Path
import re
import signal
import sys
import tarfile
import tempfile
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener


def check_idle():
    try:
        with build_opener(ProxyHandler({})).open('http://127.0.0.1:8080/api/status', timeout=3) as response:
            status = json.load(response)
    except URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            print('No dev-server is listening on port 8080.')
            return
        raise

    arm = status.get('arm') or {}
    operations = (arm.get('hardware_operation') or {}, arm.get('operation') or {})
    if (status.get('lease_active') is not False or status.get('dog', {}).get('phase') != 'disarmed'
            or any(operation.get('phase') in ('preflight', 'moving', 'stopping') for operation in operations)):
        sys.exit('Deployment stopped: robot control is active or not disarmed.')
    print('Robot control is idle.')


def backup(home, systemd):
    paths = []
    for name in ('lite3-dev-server', 'lite3-camera-server'):
        directory = home / name
        unit = systemd / (name + '.service')
        overrides = systemd / (name + '.service.d')
        if directory.is_dir():
            paths.append(directory)
        if unit.is_file():
            paths.append(unit)
        if overrides.is_dir():
            paths.append(overrides)
    if not paths:
        return None

    descriptor, filename = tempfile.mkstemp(prefix='lite3-dev-server-backup-', suffix='.tar.gz', dir=str(home))
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            with tarfile.open(fileobj=stream, mode='w:gz') as archive:
                for path in paths:
                    archive.add(str(path), arcname=str(path).lstrip('/'))
    except BaseException:
        os.unlink(filename)
        raise
    return {'path': filename, 'size': os.path.getsize(filename)}


def running_commit():
    signal.signal(signal.SIGALRM, lambda *_: sys.exit(1))
    signal.alarm(5)
    with build_opener(ProxyHandler({})).open('http://127.0.0.1:8080/api/status', timeout=3) as response:
        commit = response.headers.get('X-Lite3-Source-Commit', '')
    print(commit[:6] if re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', commit) else 'unknown')


if __name__ == '__main__':
    if sys.argv[1:] == ['idle']:
        check_idle()
    elif sys.argv[1:] == ['backup']:
        print(json.dumps(backup(Path.home(), Path('/etc/systemd/system'))))
    elif sys.argv[1:] == ['commit']:
        running_commit()
    else:
        sys.exit('Unknown deployment helper action.')
