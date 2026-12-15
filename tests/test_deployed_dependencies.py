"""Verify deployment archives before the server can use them."""
import contextlib
import hashlib
import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile


class DeployedDependenciesTests(TestCase):
    def test_publication_requires_a_complete_verified_release(self):
        from lite3 import bundle
        from lite3.tools import launcher
        from lite3.tools.remote import install_service

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            previous = root / 'current'
            previous.mkdir()
            original = previous / 'original'
            original.write_text('selected')
            uploads = []
            commands = []
            def capture(command):
                commands.append(command)
                if command[0] == 'scp':
                    uploads.append(Path(shutil.copy(command[-2], root)))
                return 0

            args = launcher.parser().parse_args(['deploy', 'robot', '--backend', 'none', '--direct'])
            with patch.object(launcher.subprocess, 'call', side_effect=capture), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.deploy(args, None), 0)
            upload, = uploads
            with ZipFile(upload) as archive:
                build = json.loads(archive.read('_build.json'))['build_id']
            data = upload.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            self.assertIn(digest, commands[-1][-1])
            self.assertIn(build, commands[-1][-1])
            upload.write_bytes(data[:200])
            with self.assertRaisesRegex(ValueError, 'damaged upload'):
                install_service.stage_release(root, upload.name, digest, build)
            self.assertEqual(original.read_text(), 'selected')
            upload.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'expected build'):
                install_service.stage_release(root, upload.name, digest, 'sha256:' + '0' * 64)
            self.assertEqual(original.read_text(), 'selected')
            staged = install_service.stage_release(root, upload.name, digest, build)
            self.assertEqual(bundle.server_build_info(staged).build_id, build)
            self.assertEqual(original.read_text(), 'selected')
