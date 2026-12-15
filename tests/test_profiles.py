"""Check saved route snapshots independently of HTTP availability."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lite3.connection import Connection, Profile, list_profiles, load_profile, save_profile


class ProfileTests(unittest.TestCase):
    def test_edit_changes_only_the_next_connection(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                'os.environ', LITE3_PROFILES=str(Path(directory) / 'saved profiles.json')):
            first = Profile('field', host='192.168.1.103', direct=True,
                            constraints={'limits': {'speed': .1}})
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

    def test_saved_routes_reject_embedded_credentials(self):
        for route in ({'url': 'http://user:secret@robot'}, {'host': 'user:secret@robot'}):
            with self.subTest(route=route), self.assertRaises(ValueError):
                Profile(**route)
