"""Exercise the deployment wrapper without connecting to a robot."""
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

if os.name != 'nt':
    import pty


SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'deploy.py'


@unittest.skipIf(os.name == 'nt', 'Deployment command fixtures require POSIX executables')
class DeployScriptTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='lite3-deploy-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.launcher = self.root / 'launcher.py'
        self.launcher.write_text(textwrap.dedent('''\
            import os
            from pathlib import Path
            import sys

            args = sys.argv[1:]
            if args[0] == 'deploy':
                if os.environ.get('FAKE_PROMPT') == '1':
                    print('Sudo password: ', end='', flush=True)
                    if sys.stdin.readline().strip() != 'test-response':
                        sys.exit(91)
                    print('accepted', flush=True)
                if '--dry-run' in args:
                    print('Planned deployment')
                elif os.environ.get('FAKE_FAILURE') == 'deploy':
                    sys.exit(19)
                elif os.environ.get('FAKE_FAILURE') == 'missing-build':
                    print('Upload completed without a build identifier')
                else:
                    print('Deployed build: sha256:' + '2' * 64)
                    Path(os.environ['FAKE_DEPLOY_MARKER']).touch()
            elif args[:2] == ['service', 'restart']:
                Path(os.environ['FAKE_RESTART_MARKER']).touch()
                if '--dry-run' in args:
                    print('Planned restart')
                elif os.environ.get('FAKE_FAILURE') == 'restart':
                    sys.exit(23)
                else:
                    assert args[-2:] == ['--expect-build', 'sha256:' + '2' * 64]
                    print('Service restarted')
            else:
                sys.exit(90)
        '''), encoding='utf-8')
        self.executable('git', '''\
            import os
            from pathlib import Path
            import shutil
            import sys

            if sys.argv[1] == 'clone':
                if os.environ.get('FAKE_FAILURE') == 'clone':
                    sys.exit(31)
                destination = Path(sys.argv[-1]) / 'src'
                destination.mkdir(parents=True)
                shutil.copyfile(os.environ['FAKE_LAUNCHER'], destination / 'launcher.py')
            elif sys.argv[-2:] == ['rev-parse', 'HEAD']:
                print('1' * 40)
            else:
                sys.exit(90)
        ''')
        self.executable('ssh', '''\
            import json
            import os
            import subprocess
            import sys

            args = sys.argv[1:]
            if '-O' in args:
                if 'check' in args and os.environ.get('FAKE_SOCKET_GONE') == '1':
                    sys.exit(1)
                sys.exit(0)
            with open(os.environ['FAKE_SSH_LOG'], 'a', encoding='utf-8') as log:
                log.write(repr(args) + '\\n')
            if args[-1] == 'python3 - backup':
                sys.stdin.read()
                if os.environ.get('FAKE_FAILURE') == 'backup':
                    sys.exit(22)
                print(json.dumps({'path': '/home/ysc/lite3-dev-server-backup-test.tar.gz',
                                  'size': 1400000}))
                sys.exit(0)
            if args[-1] in ('python3 -', 'python3 - idle', 'python3 - commit'):
                source = sys.stdin.read()
                # The transport is simulated, while the remote Python code and
                # the standard HTTP parser still process a real HTTP response.
                setup = """
            import io, json, os, socket
            active = (os.environ.get('FAKE_ACTIVE') == '1' or
                      (os.environ.get('FAKE_ACTIVE_AFTER_DEPLOY') == '1' and
                       os.path.exists(os.environ['FAKE_DEPLOY_MARKER'])))
            body = json.dumps({'lease_active': active,
                               'dog': {'phase': 'disarmed'}, 'arm': {'operation': None,
                               'hardware_operation': {'phase': os.environ.get('FAKE_ARM_PHASE')}
                               if os.environ.get('FAKE_ARM_PHASE') else None}}).encode()
            commit = os.environ.get('FAKE_SERVER_COMMIT', 'abcdef' + '0' * 34)
            response = bytes((13, 10)).join([b'HTTP/1.1 200 OK', b'Content-Type: application/json',
                b'X-Lite3-Source-Commit: ' + commit.encode(),
                b'Content-Length: ' + str(len(body)).encode(), b'', body])
            class FakeSocket:
                def sendall(self, data): pass
                def setsockopt(self, *args): pass
                def makefile(self, *args, **kwargs): return io.BytesIO(response)
                def close(self): pass
            socket.create_connection = lambda *args, **kwargs: FakeSocket()
            """
                command = [sys.executable, '-c', setup + source]
                if args[-1] != 'python3 -':
                    command.append(args[-1].split()[-1])
                result = subprocess.run(command)
                sys.exit(result.returncode)
            if args[-1] == 'bash -s':
                sys.stdin.read()
            elif args[-1].startswith('systemctl show'):
                print(os.environ.get('FAKE_LEGACY_STATE', 'inactive'))
            elif args[-1].startswith('sudo -v && sudo -n systemctl stop'):
                pass
            else:
                sys.exit(90)
        ''')
        self.executable('scp', 'import sys\nsys.exit(90)\n')

    def executable(self, name, source):
        path = self.bin / name
        path.write_text('#!/usr/bin/env python3\n' + textwrap.dedent(source), encoding='utf-8')
        path.chmod(0o755)

    def environment(self, **settings):
        env = os.environ.copy()
        env.update(PATH=str(self.bin) + os.pathsep + env['PATH'],
                   FAKE_LAUNCHER=str(self.launcher), FAKE_SSH_LOG=str(self.root / 'ssh.log'),
                   FAKE_DEPLOY_MARKER=str(self.root / 'deployed'),
                   FAKE_RESTART_MARKER=str(self.root / 'restarted'),
                   LITE3_DEV_SERVER_REPOSITORY='fixture-repository')
        env.update(settings)
        return env

    def run_deploy(self, *args, **settings):
        env = self.environment(**settings)
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)

    def test_success_reports_running_commit_and_hotspot_tunnel_for_selected_route(self):
        result = self.run_deploy('--target', 'robot@example.test', '--jump', 'gateway@example.test')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('✅', result.stdout)
        self.assertIn('Running dev-server commit: abcdef', result.stdout)
        self.assertNotIn('Running dev-server commit: 111111', result.stdout)
        self.assertIn('hotspot', result.stdout.lower())
        self.assertIn('lite3-launcher view robot@example.test --jump gateway@example.test '
                      '--existing-only --url-only --local-port 18080', result.stdout)
        self.assertIn('http://127.0.0.1:18080', result.stdout)

    def test_restart_failure_keeps_exit_code_and_reports_running_commit(self):
        result = self.run_deploy(FAKE_FAILURE='restart')
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertIn('❌', result.stdout + result.stderr)
        self.assertNotIn('✅', result.stdout + result.stderr)
        self.assertIn('Running dev-server commit: abcdef', result.stdout)

    def test_reports_the_backup_path_and_readable_size(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('/home/ysc/lite3-dev-server-backup-test.tar.gz', result.stdout)
        self.assertIn('1.4 MB', result.stdout)

    def test_missing_running_identity_is_reported_without_inventing_a_commit(self):
        for value in ('unknown', 'abcdef-not-a-full-commit'):
            with self.subTest(value=value):
                result = self.run_deploy('--direct', FAKE_SERVER_COMMIT=value)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Running dev-server commit: unknown', result.stdout)
                self.assertIn('lite3-launcher view ysc@192.168.1.103 --direct', result.stdout)

    def test_unavailable_ssh_connection_leaves_successful_deployment_successful(self):
        result = self.run_deploy(FAKE_SOCKET_GONE='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('✅', result.stdout)
        self.assertIn('Running dev-server commit: unknown', result.stdout)

    def test_active_control_still_stops_deployment_and_reports_running_commit(self):
        result = self.run_deploy(FAKE_ACTIVE='1')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('❌', result.stdout + result.stderr)
        self.assertIn('Running dev-server commit: abcdef', result.stdout)
        self.assertNotIn('Deployed build:', result.stdout)

    def test_control_that_becomes_active_after_upload_blocks_restart(self):
        result = self.run_deploy(FAKE_ACTIVE_AFTER_DEPLOY='1')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('Deployed build:', result.stdout)
        self.assertIn('Deployment stopped:', result.stderr)
        self.assertFalse((self.root / 'restarted').exists())

    def test_backup_failure_blocks_upload(self):
        result = self.run_deploy(FAKE_FAILURE='backup')
        self.assertEqual(result.returncode, 22, result.stderr)
        self.assertFalse((self.root / 'deployed').exists())
        self.assertFalse((self.root / 'restarted').exists())

    def test_missing_build_identifier_blocks_restart(self):
        result = self.run_deploy(FAKE_FAILURE='missing-build')
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('[error]', result.stderr)
        self.assertFalse((self.root / 'restarted').exists())

    def test_active_legacy_service_is_stopped_with_a_warning(self):
        result = self.run_deploy(FAKE_LEGACY_STATE='active')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[warning]', result.stderr)
        self.assertIn('systemctl stop lite3-camera-server.service',
                      (self.root / 'ssh.log').read_text(encoding='utf-8'))
        self.assertTrue((self.root / 'restarted').exists())

    def test_active_hardware_arm_operation_blocks_deployment(self):
        for phase in ('preflight', 'moving', 'stopping'):
            with self.subTest(phase=phase):
                result = self.run_deploy(FAKE_ARM_PHASE=phase)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('Deployment stopped:', result.stderr)
                self.assertNotIn('Deployed build:', result.stdout)

    def test_clone_failure_preserves_exit_code_and_does_not_contact_robot(self):
        result = self.run_deploy(FAKE_FAILURE='clone', FAKE_SOCKET_GONE='1')
        self.assertEqual(result.returncode, 31, result.stderr)
        self.assertIn('❌', result.stdout + result.stderr)
        self.assertIn('Running dev-server commit: unknown', result.stdout)
        self.assertFalse((self.root / 'ssh.log').exists())

    def test_missing_git_gives_an_install_hint(self):
        (self.bin / 'git').unlink()
        (self.bin / 'python3').symlink_to(sys.executable)
        env = self.environment(PATH=str(self.bin), FAKE_SOCKET_GONE='1')
        result = subprocess.run([sys.executable, str(SCRIPT)], env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Install Git', result.stderr)

    def test_dry_run_does_not_claim_that_a_deployment_occurred(self):
        result = self.run_deploy('--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[info]', result.stdout)
        self.assertIn('Cloning', result.stdout)
        self.assertIn('fixture-repository', result.stdout)
        self.assertLess(result.stdout.index('Cloning'), result.stdout.index('Upstream revision:'))
        self.assertNotIn('\x1b[', result.stdout)
        self.assertNotIn('✅', result.stdout + result.stderr)
        self.assertNotIn('❌', result.stdout + result.stderr)
        self.assertNotIn('Running dev-server commit:', result.stdout)
        self.assertFalse((self.root / 'ssh.log').exists())

    @unittest.skipIf(os.name == 'nt', 'The terminal check requires a POSIX pseudo-terminal')
    def test_terminal_displays_colored_log_levels(self):
        env = self.environment(TERM='xterm')
        env.pop('NO_COLOR', None)
        master, slave = pty.openpty()
        try:
            result = subprocess.run([sys.executable, str(SCRIPT), '--dry-run'], env=env, stdout=slave,
                                    stderr=slave, timeout=15)
            output = os.read(master, 65536).decode('utf-8')
        finally:
            os.close(master)
            os.close(slave)
        self.assertEqual(result.returncode, 0, output)
        self.assertIn('\x1b[', output)
        self.assertIn('[info]', output)

    @unittest.skipIf(os.name == 'nt', 'The prompt check requires POSIX pipe selection')
    def test_password_prompt_is_visible_before_the_user_responds(self):
        process = subprocess.Popen([sys.executable, str(SCRIPT)], env=self.environment(FAKE_PROMPT='1'),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output = b''
        try:
            deadline = time.monotonic() + 10
            while b'Sudo password: ' not in output:
                remaining = deadline - time.monotonic()
                self.assertGreater(remaining, 0, output)
                ready, _, _ = select.select([process.stdout], [], [], remaining)
                self.assertTrue(ready, output)
                chunk = os.read(process.stdout.fileno(), 4096)
                self.assertTrue(chunk, output)
                output += chunk
            process.stdin.write(b'test-response\n')
            process.stdin.flush()
            remaining_output, stderr = process.communicate(timeout=15)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        self.assertEqual(process.returncode, 0, (output + remaining_output, stderr))


if __name__ == '__main__':
    unittest.main()
