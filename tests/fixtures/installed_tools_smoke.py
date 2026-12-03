"""Exercise installed console commands and deployment files outside the checkout."""
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from urllib.request import ProxyHandler, build_opener

from lite3_dev_server import Deg, DevClient


def main():
    scripts = Path(sys.executable).parent
    suffix = '.exe' if os.name == 'nt' else ''
    simulation = scripts / ('lite3-sim' + suffix)
    launcher = scripts / ('lite3-launcher' + suffix)
    deployer = scripts / ('lite3-deploy' + suffix)
    assert simulation.is_file(), 'The wheel must install lite3-sim'
    assert launcher.is_file(), 'The wheel must install lite3-launcher'
    assert deployer.is_file(), 'The wheel must install lite3-deploy'

    result = subprocess.run([str(deployer), '--help'], check=True, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    assert '--target' in result.stdout and '--dry-run' in result.stdout, result.stdout
    result = subprocess.run([str(deployer), '--invalid-option'], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    assert result.returncode == 2, (result.returncode, result.stderr)
    if os.name != 'nt':
        with tempfile.TemporaryDirectory(prefix='lite3-installed-deploy-cli-') as directory:
            root = Path(directory)
            fake_launcher = root / 'launcher.py'
            fake_launcher.write_text('import json, sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf-8')
            git = root / 'git'
            git.write_text(
                '#!/bin/sh\n'
                'if [ "$1" = clone ]; then\n'
                '  for destination do :; done\n'
                '  mkdir -p "$destination/src"\n'
                '  cp "$FAKE_LAUNCHER" "$destination/src/launcher.py"\n'
                'else\n'
                '  printf "fixture-revision\\n"\n'
                'fi\n', encoding='utf-8')
            git.chmod(0o755)
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                       FAKE_LAUNCHER=str(fake_launcher), LITE3_DEV_SERVER_REPOSITORY='fixture-repository')
            result = subprocess.run(
                [str(deployer), '--target', 'robot@example.test', '--jump', 'gateway@example.test', '--dry-run'],
                env=env, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            deploy, restart = (json.loads(line[len('[info] '):]) for line in result.stdout.splitlines()
                               if line.startswith('[info] ['))
            assert deploy[:4] == ['deploy', 'robot@example.test', '--jump', 'gateway@example.test'], deploy
            assert restart[:5] == ['service', 'restart', 'robot@example.test', '--jump', 'gateway@example.test'], restart
            assert deploy[-1] == restart[-1] == '--dry-run', (deploy, restart)

    for command in ('deploy', 'doctor', 'view'):
        result = subprocess.run(
            [str(launcher), command, 'ysc@192.168.1.103', '--direct', '--dry-run'],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=10)
        assert 'ssh' in result.stdout, result.stdout

    process = subprocess.Popen([str(simulation), '--port', '0'], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        url = lines.get(timeout=10).strip()
        assert url.startswith('http://127.0.0.1:'), url
        status = DevClient(url).status()
        assert status.environment == 'dev'
        assert status.dog.simulated and status.arm.simulated
        reader = build_opener(ProxyHandler({}))
        for path, content in (('/', b'Observation console'), ('/control', b'Observation console'),
                              ('/static/console.js', b'/api/diagnostics'),
                              ('/static/dev_client.js', b'DevClient')):
            with reader.open(url.rstrip('/') + path, timeout=2) as response:
                assert content in response.read(), path
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()

    # Read the installed bundle and run it with site packages hidden, as on a device.
    from lite3_dev_server_tools.launcher import SERVER, SERVER_BUNDLE
    from lite3_dev_server_tools.build_info import write_deployment_manifest
    from lite3_dev_server_tools.testing import simulated_server
    with simulated_server() as url, DevClient(url) as robot:
        assert robot.status().dog.simulated
        robot.acquire('installed-context')
        robot.arm_jog('elbow', Deg(1))
        assert robot.arm_state().position_deg.elbow == 1
    with tempfile.TemporaryDirectory(prefix='lite3-installed-deploy-') as directory:
        deployed = Path(directory)
        captured = []
        for source, folder in SERVER_BUNDLE:
            name = (Path(folder).relative_to('lite3-dev-server') / source.name).as_posix()
            destination = deployed / name
            captured.append((name, source.read_bytes()))
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(source), str(destination))
        write_deployment_manifest(SERVER.parent, deployed / '_build.json', captured)
        subprocess.run([sys.executable, '-I', '-B',
                        str(Path(__file__).with_name('installed_sdk_smoke.py')),
                        str(deployed / 'server.py')], check=True, timeout=30)
    print('PASS: installed commands, HTTP assets, launcher previews, simulation context and deployment bundle')


if __name__ == '__main__':
    main()
