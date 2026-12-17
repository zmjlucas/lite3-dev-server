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
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

import lite3.sdk as sdk
from lite3.sdk import Robot, Velocity, validate_dog_action
from lite3.deployment.remote_helpers.inspect_service import inspect
from lite3.deployment.remote_helpers.manage_service import ServiceManager
import runpy


def main():
    package = Path(sdk.__file__).resolve().parent
    assert Path(sys.prefix).resolve() in package.parents, package
    assert (package / 'py.typed').is_file()
    expected = json.loads(Path('expected-build.json').read_text(encoding='utf-8'))
    assert version('lite3-sdk') == sdk.__version__ == expected['version']
    assert dict(sdk.BUILD_INFO._asdict()) == {
        key: expected[key] for key in sdk.BuildInfo._fields}
    assert find_spec('lite3.server') is None
    assert not {'cv2', 'numpy', 'serial', 'server', 'control'} & set(sys.modules)
    deployment = Path(sys.argv[1]).resolve()
    # A Windows virtual environment runs a redirector process. Start the base
    # interpreter directly so the child PID is the one serving HTTP and holding
    # the reservation. The client still runs from the isolated SDK environment.
    service_python = getattr(sys, '_base_executable', sys.executable) if os.name == 'nt' else sys.executable
    process = subprocess.Popen(
        [service_python, '-E', '-S', '-B', '-u', '-m', 'lite3.server', '--source', 'none',
         '--control-mode', 'disabled', '--env', 'dist', '--bind', '127.0.0.1', '--port', '0'],
        cwd=str(deployment), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        origin = lines.get(timeout=10).strip()
        if not origin.startswith('http://127.0.0.1:'):
            raise RuntimeError('Server failed to start: ' + process.stderr.read())
        deployed = json.loads((deployment / '_build.json').read_text(encoding='utf-8'))
        reader = build_opener(ProxyHandler({}))
        with reader.open(origin + '/api/status', timeout=3) as response:
            assert response.headers['X-Lite3-Release'] == expected['version']
            assert response.headers['X-Lite3-Source-Commit'] == (expected['source_commit'] or 'unknown')
            assert response.headers['X-Lite3-Build'] == deployed['build_id']
        with reader.open(origin + '/api/diagnostics', timeout=2) as response:
            snapshot = json.load(response)
            assert response.headers['X-Lite3-Build'] == deployed['build_id']
        runtime = snapshot['runtime']
        assert runtime['pid'] == process.pid
        assert Path(runtime['directory']).resolve() == deployment
        assert runtime['version']['unavailable'] == []
        assert runtime['version']['sha256'] and snapshot['camera']['source'] == 'none'
        assert snapshot['control']['mode'] == 'disabled'
        inventory = inspect(urlsplit(origin).port, 'none', 'disabled')
        assert inventory['pid'] == process.pid and inventory['build_id'] == deployed['build_id']
        sequence = sdk.Sequence()
        sequence.checkpoint("Inspect the area")
        Path("sequence.json").write_text(sequence.dumps(), encoding="utf-8")
        for mode in ("readable", "loader"):
            path = Path(mode + ".py")
            path.write_text(sdk.export_python(sequence, target=origin, mode=mode), encoding="utf-8")
            program = runpy.run_path(str(path))
            assert program["build"]().to_dict() == sequence.to_dict()
            assert asyncio.iscoroutinefunction(program["run"])

        async def check_observations():
            async with Robot(origin) as robot:
                assert not (await robot.camera.sources()).sources
                try:
                    await robot.camera.frame('wide_angle', timeout=.25)
                except sdk.CameraClientError:
                    assert (await robot.arm.status()).motion_enabled is False
                else:
                    raise AssertionError('Camera without capture returned a frame')
                assert validate_dog_action('turn_left', .1, 1.) == Velocity(vx=0., vy=0., yaw=-.1)
                status = (await robot.status())
                assert status.mode == 'disabled' and status.environment == 'dist'
                assert not status.deployment_reserved
                assert not status.lease_active and not (await robot.dog.status()).motion_enabled
                assert validate_dog_action('move_left', .5, capabilities=status.dog.capabilities,
                                           limits=status.dog.limits) == Velocity(vx=0., vy=.5, yaw=0.)
                assert validate_dog_action('move_right', capabilities=status.dog.capabilities,
                                           limits=status.dog.limits) == Velocity(vx=0., vy=-.1, yaw=0.)
                manager = ServiceManager(port=urlsplit(origin).port)
                assert manager.http_identity()[1] == deployed['build_id']
                expires = manager.reserve({'MainPID': str(process.pid)})
                assert expires > time.monotonic() and (await robot.status()).deployment_reserved
        asyncio.run(check_observations())

        executable = Path(sys.executable).with_name('lite3.exe' if os.name == 'nt' else 'lite3')
        verified = subprocess.run([str(executable), 'connect', '--url', origin],
                                  capture_output=True, text=True, timeout=5)
        assert verified.returncode == 0, verified.stderr
        assert verified.stdout.strip() == origin.rstrip('/') + '/', verified.stdout
        result = subprocess.run([str(executable), 'status', '--json', '--url', verified.stdout.strip()], capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)['result']['mode'] == 'disabled'
        print('PASS: installed SDK provenance, activation reservation, HTTP status, camera health, diagnostics and control CLI')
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
