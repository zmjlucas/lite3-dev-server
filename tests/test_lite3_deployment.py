"""Verify the full package keeps its files during deployment staging."""
import contextlib
import io
import json
from zipfile import ZipFile
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class PackageDeploymentTests(unittest.TestCase):
    def test_doctor_bootstraps_packaged_modules_before_deployment(self):
        import base64
        import shlex
        import subprocess
        import sys
        import zlib
        from lite3.tools import launcher

        with tempfile.TemporaryDirectory() as directory:
            args = launcher.parser().parse_args(['doctor', 'robot', '--direct', '--install-dir', directory])
            command = shlex.split(launcher.doctor_script(args))
            bootstrap, packed = command[-2:]
            sources = json.loads(zlib.decompress(base64.b64decode(packed)))
            # Keep module loading and report rendering real; avoid host inspection in this check.
            sources[0] = sources[0].replace(
                "if __name__ == '__main__':",
                "collect_report = lambda options, probe: {'bundle': runtime_info.bundle_version(options['install_dir'])}\n"
                "check = lambda *args: None\n"
                "if __name__ == '__main__':")
            packed = base64.b64encode(zlib.compress(json.dumps(sources).encode('utf-8'))).decode('ascii')
            result = subprocess.run([sys.executable, '-B', '-c', bootstrap, packed],
                                    text=True, capture_output=True, timeout=3, check=True)
        self.assertIn('BUNDLE', result.stdout)
        self.assertIn('lite3/server/__main__.py', result.stdout)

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

    def test_conflicting_camera_unit_blocks_installation_before_service_changes(self):
        from lite3.tools.remote import install_service

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / 'lite3-dev-server' / 'releases' / 'new'
            entry = release / 'lite3' / 'server' / '__main__.py'
            entry.parent.mkdir(parents=True)
            entry.touch()
            for active, enabled in (('active', 'disabled'), ('inactive', 'enabled')):
                responses = [SimpleNamespace(stdout=''), SimpleNamespace(stdout=install_service.LEGACY_SERVICE),
                             SimpleNamespace(stdout=f'ActiveState={active}\nUnitFileState={enabled}\n')]
                with self.subTest(active=active, enabled=enabled), \
                        patch.object(install_service.subprocess, 'run', side_effect=responses):
                    with self.assertRaisesRegex(RuntimeError, 'Stop and disable'):
                        install_service.install_service(root, [], release)
                    self.assertFalse((release / install_service.SERVICE).exists())

    def test_nested_files_with_the_same_name_keep_their_contents(self):
        try:
            from lite3.tools import launcher
        except ImportError as error:
            self.fail('The packaged deployment launcher must import: {}'.format(error))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            first = root / 'one' / '__init__.py'
            third = root / 'one' / 'camera.py'
            second = root / 'two' / '__init__.py'
            for path, content in ((first, 'first'), (third, 'third'), (second, 'second')):
                path.parent.mkdir(exist_ok=True)
                path.write_text(content, encoding='utf-8')
            bundle = ((first, 'lite3-dev-server/lite3/one/'),
                      (third, 'lite3-dev-server/lite3/one/'),
                      (second, 'lite3-dev-server/lite3/two/'))
            copied = {}

            def capture(command):
                if command[0] == 'scp':
                    with ZipFile(command[-2]) as upload:
                        copied.update((name, upload.read(name)) for name in upload.namelist())
                return 0

            def manifest(_directory, path, _files):
                Path(path).write_text('{}', encoding='utf-8')
                return SimpleNamespace(build_id='sha256:' + 'f' * 64)

            result = root / 'deployment.json'
            args = launcher.parser().parse_args(['deploy', 'robot', '--backend', 'none', '--direct',
                                                 '--result-file', str(result)])
            with patch.object(launcher, 'SERVER_BUNDLE', bundle), \
                    patch.object(launcher, 'write_deployment_manifest', side_effect=manifest), \
                    patch.object(launcher.subprocess, 'call', side_effect=capture), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.deploy(args, None), 0)
            self.assertEqual(json.loads(result.read_text()), {'build_id': 'sha256:' + 'f' * 64})
        self.assertEqual(copied['lite3/one/__init__.py'], b'first')
        self.assertEqual(copied['lite3/one/camera.py'], b'third')
        self.assertEqual(copied['lite3/two/__init__.py'], b'second')

    def test_only_explicit_live_passive_capture_gets_the_service_grant(self):
        from lite3.tools.remote import install_service

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            releases = root / 'lite3-dev-server' / 'releases'
            def run(command, **_kwargs):
                return SimpleNamespace(stdout='')

            for index, (mode, passive, granted) in enumerate((
                    ('readonly', True, True), ('hardware', True, True), ('disabled', True, False),
                    ('readonly', False, False), ('hardware', False, False))):
                release = releases / str(index)
                entry = release / 'lite3' / 'server' / '__main__.py'
                entry.parent.mkdir(parents=True)
                entry.touch()
                options = ['--control-mode', mode] + (['--dog-state-interface', 'eth0'] if passive else [])
                with self.subTest(mode=mode, passive=passive), \
                        patch.object(install_service.os, 'getuid', return_value=0, create=True), \
                        patch.object(install_service.subprocess, 'run', side_effect=run), \
                        contextlib.redirect_stdout(io.StringIO()):
                    install_service.install_service(root, options, release)
                    unit = (release / install_service.SERVICE).read_text()
                    self.assertEqual("AmbientCapabilities=CAP_NET_RAW" in unit, granted)
                    self.assertEqual("CapabilityBoundingSet=CAP_NET_RAW" in unit, granted)
                    self.assertEqual((releases.parent / "current").resolve(), release)
                    if index:
                        self.assertTrue((releases / str(index - 1) / install_service.SERVICE).is_file())
