"""Check robot control and preserve an existing deployment over SSH."""
import json
import os
from pathlib import Path
import re
import signal
import sys
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def check_idle():
    request = Request('http://127.0.0.1:8080/api/deployment/check', data=b'{}',
                      headers={'Content-Type': 'application/json'})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
            if response.headers.get('X-Lite3-Dev-Protocol') != '12':
                sys.exit('Stop the previous server explicitly before the first upgrade.')
            approval = json.load(response)
            if not isinstance(approval, dict) or type(approval.get('pid')) is not int:
                sys.exit('Deployment stopped: missing server idle check.')
    except HTTPError as error:
        if error.code == 409:
            sys.exit('Deployment stopped: ' + json.load(error)['error'])
        sys.exit('Deployment check failed. Stop older servers explicitly before upgrading.')
    except URLError as error:
        if isinstance(error.reason, ConnectionRefusedError):
            print('No listener on port 8080. The restart check will verify the service state.')
            return
        raise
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

    for previous in home.glob('lite3-dev-server-backup-*.tar.gz'):
        if previous.is_file() and not previous.is_symlink():
            previous.unlink()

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
