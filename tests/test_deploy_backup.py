"""Check the archive made on the deployment host."""
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class DeployBackupTests(unittest.TestCase):
    def test_archive_preserves_previous_files_and_reports_its_byte_size(self):
        with tempfile.TemporaryDirectory(prefix='lite3-backup-test-') as directory:
            root = Path(directory)
            home = root / 'home' / 'ysc'
            systemd = root / 'etc' / 'systemd' / 'system'
            (home / 'lite3-dev-server').mkdir(parents=True)
            (home / 'lite3-camera-server').mkdir()
            systemd.mkdir(parents=True)
            server = home / 'lite3-dev-server' / 'server.py'
            service = systemd / 'lite3-dev-server.service'
            camera = home / 'lite3-camera-server' / 'camera.py'
            legacy_unit = systemd / 'lite3-camera-server.service'
            override = systemd / 'lite3-dev-server.service.d' / 'override.conf'
            override.parent.mkdir()
            files = {server: b'server contents', service: b'service contents', camera: b'camera contents',
                     legacy_unit: b'legacy contents', override: b'override contents'}
            for path, content in files.items():
                path.write_bytes(content)
            command = (
                'import json, sys; from pathlib import Path; '
                'from src.remote.deploy_helper import backup; '
                'print(json.dumps(backup(Path(sys.argv[1]), Path(sys.argv[2]))))'
            )
            result = subprocess.run([sys.executable, '-c', command, str(home), str(systemd)],
                                    cwd=str(ROOT), text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(result.returncode, 0, result.stderr)
            details = json.loads(result.stdout)
            archive = Path(details['path'])
            self.assertEqual(details['size'], archive.stat().st_size)
            with tarfile.open(str(archive), 'r:gz') as saved:
                for path, content in files.items():
                    self.assertEqual(saved.extractfile(path.relative_to(path.anchor).as_posix()).read(), content)

    def test_empty_host_does_not_create_a_backup(self):
        from src.remote.deploy_helper import backup

        with tempfile.TemporaryDirectory(prefix='lite3-empty-backup-') as directory:
            home = Path(directory) / 'home'
            home.mkdir()
            self.assertIsNone(backup(home, Path(directory) / 'systemd'))
            self.assertEqual(list(home.iterdir()), [])

    def test_failed_archive_is_removed(self):
        from src.remote.deploy_helper import backup

        with tempfile.TemporaryDirectory(prefix='lite3-failed-backup-') as directory:
            home = Path(directory) / 'home'
            (home / 'lite3-dev-server').mkdir(parents=True)
            with patch('src.remote.deploy_helper.tarfile.open', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    backup(home, Path(directory) / 'systemd')
            self.assertEqual([path.name for path in home.iterdir()], ['lite3-dev-server'])


if __name__ == '__main__':
    unittest.main()
