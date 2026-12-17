"""Check the installed command and the actual uploaded service outside the checkout."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from lite3.sdk import Maintenance, Profile
from lite3.bundle import server_build_info
from lite3.deployment import build_payload
from lite3.deployment.remote import BUNDLE_ROOT


def main():
    command = Path(sys.executable).with_name('lite3.exe' if os.name == 'nt' else 'lite3')
    assert command.is_file(), 'The wheel must install lite3'
    for args in (['connect'], ['deploy'], ['service', 'status'], ['doctor'], ['studio']):
        subprocess.run([str(command), *args, '--help'], check=True, capture_output=True, timeout=5)

    with tempfile.TemporaryDirectory(prefix='lite3 installed deploy ') as directory:
        root = Path(directory)
        deployed = root / 'service files'
        upload = root / 'service payload.zip'
        build = build_payload(BUNDLE_ROOT, upload)
        expected = json.loads(Path('expected-build.json').read_text(encoding='utf-8'))
        assert hashlib.sha256(upload.read_bytes()).hexdigest() == expected['service_sha256']
        version = subprocess.check_output([str(command), '--version'], text=True, timeout=5)
        assert expected['version'] in version
        assert asyncio.run(Maintenance(Profile()).payload()) == build
        assert build.source_commit == expected['source_commit']
        assert build.version == expected['version']
        if os.name != 'nt':
            # Capture real CLI transport arguments at the native SSH and SCP boundary.
            log = root / 'upload.log'
            copied = root / 'uploaded service.zip'
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                       UPLOAD_LOG=str(log), UPLOAD_PATH=str(copied))
            tools = {'ssh': '''printf "%s\\n" "$*" >> "$UPLOAD_LOG"
case "$*" in
    *"def inspect(port,"*) echo '{"installed":false, "missing":[]}' ;;
    *" backup") echo null ;;
esac
''', 'scp': '''for argument in "$@"; do
    case "$argument" in *.zip) cp "$argument" "$UPLOAD_PATH" ;; esac
done
''', 'git': 'echo unexpected-git >> "$UPLOAD_LOG"\nexit 1\n'}
            for name, body in tools.items():
                tool = root / name
                tool.write_text('#!/bin/sh\n' + body, encoding='utf-8')
                tool.chmod(0o755)
            result = subprocess.run([str(command), 'deploy', '--host', 'robot.example.test',
                                     '--payload', str(upload), '--yes'], env=env, check=True,
                                    capture_output=True, text=True, timeout=15)
            transcript = log.read_text(encoding='utf-8')
            assert 'unexpected-git' not in transcript
            assert build.build_id in result.stdout
            assert '--expect-build ' + build.build_id in transcript
            assert hashlib.sha256(copied.read_bytes()).hexdigest() in transcript
            assert copied.read_bytes() == upload.read_bytes()
            upload = copied
            for args in (['doctor'], ['service', 'status'], ['service', 'logs']):
                subprocess.run([str(command), *args, '--host', 'robot.example.test'],
                               env=env, check=True, capture_output=True, timeout=5)
        with ZipFile(upload) as archive:
            archive.extractall(deployed)
        assert server_build_info(deployed) == build
        subprocess.run([sys.executable, '-I', '-B',
                        str(Path(__file__).with_name('installed_sdk_smoke.py')),
                        str(deployed)], check=True, timeout=30)
    print('PASS: installed CLI, verified upload and isolated service')


if __name__ == '__main__':
    main()
