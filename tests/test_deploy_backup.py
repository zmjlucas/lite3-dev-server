"""Check deployment archive rotation on the target filesystem."""
import tarfile
import tempfile
import unittest
from pathlib import Path

from lite3.deployment.remote_helpers.deploy_helper import backup


class DeployBackupTests(unittest.TestCase):
    def test_replace_all_previous_archives_with_the_current_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            systemd = home / 'systemd'
            server = home / 'lite3-dev-server' / 'releases' / 'previous' / 'server.py'
            override = systemd / 'lite3-dev-server.service.d' / 'override.conf'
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
