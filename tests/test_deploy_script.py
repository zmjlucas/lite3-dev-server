"""Exercise the deployment wrapper without connecting to a robot."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'deploy.sh'


@unittest.skipUnless(shutil.which('bash'), 'Deployment script requires Bash')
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
            import sys

            args = sys.argv[1:]
            if args[0] == 'deploy':
                if '--dry-run' in args:
                    print('Planned deployment')
                elif os.environ.get('FAKE_FAILURE') == 'deploy':
                    sys.exit(19)
                else:
                    print('Deployed build: sha256:' + '2' * 64)
            elif args[:2] == ['service', 'restart']:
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
            if args[-1] == 'python3 -':
                source = sys.stdin.read()
                # The transport is simulated, while the remote Python code and
                # the standard HTTP parser still process a real HTTP response.
                setup = """
            import io, json, os, socket
            body = json.dumps({'lease_active': os.environ.get('FAKE_ACTIVE') == '1',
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
                result = subprocess.run([sys.executable, '-c', setup + source])
                sys.exit(result.returncode)
            if args[-1] == 'bash -s':
                sys.stdin.read()
            elif args[-1].startswith('systemctl show'):
                print('inactive')
            else:
                sys.exit(90)
        ''')
        self.executable('scp', 'import sys\nsys.exit(90)\n')

    def executable(self, name, source):
        path = self.bin / name
        path.write_text('#!/usr/bin/env python3\n' + textwrap.dedent(source), encoding='utf-8')
        path.chmod(0o755)

    def run_deploy(self, *args, **settings):
        env = os.environ.copy()
        env.update(PATH=str(self.bin) + os.pathsep + env['PATH'],
                   FAKE_LAUNCHER=str(self.launcher), FAKE_SSH_LOG=str(self.root / 'ssh.log'),
                   LITE3_DEV_SERVER_REPOSITORY='fixture-repository')
        env.update(settings)
        return subprocess.run(['bash', str(SCRIPT), *args], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)

    def test_success_reports_running_commit_and_hotspot_tunnel_for_selected_route(self):
        result = self.run_deploy('--target', 'robot@example.test', '--jump', 'gateway@example.test')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('✅', result.stdout)
        self.assertIn('Running dev-server commit: abcdef', result.stdout)
        self.assertNotIn('Running dev-server commit: 111111', result.stdout)
        self.assertIn('Hotspot', result.stdout)
        self.assertIn('lite3-launcher view robot@example.test --jump gateway@example.test '
                      '--existing-only --url-only --local-port 18080', result.stdout)
        self.assertIn('http://127.0.0.1:18080', result.stdout)

    def test_restart_failure_keeps_exit_code_and_reports_running_commit(self):
        result = self.run_deploy(FAKE_FAILURE='restart')
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertIn('❌', result.stdout + result.stderr)
        self.assertNotIn('✅', result.stdout + result.stderr)
        self.assertIn('Running dev-server commit: abcdef', result.stdout)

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

    def test_dry_run_does_not_claim_that_a_deployment_occurred(self):
        result = self.run_deploy('--dry-run')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('✅', result.stdout + result.stderr)
        self.assertNotIn('❌', result.stdout + result.stderr)
        self.assertNotIn('Running dev-server commit:', result.stdout)
        self.assertFalse((self.root / 'ssh.log').exists())


if __name__ == '__main__':
    unittest.main()
