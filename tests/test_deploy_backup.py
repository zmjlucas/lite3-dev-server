"""Check deployment archive rotation on the target filesystem."""
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from lite3.tools.remote.deploy_helper import backup


class DeployBackupTests(unittest.TestCase):
    def test_replace_all_previous_archives_with_the_current_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            systemd = home / 'systemd'
            server = home / 'lite3-dev-server' / 'releases' / 'previous' / 'server.py'
            override = systemd / 'lite3-camera-server.service.d' / 'override.conf'
            for path in (server, override):
                path.parent.mkdir(parents=True)
                path.write_bytes(b'current')
            unrelated = home / 'personal-backup.tar.gz'
            unrelated.write_bytes(b'keep')
            for name in ('a2b3c4d5', 'AMg7j945'):
                (home / ('lite3-dev-server-backup-' + name + '.tar.gz')).touch()

            for data in (b'first', b'second'):
                server.write_bytes(data)
                result = backup(home, systemd)
                archive = Path(result['path'])
                self.assertEqual(list(home.glob('lite3-dev-server-backup-*.tar.gz')), [archive])
                self.assertEqual(archive.stat().st_size, result['size'])
                with tarfile.open(archive, 'r:gz') as saved:
                    for path in (server, override):
                        name = path.relative_to(path.anchor).as_posix()
                        self.assertEqual(saved.extractfile(name).read(), path.read_bytes())
                self.assertEqual(unrelated.read_bytes(), b'keep')

    def test_keep_archives_when_there_is_no_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            previous = home / 'lite3-dev-server-backup-12345678.tar.gz'
            previous.write_bytes(b'keep')
            self.assertIsNone(backup(home, home / 'systemd'))
            self.assertEqual(previous.read_bytes(), b'keep')

    def test_failed_writes_leave_no_old_or_partial_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / 'lite3-dev-server').mkdir()
            (home / 'lite3-dev-server-backup-12345678.tar.gz').touch()
            with patch.object(tarfile, 'open', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(OSError, 'disk full'):
                    backup(home, home / 'systemd')
            self.assertEqual(list(home.glob('lite3-dev-server-backup-*.tar.gz')), [])
