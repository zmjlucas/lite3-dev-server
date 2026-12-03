"""Check the installed SDK and deployed server through local HTTP."""
import asyncio
from importlib.util import find_spec
from importlib.metadata import version
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
from urllib.request import ProxyHandler, build_opener

import lite3_dev_server
from lite3_dev_server import AsyncManagedClient, CameraClient, CameraFrameUnavailable, DevClient, Velocity, validate_dog_action


def main():
    package = Path(lite3_dev_server.__file__).resolve().parent
    assert Path(sys.prefix).resolve() in package.parents, package
    assert (package / 'py.typed').is_file()
    expected = json.loads(Path('expected-build.json').read_text(encoding='utf-8'))
    assert version('lite3-dev-server') == lite3_dev_server.__version__ == expected['version']
    assert dict(lite3_dev_server.BUILD_INFO._asdict()) == {
        key: expected[key] for key in lite3_dev_server.BuildInfo._fields}
    assert not (package / 'previous_release.py').exists()
    assert find_spec('server') is None
    assert not {'cv2', 'numpy', 'serial', 'server', 'control'} & set(sys.modules)
    server_path = Path(sys.argv[1]).resolve()
    process = subprocess.Popen(
        [sys.executable, '-E', '-S', '-B', '-u', str(server_path), '--source', 'none',
         '--control-mode', 'disabled', '--env', 'dist', '--bind', '127.0.0.1', '--port', '0'],
        cwd=str(server_path.parent), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        origin = lines.get(timeout=10).strip()
        if not origin.startswith('http://127.0.0.1:'):
            raise RuntimeError('Server failed to start: ' + process.stderr.read())
        deployed = json.loads((server_path.parent / '_build.json').read_text(encoding='utf-8'))
        reader = build_opener(ProxyHandler({}))
        with reader.open(origin + '/api/status', timeout=3) as response:
            assert response.headers['X-Lite3-Release'] == expected['version']
            assert response.headers['X-Lite3-Source-Commit'] == (expected['source_commit'] or 'unknown')
            assert response.headers['X-Lite3-Build'] == deployed['build_id']
            assert response.headers['X-Lite3-Simulated'] == 'false'
        for path, content in (('/', b'Observation console'), ('/control', b'Observation console'),
                              ('/static/console.js', b'/api/diagnostics'),
                              ('/static/dev_client.js', b'DevClient')):
            with reader.open(origin + path, timeout=2) as response:
                assert content in response.read(), path
        camera = CameraClient(origin)
        health = camera.health()
        assert health.source == 'none' and health.status == 'starting'
        assert camera.sources().sources == [] and camera.sources().selected is None
        for read_frame in (camera.snapshot, camera.stream):
            try:
                read_frame()
            except CameraFrameUnavailable as error:
                assert error.status == 503 and error.health == health
            else:
                raise AssertionError('Camera without capture returned a frame')
        assert validate_dog_action('turn_left', .1, 1.) == Velocity(vx=0., vy=0., yaw=-.1)
        with DevClient(origin, target='hardware') as robot:
            status = robot.status()
            assert status.mode == 'disabled' and status.environment == 'dist'
            assert not status.dog.simulated and not status.arm.simulated
            assert not status.lease_active and not robot.preflight('acquire').ok

        async def check_observations():
            async with AsyncManagedClient(origin) as robot:
                status = await robot.get_status()
                assert status.mode == 'disabled' and not status.lease_active
        asyncio.run(check_observations())

        executable = Path(sys.executable).with_name('lite3-control.exe' if os.name == 'nt' else 'lite3-control')
        result = subprocess.run([str(executable), '--url', origin], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)['result']['mode'] == 'disabled'
        print('PASS: installed SDK provenance, HTTP status, camera health, assets and control CLI')
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()
        process.stderr.close()


if __name__ == '__main__':
    main()
