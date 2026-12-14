"""Back up a Lite3 installation and report the running release and revision over SSH."""
import json
import os
from pathlib import Path
import signal
import sys
import tarfile
import tempfile
from urllib.request import ProxyHandler, build_opener


def backup(home, systemd):
    paths = []
    directory = home / 'lite3-dev-server'
    unit = systemd / 'lite3-dev-server.service'
    overrides = systemd / 'lite3-dev-server.service.d'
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


def running_identity():
    signal.signal(signal.SIGALRM, lambda *_: sys.exit(1))
    signal.alarm(5)
    with build_opener(ProxyHandler({})).open('http://127.0.0.1:8080/api/status', timeout=3) as response:
        print(json.dumps({'commit': response.getheader('X-Lite3-Source-Commit'),
                          'release': response.getheader('X-Lite3-Release')}))


if __name__ == '__main__':
    if sys.argv[1:] == ['backup']:
        print(json.dumps(backup(Path.home(), Path('/etc/systemd/system'))))
    elif sys.argv[1:] == ['identity']:
        running_identity()
    else:
        sys.exit('Unknown deployment helper action.')
