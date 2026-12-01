"""Exercise deploy output and command tracing without contacting a robot.

Run separately: python3 -B tests/fixtures/deploy_output_smoke.py
"""
import errno
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / 'src' / 'deploy.py'
BUILD = 'sha256:' + 'a' * 64


@unittest.skipIf(os.name == 'nt', 'These fixtures require POSIX executables and PTYs')
class deployOutputTests(unittest.TestCase):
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
            if '--dry-run' in sys.argv:
                print('planned ssh command')
            elif sys.argv[1] == 'deploy':
                subprocess.run(['ssh', 'robot', 'example-remote'], check=True)
                subprocess.run(['scp', 'local file', 'robot:destination'], check=True)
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
                source = Path(sys.argv[-1]) / 'src'
                if os.environ.get('FAKE_REAL_SOURCE'):
                    shutil.copytree(os.environ['FAKE_REAL_SOURCE'], str(source))
                    (source.parent / '.git').mkdir()
                else:
                    source.mkdir(parents=True)
                    shutil.copyfile(os.environ['FAKE_LAUNCHER'], str(source / 'launcher.py'))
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
            elif 'mkdir -p "$HOME/lite3-dev-server/web"' in command:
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
        self.assertIn('[info] Robot control is idle.', output)
        self.assertIn('Enabled lite3-dev-server.service for every boot.', output)
        self.assertIn('[sudo] password for ysc: ', output)
        self.assertIn('Deployed build: ' + BUILD, output)
        self.assertIn('HTTP ready on port 8080:\n       environment=dist\n'
                      '       mode=hardware\n       build=' + BUILD, output)
        self.assertIn('[info] ✔ Deployment succeeded.', output)
        self.assertIn('Running dev-server commit: 8d91c3\n\n[notice] If you are using a USB '
                      'connection for Hotspot Wi-fi, use the following command to open a SSH tunnel:', output)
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
        source = SCRIPT.parent
        result = self.run_deploy('--verbose', env=dict(self.env, FAKE_REAL_SOURCE=str(source)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(result.stderr.count('[command] scp '), 20)
        self.assertIn('rev-parse --show-toplevel', result.stderr)
        self.assertIn('rev-parse --verify HEAD', result.stderr)
        self.assertIn('status --porcelain --untracked-files=normal', result.stderr)
        self.assertIn('Deployed build: sha256:', result.stdout)
        self.assertIn('HTTP ready on port 8080:\n       environment=dist\n', result.stdout)
        self.assertIn('Deployment succeeded.', result.stdout)

    def test_verbose_dry_run_traces_only_executed_commands(self):
        result = self.run_deploy('--dry-run', '--verbose')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[command] ' + str(self.bin / 'git') + ' clone', result.stderr)
        self.assertIn('planned ssh command', result.stdout)
        self.assertNotIn('[command] ' + str(self.bin / 'ssh'), result.stdout + result.stderr)
        self.assertNotIn('[command] ' + str(self.bin / 'scp'), result.stdout + result.stderr)

    def test_verbose_includes_legacy_service_stop_when_needed(self):
        result = self.run_deploy('--verbose', env=dict(self.env, LEGACY_ACTIVE='1'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Stopping the legacy camera service', result.stderr)
        self.assertIn('sudo -v && sudo -n systemctl stop lite3-camera-server.service', result.stderr)

    def test_tty_colors_highlight_requested_information(self):
        code, output = self.run_in_terminal('--verbose')
        self.assertEqual(code, 0, output)
        for expected in ('\x1b[36m@dev\x1b[0m',
                         '\x1b[32m[info] Robot control is idle.\x1b[0m',
                         '\x1b[32m[info] Enabled lite3-dev-server.service for every boot.\x1b[0m',
                         '\x1b[32m[info] lite3-launcher view ',
                         '\x1b[35m[notice]\x1b[0m',
                         '\x1b[90m[command] '):
            self.assertIn(expected, output)

    def test_no_color_and_dumb_terminal_disable_ansi(self):
        for override in ({'NO_COLOR': '1'}, {'TERM': 'dumb'}):
            with self.subTest(override=override):
                code, output = self.run_in_terminal('--verbose', env=dict(self.env, **override))
                self.assertEqual(code, 0, output)
                self.assertNotIn('\x1b[', output)

    def test_restart_failure_keeps_real_conflict_details(self):
        result = self.run_deploy(env=dict(self.env, FAIL_RESTART='1'))
        self.assertEqual(result.returncode, 7)
        self.assertIn('Listener conflict: port 8080 is occupied.', result.stdout)
        self.assertIn('Restart refused: listener conflict', result.stderr)
        self.assertIn('Deployment failed (exit 7)', result.stderr)
        self.assertNotIn('Deployment succeeded', result.stdout)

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
