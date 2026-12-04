"""Check source selection and failure guidance for the deploy command."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.tools import deploy


BUILD = 'sha256:' + 'a' * 64


class OfflineDeployTests(unittest.TestCase):
    def run_deploy(self, *arguments, git_available=True, clone_failure=False, ssh_failure=False):
        output, errors = io.StringIO(), io.StringIO()
        launchers = []

        def which(name):
            return None if name == 'git' and not git_available else '/fake/' + name

        def run(command, **_kwargs):
            if command[0] == '/fake/git' and clone_failure:
                raise subprocess.CalledProcessError(128, command)
            if command[0] == 'ssh':
                return SimpleNamespace(returncode=0, stdout='inactive')
            return SimpleNamespace(returncode=1, stdout='')

        def remote_action(_target, _route, action, _helper, _env):
            if ssh_failure:
                raise subprocess.CalledProcessError(255, ['ssh'])
            return 'null' if action == 'backup' else 'Robot control is idle.'

        def stream_launcher(command, env, _verbose):
            launchers.append((command, env.copy()))
            return BUILD

        with patch.object(deploy.shutil, 'which', side_effect=which), \
                patch.object(deploy.subprocess, 'run', side_effect=run), \
                patch.object(deploy, 'remote_action', side_effect=remote_action), \
                patch.object(deploy, 'stream_launcher', side_effect=stream_launcher), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            try:
                code = deploy.main(list(arguments))
            except SystemExit as error:
                code = error.code
        return code, output.getvalue(), errors.getvalue(), launchers

    def test_offline_uses_installed_launcher_without_git(self):
        code, output, errors, launchers = self.run_deploy('--offline', '--direct', git_available=False)
        self.assertEqual(code, 0, errors)
        self.assertEqual(len(launchers), 2)
        launcher = Path(deploy.__file__).resolve().parent / 'launcher.py'
        self.assertEqual(Path(launchers[0][0][2]), launcher)
        self.assertEqual(Path(launchers[0][1]['PYTHONPATH'].split(os.pathsep)[0]),
                         launcher.parents[2])
        self.assertEqual(launchers[1][0][-2:], ['--expect-build', BUILD])
        self.assertIn('installed package', output.lower())
        self.assertNotIn('--branch', errors)

    def test_offline_warns_when_branch_is_supplied(self):
        code, _output, errors, _launchers = self.run_deploy('--offline', '--branch', 'dev', git_available=False)
        self.assertEqual(code, 0, errors)
        self.assertIn('--branch', errors)
        self.assertIn('ignored', errors.lower())

    def test_failed_clone_suggests_offline(self):
        code, _output, errors, _launchers = self.run_deploy('--direct', clone_failure=True)
        self.assertEqual(code, 128)
        self.assertIn('--offline', errors)
        self.assertIn('repository', errors.lower())

    def test_robot_connection_failure_does_not_suggest_offline(self):
        code, _output, errors, _launchers = self.run_deploy('--offline', ssh_failure=True)
        self.assertEqual(code, 255)
        self.assertNotIn('--offline', errors)


if __name__ == '__main__':
    unittest.main()
