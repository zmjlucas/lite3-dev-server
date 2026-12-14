"""Check source selection and failure guidance for the deploy command."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.tools import deploy


BUILD = 'sha256:' + 'a' * 64


class DeploymentSourceTests(unittest.TestCase):
    def run_deploy(self, *arguments, git_available=True, clone_failure=False, ssh_failure=False,
                   repository='fixture-repository', build=BUILD):
        output, errors = io.StringIO(), io.StringIO()
        launchers = []

        def which(name):
            return None if name == 'git' and not git_available else '/fake/' + name

        def run(command, **_kwargs):
            if command[0] == '/fake/git' and clone_failure:
                raise subprocess.CalledProcessError(128, command)
            if command[0] == '/fake/git':
                if command[1] == 'clone':
                    source = Path(command[-1])
                    (source / 'src' / 'lite3' / 'tools').mkdir(parents=True)
                    (source / 'src' / 'lite3' / 'tools' / 'launcher.py').touch()
                    (source / 'VERSION').write_text('9.0.0', encoding='utf-8')
                return SimpleNamespace(returncode=0, stdout='a' * 40)
            return SimpleNamespace(returncode=1, stdout='')

        def remote_action(_target, _route, action, _helper, _env):
            if ssh_failure:
                raise subprocess.CalledProcessError(255, ['ssh'])
            return 'null' if action == 'backup' else 'Robot control is idle.'

        def stream_launcher(command, env, _verbose):
            launchers.append((command, env.copy()))
            if command[3] == 'deploy' and build is not None:
                result = Path(command[command.index('--result-file') + 1])
                result.write_text(json.dumps({'build_id': build}), encoding='utf-8')

        with patch.dict(os.environ, LITE3_DEV_SERVER_REPOSITORY=repository), \
                patch.object(deploy.shutil, 'which', side_effect=which), \
                patch.object(deploy.subprocess, 'run', side_effect=run), \
                patch.object(deploy, 'remote_action', side_effect=remote_action), \
                patch.object(deploy, 'stream_launcher', side_effect=stream_launcher), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                code = deploy.main(list(arguments))
            except SystemExit as error:
                code = error.code
        return code, output.getvalue(), errors.getvalue(), launchers

    def test_default_and_local_use_the_installed_launcher_without_git(self):
        launcher = Path(deploy.__file__).resolve().parent / 'launcher.py'
        for source in ([], ['--source', 'local']):
            with self.subTest(source=source):
                code, output, errors, launchers = self.run_deploy(*source, '--direct', git_available=False)
                self.assertEqual(code, 0, errors)
                self.assertEqual(len(launchers), 2)
                self.assertEqual(Path(launchers[0][0][2]), launcher)
                self.assertEqual(Path(launchers[0][1]['PYTHONPATH'].split(os.pathsep)[0]),
                                 launcher.parents[2])
                self.assertEqual(launchers[1][0][-2:], ['--expect-build', BUILD])
                self.assertIn('installed package', output.lower())

    def test_source_requires_local_or_an_explicit_branch_and_latest(self):
        for source in ('latest', 'dev', ':latest', 'dev:1234', 'main:latest:latest'):
            with self.subTest(source=source):
                code, _, errors, launchers = self.run_deploy('--source', source)
                self.assertEqual(code, 2)
                self.assertIn('local', errors)
                self.assertIn(':latest', errors)
                self.assertFalse(launchers)

    def test_local_and_dev_compare_the_installed_client_with_main(self):
        for source in ('local', 'dev:latest'):
            with self.subTest(source=source), patch.object(deploy, 'local_release', return_value='0.9.9'), \
                    patch.object(deploy, 'urlopen', return_value=io.BytesIO(b'0.10.0\n')) as request:
                code, output, errors, launchers = self.run_deploy('--source', source,
                                                                  repository=deploy.DEFAULT_REPOSITORY)
                self.assertEqual(code, 0, errors)
                self.assertIn('0.10.0 is available on main', output)
                self.assertIn('installed client is 0.9.9', output)
                self.assertTrue(request.call_args.args[0].full_url.endswith('/lite3-dev-server/contents/VERSION?ref=main'))
                self.assertGreater(request.call_args.kwargs['timeout'], 0)
                launcher = Path(launchers[0][0][2])
                self.assertEqual(launcher == Path(deploy.__file__).with_name('launcher.py'), source == 'local')

    def test_explicit_main_checks_the_downloaded_version(self):
        with patch.object(deploy, 'local_release', return_value='1.0.0'), patch.object(deploy, 'urlopen') as request:
            code, output, errors, _ = self.run_deploy('--source', 'main:latest', repository=deploy.DEFAULT_REPOSITORY)
            self.assertEqual(code, 0, errors)
            self.assertIn('9.0.0 is available on main', output)
            request.assert_not_called()

    def test_branch_launcher_passes_the_deployed_build_to_restart(self):
        code, _, errors, launchers = self.run_deploy('--source', 'dev:latest')
        self.assertEqual(code, 0, errors)
        upload, restart = (command for command, _ in launchers)
        self.assertEqual(upload[3], 'deploy')
        self.assertIn('--result-file', upload)
        self.assertEqual(restart[3:5], ['service', 'restart'])
        self.assertEqual(restart[-2:], ['--expect-build', BUILD])

    def test_restart_requires_a_complete_deployment_result(self):
        for build in (None, 'sha256:abc', 123):
            with self.subTest(build=build):
                code, _, errors, launchers = self.run_deploy(build=build)
                self.assertEqual(code, 1, errors)
                self.assertIn('deployment result', errors)
                self.assertEqual([command[3] for command, _ in launchers], ['deploy'])

    def test_unavailable_or_older_main_does_not_disrupt_deployment(self):
        for reply in (TimeoutError(), io.BytesIO(b'unknown'), io.BytesIO(b'0.9.9'), io.BytesIO(b'0.10.0')):
            with self.subTest(reply=reply), patch.object(deploy, 'local_release', return_value='0.10.0'), \
                    patch.object(deploy, 'urlopen', side_effect=[reply]):
                code, output, errors, launchers = self.run_deploy(repository=deploy.DEFAULT_REPOSITORY)
                self.assertEqual(code, 0, errors)
                self.assertEqual(len(launchers), 2)
                self.assertNotIn('available on main', output + errors)
                self.assertNotIn('ERROR', errors)

    def test_failed_clone_suggests_local_without_changing_source(self):
        code, _output, errors, launchers = self.run_deploy('--source', 'dev:latest', clone_failure=True)
        self.assertEqual(code, 128)
        self.assertFalse(launchers)
        self.assertIn('--source local', errors)
        self.assertIn('repository', errors.lower())

    def test_robot_connection_failure_does_not_suggest_changing_source(self):
        code, _output, errors, _launchers = self.run_deploy(ssh_failure=True)
        self.assertEqual(code, 255)
        self.assertNotIn('--source local', errors)


if __name__ == '__main__':
    unittest.main()
