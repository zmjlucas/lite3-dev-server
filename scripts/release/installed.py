"""Install each final desktop package on its own OS and exercise the GUI and its bundled worker."""

import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.release.artifacts import BUNDLES, DIST, SERVICE, VERSION, check_identity, digest, filename


def install(package, root):
    if package.suffix == '.dmg':
        mount = root / 'mounted'
        subprocess.run(
            ['hdiutil', 'attach', package, '-readonly', '-nobrowse', '-mountpoint', mount], check=True
        )
        try:
            (app,) = mount.glob('*.app')
            destination = root / app.name
            subprocess.run(['ditto', app, destination], check=True)
        finally:
            subprocess.run(['hdiutil', 'detach', mount], check=True)
        binary = destination / 'Contents/MacOS/lite3-studio'
        return binary, binary.with_name('lite3-worker')
    if package.suffix == '.exe':
        destination = root / 'Studio'
        # NSIS parses the unquoted final /D argument up to the end of the command line.
        subprocess.run(f'"{package}" /S /D={destination}', check=True, timeout=100)
        return destination / 'lite3-studio.exe', destination / 'lite3-worker.exe'
    if package.suffix == '.deb':
        subprocess.run(['sudo', 'apt-get', 'install', '-y', str(package)], check=True)
        return Path('/usr/bin/lite3-studio'), Path('/usr/bin/lite3-worker')
    package.chmod(0o755)
    subprocess.run([package, '--appimage-extract'], cwd=root, stdout=subprocess.DEVNULL, check=True)
    bundle = root / 'squashfs-root'
    return package, bundle / 'usr/bin/lite3-worker'


if __name__ == '__main__':
    target = sys.argv[1]
    sha = os.environ['GITHUB_SHA']
    service_hash = digest(DIST / SERVICE)
    print(platform.platform(), platform.machine(), os.environ.get('ImageOS'), os.environ.get('ImageVersion'))
    for extension in BUNDLES[target]:
        asset = (DIST / target / filename(target, extension)).resolve()
        print(asset.name, digest(asset), flush=True)
        with TemporaryDirectory(prefix='lite3-check-') as temporary:
            directory = Path(temporary)
            studio, worker = install(asset, directory)
            info = json.loads(subprocess.check_output([worker, '--build-info'], cwd=directory, timeout=30))
            architecture = 'aarch64' if target.endswith('-arm64') else 'x86_64'
            if not info['platform'].startswith(architecture + '-'):
                sys.exit(f"Wrong architecture in {asset.name}: {info['platform']}")
            for component in ('sdk', 'server'):
                check_identity(info[component], sha)
            if (
                info['studio'] != VERSION
                or info['source_commit'] != sha
                or info['service_sha256'] != service_hash
            ):
                sys.exit(f'Wrong build or service in {asset.name}')
            if not info['ssh'] or not info['scp']:
                sys.exit(f'OpenSSH unavailable for {asset.name}')
            evidence = directory / 'studio check.json'
            options = ['--appimage-extract-and-run'] if extension == 'AppImage' else []
            subprocess.run(
                [studio, *options, '--smoke-test', evidence], cwd=directory, timeout=60, check=True
            )
            result = json.loads(evidence.read_text(encoding='utf-8'))
            if any(result[key] is not True for key in ('idle', 'panel', 'worker_stopped')):
                sys.exit(f'Installed application check failed: {result}')
            print(asset.name, json.dumps(result), flush=True)
