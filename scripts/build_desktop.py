"""Freeze the native Studio worker and check its SDK and deployable service."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / 'apps/desktop'
TAURI = DESKTOP / 'src-tauri'


def main():
    sys.path.insert(0, str(ROOT))
    from lite3.deployment import build_payload
    from lite3.provenance import sdk_build_info, source_files, write_manifest

    triple = subprocess.check_output(['rustc', '--print', 'host-tuple'], text=True).strip()
    config = json.loads((TAURI / 'tauri.conf.json').read_text(encoding='utf-8'))
    name = 'lite3-worker-' + triple
    binaries = TAURI / 'binaries'
    binaries.mkdir(exist_ok=True)
    worker = binaries / (name + ('.exe' if os.name == 'nt' else ''))
    # In development Tauri needs the binary path but runs the source worker.
    if sys.argv[1:] == ['--if-missing'] and worker.is_file():
        return
    with tempfile.TemporaryDirectory(prefix='lite3 desktop ') as temporary:
        staging = Path(temporary)
        assets = staging / 'assets'
        package = assets / 'lite3'
        # Include the Python sources used for on-host diagnostics and provenance.
        info = sdk_build_info(ROOT / 'lite3')
        for relative, content in source_files(ROOT / 'lite3'):
            destination = package / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        write_manifest(package / '_build.json', info)
        server = build_payload(ROOT, assets / 'lite3-server.zip')
        (assets / 'studio-build.json').write_text(json.dumps(
            {'studio': config['version'], 'platform': triple, 'source_commit': info.source_commit}),
            encoding='utf-8')
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(staging / 'config'))
        identity = os.environ.get('APPLE_SIGNING_IDENTITY')
        signing = (['--codesign-identity', identity]
                   if sys.platform == 'darwin' and identity and identity != '-' else [])
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--onefile', '--noconfirm', '--noupx', *signing,
                        '--specpath', str(staging), '--workpath', str(staging / 'build'),
                        '--distpath', str(staging / 'worker'), '--name', name, '--paths', str(ROOT),
                        '--add-data', str(assets) + os.pathsep + '.',
                        '--hidden-import', 'apps.desktop.backend.main',
                        '--collect-submodules', 'apps.desktop.backend',
                        '--collect-submodules', 'lite3.recording',
                        '--collect-submodules', 'lite3.sequence',
                        '--collect-submodules', 'mcap', '--copy-metadata', 'mcap',
                        '--exclude-module', 'mypy', '--exclude-module', 'tkinter',
                        str(DESKTOP / 'backend/worker.py')], cwd=ROOT, env=env, check=True)
        # Inspect the frozen product from an unrelated directory with spaces.
        standalone = staging / 'worker' / worker.name
        result = subprocess.check_output([str(standalone), '--build-info'], cwd=staging, text=True, timeout=30)
        observed = json.loads(result)
        if (observed['sdk'] != info._asdict() or observed['server'] != server._asdict()
                or server.source_commit != info.source_commit or server.version != info.version):
            raise RuntimeError('The frozen worker does not match the SDK or deployment payload.')
        if not observed['ssh'] or not observed['scp']:
            raise RuntimeError('Install the OpenSSH client on the target system.')
        # Exercise the normal IPC entry point, including a new sequence and EOF cleanup.
        isolated = dict(os.environ, HOME=temporary, USERPROFILE=temporary,
                        LITE3_PROFILES=str(staging / 'profiles.json'))
        request = {'request_id': 'probe', 'method': 'state', 'params': {}}
        output = subprocess.check_output([str(standalone)], input=json.dumps(request) + '\n',
                                         cwd=staging, env=isolated, text=True, timeout=30)
        replies = [json.loads(line) for line in output.splitlines()]
        state, = (reply['data'] for reply in replies if reply.get('request_id') == 'probe')
        if state['sdk'] != info.version or state['connected'] or state['controlling'] or state['sequence']['steps']:
            raise RuntimeError('The frozen worker did not start as an idle viewer.')
        shutil.copy2(standalone, worker)
        print(json.dumps(observed, indent=2), flush=True)
        print('Verified', worker)


if __name__ == '__main__':
    main()
