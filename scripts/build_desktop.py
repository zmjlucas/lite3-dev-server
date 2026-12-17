"""Freeze the native Studio worker and check its SDK and deployable service."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / 'apps/studio'
TAURI = DESKTOP / 'src-tauri'


async def check_worker(executable, cwd, environment):
    # EOF cancels outstanding requests. Keep the pipe open through the reply,
    # just as the native shell does, then verify that EOF stops the worker.
    process = await asyncio.create_subprocess_exec(
        str(executable), cwd=cwd, env=environment, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE)
    try:
        async with asyncio.timeout(30):
            request = {'request_id': 'probe', 'method': 'state', 'params': {}}
            process.stdin.write((json.dumps(request) + '\n').encode())
            await process.stdin.drain()
            while line := await process.stdout.readline():
                reply = json.loads(line)
                if reply.get('request_id') == 'probe':
                    if 'error' in reply:
                        raise RuntimeError(reply['error'])
                    state = reply['data']
                    break
            else:
                raise RuntimeError('Worker exited before it reported its initial state.')
            process.stdin.close()
            await process.stdout.read()
            if await process.wait():
                raise RuntimeError('Worker failed on shutdown.')
            return state
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def main():
    sys.path.insert(0, str(ROOT))
    from lite3.deployment import inspect_payload
    from scripts.build.packages import VERSION, service, stage_sdk

    triple = subprocess.check_output(['rustc', '--print', 'host-tuple'], text=True).strip()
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
        if sys.version_info[:2] != (3, 13):
            raise RuntimeError('Use Python 3.13 to build the Studio worker.')
        archive = service()
        server = inspect_payload(archive)
        info = stage_sdk(package, archive)
        (package / 'lite3-service.zip').rename(assets / 'lite3-server.zip')
        (assets / 'studio-build.json').write_text(json.dumps(
            {'studio': VERSION, 'platform': triple, 'source_commit': info.source_commit}),
            encoding='utf-8')
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(staging / 'config'))
        identity = os.environ.get('APPLE_SIGNING_IDENTITY')
        signing = (['--codesign-identity', identity]
                   if sys.platform == 'darwin' and identity and identity != '-' else [])
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--onefile', '--noconfirm', '--noupx', *signing,
                        '--specpath', str(staging), '--workpath', str(staging / 'build'),
                        '--distpath', str(staging / 'worker'), '--name', name, '--paths', str(ROOT),
                        '--add-data', str(assets) + os.pathsep + '.',
                        '--hidden-import', 'apps.studio.worker.main',
                        '--collect-submodules', 'apps.studio.worker',
                        '--collect-submodules', 'lite3.recording',
                        '--collect-submodules', 'lite3.sequence',
                        '--collect-submodules', 'mcap', '--copy-metadata', 'mcap',
                        '--exclude-module', 'mypy', '--exclude-module', 'tkinter',
                        str(DESKTOP / 'worker/worker.py')], cwd=ROOT, env=env, check=True)
        # Inspect the frozen product from an unrelated directory with spaces.
        standalone = staging / 'worker' / worker.name
        result = subprocess.check_output([str(standalone), '--build-info'], cwd=staging, text=True, timeout=30)
        observed = json.loads(result)
        if (observed['service_sha256'] != hashlib.sha256(archive.read_bytes()).hexdigest()
                or observed['sdk'] != info._asdict() or observed['server'] != server._asdict()
                or server.source_commit != info.source_commit or server.version != info.version):
            raise RuntimeError('The frozen worker does not match the SDK or deployment payload.')
        if not observed['ssh'] or not observed['scp']:
            raise RuntimeError('Install the OpenSSH client on the target system.')
        # Exercise the normal IPC entry point, including a new sequence and EOF cleanup.
        isolated = dict(os.environ, HOME=temporary, USERPROFILE=temporary,
                        LITE3_PROFILES=str(staging / 'profiles.json'))
        state = asyncio.run(check_worker(standalone, staging, isolated))
        if state['sdk'] != info.version or state['connected'] or state['controlling'] or state['sequence']['steps']:
            raise RuntimeError('The frozen worker did not start as an idle viewer.')
        shutil.copy2(standalone, worker)
        print(json.dumps(observed, indent=2), flush=True)
        print('Verified', worker)


if __name__ == '__main__':
    main()
