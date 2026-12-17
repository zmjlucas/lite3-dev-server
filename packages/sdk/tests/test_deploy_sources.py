"""Test service selection, build identity and activation at the SSH boundary."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from lite3.connection import Profile
from lite3.deployment import Service
from lite3.deployment.payload import branch_payload, inspect_payload


class DeploymentSourceTests(unittest.TestCase):
    def test_branch_payload_uses_the_selected_package_and_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = Path(__file__).resolve().parents[3]
            original_run = subprocess.run

            def run(command, **options):
                if command[0] != 'git':
                    return original_run(command, **options)
                if command[1] == 'clone':
                    self.assertEqual(command[command.index('--branch') + 1], 'dev')
                    source = Path(command[-1])
                    for folder in ('packages', 'services'):
                        shutil.copytree(package / folder, source / folder, ignore=shutil.ignore_patterns('__pycache__'))
                    shutil.copy(package / 'LICENSE', source)
                    (source / 'VERSION').write_text('9.0.0', encoding='utf-8')
                return subprocess.CompletedProcess(command, 0, stdout='a' * 40)

            with patch('subprocess.run', side_effect=run):
                output = root / 'service.zip'
                selected = branch_payload('dev', output)
            self.assertEqual(selected.version, '9.0.0')
            self.assertEqual(inspect_payload(output), selected)

    def test_upgrade_uses_local_payload_and_verifies_the_activated_build(self):
        calls = []
        service = Service(Profile(host='robot'))

        def run(command, **kwargs):
            calls.append(command)
            if 'inspect(port,' in command[-1]:
                return json.dumps({'installed': True})
            if command[-1].endswith(' backup'):
                return json.dumps({'path': 'previous.tar.gz'})
            return ''

        with patch.object(service.remote, 'run', side_effect=run):
            result = service.upgrade()
        commands = [call[-1] for call in calls]
        self.assertIn(' idle ', commands[1])
        self.assertEqual(result.backup, 'previous.tar.gz')
        self.assertIn('--expect-build ' + result.build_id, commands[-1])

    def test_busy_owner_prevents_upload_and_restart(self):
        service = Service(Profile(host='robot'))
        with patch.object(service.remote, 'run',
                          side_effect=['{"installed": true}', RuntimeError('Control is busy.')]) as command:
            with self.assertRaisesRegex(RuntimeError, 'busy'):
                service.upgrade()
            self.assertTrue(all(call.args[0][0] == 'ssh' for call in command.call_args_list))
