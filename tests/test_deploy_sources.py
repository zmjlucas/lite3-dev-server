"""Check deployment sources and the build ID used for restart."""
import contextlib
import io
import json
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lite3.tools import deploy

BUILD = 'sha256:' + 'a' * 64


class DeploymentSourceTests(unittest.TestCase):
    def run_deploy(self, *arguments, git_available=True, build=BUILD, identity=None, branch_layout=""):
        output, errors = io.StringIO(), io.StringIO()
        launchers = []

        def which(name):
            return None if name == 'git' and not git_available else '/fake/' + name

        def run(command, **_kwargs):
            if command[0] == '/fake/git':
                if command[1] == 'clone':
                    self.assertEqual(command[command.index('--branch') + 1], 'dev')
                    source = Path(command[-1])
                    (source / branch_layout / 'lite3' / 'tools').mkdir(parents=True)
                    (source / branch_layout / 'lite3' / 'tools' / 'launcher.py').touch()
                    (source / 'VERSION').write_text('9.0.0', encoding='utf-8')
                return SimpleNamespace(returncode=0, stdout='a' * 40)
            if '-O' in command and 'check' in command:
                if identity is None:
                    raise subprocess.CalledProcessError(1, command)
                return SimpleNamespace(returncode=0)
            if command[-1] == 'python3 - identity':
                return SimpleNamespace(returncode=0, stdout=json.dumps(identity))
            return SimpleNamespace(returncode=1, stdout='')

        def remote_action(_target, _route, action, _helper, _env):
            return 'null' if action == 'backup' else 'Robot control is idle.'

        def stream_launcher(command, env, _verbose):
            launchers.append((command, env.copy()))
            if command[3] == 'deploy' and build is not None:
                result = Path(command[command.index('--result-file') + 1])
                result.write_text(json.dumps({'build_id': build}), encoding='utf-8')

        with patch.dict(os.environ, LITE3_DEV_SERVER_REPOSITORY='fixture-repository'), \
                patch.object(deploy.shutil, 'which', side_effect=which), \
                patch.object(deploy.subprocess, 'run', side_effect=run), \
                patch.object(deploy, 'remote_action', side_effect=remote_action), \
                patch.object(deploy, 'stream_launcher', side_effect=stream_launcher), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = deploy.main(list(arguments))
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
                self.assertIn('client: {}, server: unknown'.format(deploy.local_release()), output)

    def test_branch_launcher_passes_the_deployed_build_to_restart(self):
        identity = {'commit': 'bcd123' + '0' * 34, 'release': '8.7.6'}
        code, output, errors, launchers = self.run_deploy('--source', 'dev:latest', identity=identity)
        self.assertEqual(code, 0, errors)
        self.assertIn('client: {}, server: 8.7.6'.format(deploy.local_release()), output)
        self.assertIn('Running dev-server commit: bcd123', output)
        upload, restart = (command for command, _ in launchers)
        self.assertEqual(Path(upload[2]).parts[-4:], ('source', 'lite3', 'tools', 'launcher.py'))
        self.assertEqual(Path(launchers[0][1]['PYTHONPATH'].split(os.pathsep)[0]), Path(upload[2]).parents[2])
        self.assertEqual(upload[3], 'deploy')
        self.assertIn('--result-file', upload)
        self.assertEqual(restart[3:5], ['service', 'restart'])
        self.assertEqual(restart[-2:], ['--expect-build', BUILD])

        code, _, errors, launchers = self.run_deploy('--source', 'dev:latest', branch_layout='src')
        self.assertEqual(code, 0, errors)
        self.assertEqual(Path(launchers[0][0][2]).parts[-4:], ('src', 'lite3', 'tools', 'launcher.py'))

    def test_restart_requires_a_complete_deployment_result(self):
        for build in (None, 'sha256:abc', 123):
            with self.subTest(build=build):
                code, _, errors, launchers = self.run_deploy(build=build)
                self.assertEqual(code, 1, errors)
                self.assertIn('deployment result', errors)
                self.assertEqual([command[3] for command, _ in launchers], ['deploy'])
