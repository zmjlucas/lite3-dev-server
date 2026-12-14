"""Exercise deploy output and command tracing without contacting a robot.

Run separately: python3 -B tests/fixtures/deploy_output_smoke.py
"""
import errno
import os
import re
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

from rich.console import Console
from rich.text import Text


SCRIPT = Path(__file__).resolve().parents[2] / 'src' / 'lite3' / 'tools' / 'deploy.py'
BUILD = 'sha256:' + 'a' * 64


@unittest.skipIf(os.name == 'nt', 'These fixtures require POSIX executables and PTYs')
class DeployOutputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='lite3-output-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.launcher = self.root / 'launcher.py'
        self.launcher.write_text(textwrap.dedent('''\
            import os
            import subprocess
            import sys
            import time

            build = 'sha256:' + 'a' * 64
            if sys.argv[1] == 'deploy':
                subprocess.run(['ssh', 'robot', 'example-remote'], check=True)
                subprocess.run(['scp', 'local file', 'robot:destination'], check=True)
                if os.environ.get('FAIL_INSTALL'):
                    print('Dev server boot service installation failed: access denied.', flush=True)
                    sys.exit(1)
                print('Installing the dev server boot service requires sudo on the perception host.', flush=True)
                sys.stdout.write('[sudo] pass')
                sys.stdout.flush()
                time.sleep(0.05)
                sys.stdout.write('word for ysc: ')
                sys.stdout.flush()
                if os.environ.get('WAIT_FOR_PROMPT'):
                    sys.stdin.readline()
                print()
                print('Disabled lite3-camera-server.service autostart. Starting lite3-dev-server.service will stop the legacy service.')
                sys.stdout.write('Enabled lite3-dev-server.service for every boot.\\r')
                sys.stdout.flush()
                time.sleep(0.05)
                print()
                print("Use the same launcher with 'service status <SSH-target>' to inspect the service.")
                print("Run 'service restart <SSH-target>' to apply the deployment now. Use the deployed --remote-port.")
                print('The launcher reports conflicting processes for you to resolve.')
                print("Run 'service logs <SSH-target>' to view recent logs.")
                print('Deployed build: ' + build, flush=True)
            else:
                print('Service management uses sudo to inspect all listener owners and the journal.', flush=True)
                if os.environ.get('FAIL_RESTART'):
                    print('Listener conflict: port 8080 is occupied.', flush=True)
                    print('Restart refused: listener conflict', file=sys.stderr, flush=True)
                    # SSH uses a remote PTY, so its stdout contains remote stderr.
                    sys.stdout.write('Service restart fa')
                    sys.stdout.flush()
                    time.sleep(0.05)
                    print('iled: listener conflict', flush=True)
                    sys.exit(7)
                print('Restarted lite3-dev-server.service (PID 5179). HTTP ready on port 8080: '
                      'environment=dist, mode=hardware, build=' + build, flush=True)
        '''), encoding='utf-8')
        self.write_binary('git', '''\
            import os
            from pathlib import Path
            import shutil
            import sys
            if sys.argv[1] == 'clone':
                if os.environ.get('FAIL_CLONE'):
                    print('fatal: unable to access repository', file=sys.stderr, flush=True)
                    sys.exit(1)
                source = Path(sys.argv[-1]) / 'src'
                if os.environ.get('FAKE_REAL_SOURCE'):
                    shutil.copytree(os.environ['FAKE_REAL_SOURCE'], str(source))
                    (source.parent / '.git').mkdir()
                else:
                    (source / 'lite3' / 'tools').mkdir(parents=True)
                    shutil.copyfile(os.environ['FAKE_LAUNCHER'], str(source / 'lite3' / 'tools' / 'launcher.py'))
            elif '--show-toplevel' in sys.argv:
                print(sys.argv[2])
            elif 'status' in sys.argv:
                print('')
            else:
                print('8d91c3c708d35c9b8bf331fd5543cd8fb7f52cac')
        ''')
        self.write_binary('ssh', '''\
            import json
            import os
            import re
            import sys
            if '-O' in sys.argv:
                sys.exit(0)
            command = sys.argv[-1]
            if command == 'python3 - idle':
                if os.environ.get('ACTIVE_CONTROL'):
                    print('Deployment stopped: robot control is active or not disarmed.', file=sys.stderr)
                    sys.exit(1)
                print('Robot control is idle.')
            elif command == 'python3 - backup':
                print(json.dumps({'path': '/home/ysc/backup.tar.gz', 'size': 137100}))
            elif command == 'python3 - commit':
                print('8d91c3')
            elif command.startswith('systemctl show'):
                print('active' if os.environ.get('LEGACY_ACTIVE') else 'inactive')
            elif command == 'sudo -v && sudo -n systemctl stop lite3-camera-server.service':
                pass
            elif command == 'example-remote':
                print('Remote preparation complete.')
            elif '# Arguments: Python installer source' in command:
                print('Enabled lite3-dev-server.service for every boot.')
            elif '# Arguments: Python service manager source' in command:
                build = re.search(r'sha256:[0-9a-f]{64}', command).group(0)
                print('Restarted lite3-dev-server.service (PID 5179). HTTP ready on port 8080: '
                      'environment=dist, mode=hardware, build=' + build)
            elif 'mkdir -p "$HOME/lite3-dev-server"' in command:
                pass
            else:
                print('Unexpected SSH command: ' + command, file=sys.stderr)
                sys.exit(8)
        ''')
        self.write_binary('scp', 'pass\n')
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ.get('PATH', ''),
                        FAKE_LAUNCHER=str(self.launcher),
                        LITE3_DEV_SERVER_REPOSITORY='https://example.test/project.git', TERM='xterm')
        self.env.pop('NO_COLOR', None)

    def write_binary(self, name, source):
        path = self.bin / name
        path.write_text('#!' + sys.executable + '\n' + textwrap.dedent(source), encoding='utf-8')
        path.chmod(0o755)

    def run_deploy(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPT), '--branch', 'dev', *args],
                              env=env or self.env, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=15)

    def run_in_terminal(self, *args, env=None):
        import pty
        master, slave = pty.openpty()
        try:
            process = subprocess.Popen([sys.executable, str(SCRIPT), '--branch', 'dev', *args],
                                       env=env or self.env, stdin=subprocess.DEVNULL,
                                       stdout=slave, stderr=slave)
            os.close(slave)
            slave = None
            output = bytearray()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                elif process.poll() is not None:
                    break
            returncode = process.wait(timeout=2)
            return returncode, output.decode('utf-8').replace('\r\n', '\n')
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
            if process.poll() is None:
                process.kill()
                process.wait()

    def test_default_output_has_requested_copy_and_preserves_build(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout
        self.assertIn('Cloning https://example.test/project.git@dev...', output)
        self.assertIn('Upstream revision: 8d91c3\n', output)
        self.assertNotIn('8d91c3c708d35c9b8bf331fd5543cd8fb7f52cac', output)
        self.assertIn('Connecting to ysc@192.168.1.103 through ysc@192.168.2.1.\n', output)
        self.assertIn('lite3.deploy: Robot control is idle.', output)
        self.assertIn('Enabled lite3-dev-server.service for every boot.', output)
        self.assertIn('[sudo] password for ysc: ', output)
        self.assertIn('Deployed build: ' + BUILD, output)
        for field in ('HTTP ready on port 8080:', 'environment=dist', 'mode=hardware', 'build=' + BUILD):
            self.assertIn(field, output)
        self.assertIn('lite3.deploy: ✔ Deployment succeeded.', output)
        self.assertIn('Running dev-server commit: 8d91c3', output)
        self.assertIn('If you are using a USB connection for Hotspot Wi-fi, '
                      'use the following command to open a SSH tunnel:', output)
        self.assertIn('lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
                      '--existing-only --url-only --local-port 18080', output)
        for removed in ('SSH and sudo can ask for passwords', 'Profile:',
                        'Use the same launcher', "Run 'service restart", 'The launcher reports',
                        "Run 'service logs", 'Service management uses sudo',
                        'Connect to http://127.0.0.1:18080'):
            self.assertNotIn(removed, output)
        self.assertNotIn('[command]', output + result.stderr)
        self.assertNotIn('\x1b[', output + result.stderr)

    def test_verbose_shows_executed_commands_without_corrupting_protocols(self):
        result = self.run_deploy('--verbose')
        self.assertEqual(result.returncode, 0, result.stderr)
        output = result.stdout + result.stderr
        commands = [line for line in output.splitlines() if '[command]' in line]
        for expected in ('git clone', 'git -C', 'launcher.py deploy', 'launcher.py service restart',
                         'ssh ', 'scp ', 'python3 - idle', 'python3 - backup',
                         'python3 - commit', '-O check', '-O exit'):
            self.assertTrue(any(expected in line for line in commands), (expected, commands))
        self.assertIn("'local file'", output)
        self.assertIn('Previous deployment saved to /home/ysc/backup.tar.gz (137.1 KB).', output)
        self.assertIn('Running dev-server commit: 8d91c3', output)

    def test_real_launcher_uses_verbose_ssh_and_scp_without_losing_build_identity(self):
        source = SCRIPT.parents[2]
        result = self.run_deploy('--verbose', env=dict(self.env, FAKE_REAL_SOURCE=str(source)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count('[command] scp '), 1)
        self.assertRegex(result.stderr, r'\[command\] scp .*\.zip ')
        self.assertIn('rev-parse --show-toplevel', result.stderr)
        self.assertIn('rev-parse --verify HEAD', result.stderr)
        self.assertIn('status --porcelain --untracked-files=normal', result.stderr)
        for line in result.stderr.splitlines():
            self.assertRegex(line, r'^\d\d:\d\d:\d\d DEBUG\s+lite3\.deploy\.command: \[command\] ')
        self.assertIn(r'\n', result.stderr)
        self.assertIn('Deployed build: sha256:', result.stdout)
        self.assertIn('HTTP ready on port 8080:', result.stdout)
        self.assertIn('environment=dist', result.stdout)
        self.assertIn('Deployment succeeded.', result.stdout)

    def test_verbose_includes_legacy_service_stop_when_needed(self):
        result = self.run_deploy('--verbose', env=dict(self.env, LEGACY_ACTIVE='1'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Stopping the legacy camera service', result.stderr)
        self.assertIn('sudo -v && sudo -n systemctl stop lite3-camera-server.service', result.stderr)

    def test_tty_colors_highlight_requested_information(self):
        code, output = self.run_in_terminal('--verbose')
        self.assertEqual(code, 0, output)
        self.assertIn('\x1b[34mINFO', output)
        rendered = Text.from_ansi(output)
        for host in ('ysc@192.168.1.103', 'ysc@192.168.2.1'):
            position = rendered.plain.index(host, rendered.plain.index('Connecting to '))
            styles = {rendered.get_style_at_offset(Console(), i) for i in range(position, position + len(host))}
            self.assertEqual(len(styles), 1)
            self.assertEqual(styles.pop().color.number, 10)
        for message in ('Robot control is idle.', 'Enabled lite3-dev-server.service for every boot.',
                        '✔ Deployment succeeded.'):
            with self.subTest(message=message):
                position = rendered.plain.find(message)
                self.assertGreaterEqual(position, 0)
                color = rendered.get_style_at_offset(Console(), position).color
                self.assertIsNotNone(color)
                self.assertIn(color.number, (2, 10))
        plain = re.sub(r'\x1b\[[0-9;]*m', '', output)
        self.assertNotIn('[info]', plain)
        for line in plain.splitlines():
            if '[command]' in line:
                self.assertRegex(line, r'^\d\d:\d\d:\d\d DEBUG\s+lite3\.deploy\.command: \[command\] ')
        self.assertIn('lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
                      '--existing-only --url-only --local-port 18080', plain)

    def test_no_color_and_dumb_terminal_disable_ansi(self):
        for override in ({'NO_COLOR': '1'}, {'TERM': 'dumb'}):
            with self.subTest(override=override):
                code, output = self.run_in_terminal('--verbose', env=dict(self.env, **override))
                self.assertEqual(code, 0, output)
                self.assertNotIn('\x1b[', output)

    def test_restart_failure_keeps_real_conflict_details(self):
        result = self.run_deploy(env=dict(self.env, FAIL_RESTART='1'))
        self.assertEqual(result.returncode, 7)
        self.assertRegex(result.stderr, r'WARNING\s+lite3\.deploy: Listener conflict: port 8080 is occupied\.')
        self.assertIn('Restart refused: listener conflict', result.stderr)
        self.assertRegex(result.stderr, r'ERROR\s+lite3\.deploy: Restart refused: listener conflict')
        self.assertRegex(result.stderr, r'ERROR\s+lite3\.deploy: Service restart failed: listener conflict')
        self.assertIn('Deployment failed (exit 7)', result.stderr)
        self.assertNotIn('Deployment succeeded', result.stdout)

    def test_deployment_failures_use_rich_logging(self):
        for override, message in (({'FAIL_CLONE': '1'}, 'fatal: unable to access repository'),
                                  ({'ACTIVE_CONTROL': '1'}, 'Deployment stopped: robot control is active'),
                                  ({'FAIL_INSTALL': '1'}, 'Dev server boot service installation failed:')):
            with self.subTest(override=override):
                result = self.run_deploy(env=dict(self.env, **override))
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, r'ERROR\s+lite3\.deploy: ' + re.escape(message))

    def test_password_prompt_is_visible_before_child_waits_for_input(self):
        for arguments in ([], ['--verbose']):
            with self.subTest(arguments=arguments):
                process = subprocess.Popen([sys.executable, str(SCRIPT)] + arguments,
                                           env=dict(self.env, WAIT_FOR_PROMPT='1'), stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    output = bytearray()
                    deadline = time.monotonic() + 10
                    while b'[sudo] password for ysc: ' not in output and time.monotonic() < deadline:
                        ready, _, _ = select.select([process.stdout], [], [], 0.2)
                        if ready:
                            chunk = os.read(process.stdout.fileno(), 4096)
                            if not chunk:
                                break
                            output.extend(chunk)
                    self.assertIn(b'[sudo] password for ysc: ', output)
                    remaining, error = process.communicate(input=b'\n', timeout=10)
                    self.assertEqual(process.returncode, 0, error.decode('utf-8'))
                    self.assertIn(b'Deployment succeeded', output + remaining)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()


if __name__ == '__main__':
    unittest.main()
