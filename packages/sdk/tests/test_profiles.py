"""Check saved route snapshots independently of HTTP availability."""

from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from lite3.connection import Connection, Profile, list_profiles, load_profile, save_profile
from lite3.deployment import Service


class ProfileTests(unittest.TestCase):
    def test_edit_changes_only_the_next_connection(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict('os.environ', LITE3_PROFILES=str(Path(directory) / 'saved profiles.json')),
        ):
            first = Profile(
                'field', host='192.168.1.103', direct=True, constraints={'limits': {'speed': 0.1}}
            )
            save_profile(first)
            with Connection.open(load_profile('field')) as earlier:
                replacement = Profile('field', url='http://127.0.0.1:18080/')
                save_profile(replacement)
                self.assertEqual(list_profiles(), (replacement,))
                with Connection.open(load_profile('field')) as later:
                    self.assertEqual(earlier.url, 'http://192.168.1.103:8080')
                    self.assertEqual(earlier.profile.constraints, first.constraints)
                    self.assertEqual(later.url, 'http://127.0.0.1:18080')
                    self.assertFalse(later.owns_tunnel)

    def test_first_ssh_connection_explains_how_to_verify_each_host(self):
        for jump, command in ((None, 'ssh ysc@robot'), ('gateway', 'ssh -J ysc@gateway ysc@robot')):
            profile = Profile(host='robot', jump=jump)
            with (
                self.subTest(jump=jump),
                patch('lite3.connection.tunnel.free_port', return_value=8099),
                patch('lite3.connection.tunnel.existing_session_options', return_value=[]),
                patch('subprocess.Popen') as process,
            ):
                process.return_value.poll.return_value = 255
                with self.assertRaisesRegex(OSError, command) as error:
                    Connection.open(profile, password='test-secret')
                self.assertIn('fingerprint', str(error.exception))
                self.assertNotIn('test-secret', str(error.exception))
                if jump:
                    self.assertIn('ssh ysc@gateway', str(error.exception))
                failure = subprocess.CompletedProcess([], 255, stderr='Host key verification failed.')
                with (
                    patch('subprocess.run', return_value=failure),
                    self.assertRaisesRegex(RuntimeError, command),
                ):
                    Service(profile, password='test-secret').inspect()

    def test_saved_routes_reject_embedded_credentials(self):
        for route in ({'url': 'http://user:secret@robot'}, {'host': 'user:secret@robot'}):
            with self.subTest(route=route), self.assertRaises(ValueError):
                Profile(**route)


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_viewing_skips_ssh_and_deployment_reports_missing_tools(self):
        from lite3.sdk import ssh_setup

        with patch('shutil.which', return_value=None):
            profile = Profile(direct=True)
            self.assertTrue((await ssh_setup(profile)).verified)
            self.assertEqual((await ssh_setup(profile, deployment=True)).missing_tools, ('ssh', 'scp'))
