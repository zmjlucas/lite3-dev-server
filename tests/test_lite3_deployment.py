"""Verify the service payload in its own installation directory."""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class PackageDeploymentTests(unittest.TestCase):
    def test_service_starts_the_installed_package_from_its_directory(self):
        from lite3.deployment.remote_helpers import install_service, manage_service

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / 'robot home % path'
            release = root / 'lite3-dev-server' / 'releases' / 'installed'
            from lite3.deployment.payload import build_payload
            from lite3.bundle import server_build_info
            payload = root / 'service payload.zip'
            root.mkdir()
            build = build_payload(Path(__file__).resolve().parents[1], payload)
            with ZipFile(payload) as archive:
                archive.extractall(release)
            self.assertEqual(server_build_info(release), build)
            units = []

            def run(command, **_kwargs):
                if command[1] == 'list-unit-files':
                    return SimpleNamespace(stdout=install_service.LEGACY_SERVICE)
                if command[-1] == install_service.LEGACY_SERVICE:
                    return SimpleNamespace(stdout='ActiveState=inactive\nUnitFileState=disabled\n')
                if command[0] == 'install':
                    units.append(Path(command[-2]).read_text(encoding='utf-8'))
                return SimpleNamespace(stdout='')

            with patch.object(install_service.os, 'getuid', return_value=0, create=True), \
                    patch.object(install_service.subprocess, 'run', side_effect=run), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.ExitStack() as stack:
                if sys.platform == 'win32':
                    # Windows cannot replace an existing directory link in one rename.
                    replace = Path.replace

                    def replace_link(link, target):
                        if link.is_symlink() and target.is_symlink():
                            target.unlink()
                        return replace(link, target)

                    stack.enter_context(patch.object(Path, 'replace', replace_link))
                try:
                    install_service.install_service(root, [], release)
                    current = release.parents[1] / 'current'
                    manager = manage_service.ServiceManager()
                    manager.select_release(current)
                    self.assertEqual(manager.expect_build, build.build_id)
                    with self.assertRaisesRegex(RuntimeError, 'Installed build changed'):
                        manage_service.ServiceManager(expect_build='sha256:' + '0' * 64).select_release(current)
                    second = release.parent / 'second'
                    with ZipFile(payload) as archive:
                        archive.extractall(second)
                    install_service.install_service(root, ['--source', 'none'], second)
                    self.assertEqual((release.parents[1] / 'previous').resolve(), release)
                    install_service.rollback(root, build.build_id)
                    self.assertEqual((release.parents[1] / 'current').resolve(), release)
                    self.assertEqual((release.parents[1] / 'previous').resolve(), second)
                except RuntimeError as error:
                    self.fail('The installed package must be accepted: {}'.format(error))
            self.assertEqual(units, [units[0], units[1], units[0]])
            analyzer = shutil.which('systemd-analyze')
            if sys.platform.startswith('linux') and analyzer:
                unit = Path(directory) / install_service.SERVICE
                unit.write_text(units[0], encoding='utf-8')
                result = subprocess.run([analyzer, 'verify', str(unit)],
                                        capture_output=True, text=True, timeout=2)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('WorkingDirectory={}\n'.format(str(release).replace('%', '%%')),
                          units[0])
            self.assertIn('"-m" "lite3.server"', units[0])
