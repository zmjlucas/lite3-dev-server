"""Verify the full package keeps its files during deployment staging."""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class PackageDeploymentTests(unittest.TestCase):
    def test_service_starts_the_installed_package_from_its_directory(self):
        from lite3.tools.remote import install_service

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / 'robot home % path'
            release = root / 'lite3-dev-server' / 'releases' / 'installed'
            entry = release / 'lite3' / 'server' / '__main__.py'
            entry.parent.mkdir(parents=True)
            entry.write_text('', encoding='utf-8')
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
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    install_service.install_service(root, [], release)
                except RuntimeError as error:
                    self.fail('The installed package must be accepted: {}'.format(error))
            self.assertEqual(len(units), 1)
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
