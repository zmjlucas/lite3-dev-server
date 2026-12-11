"""Verify the full package keeps its files during deployment staging."""
import contextlib
import io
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
        import json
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
            entry = root / 'lite3-dev-server' / 'lite3' / 'server' / '__main__.py'
            entry.parent.mkdir(parents=True)
            entry.write_text('', encoding='utf-8')
            units = []

            def run(command, **_kwargs):
                if command[0] == 'install':
                    units.append(Path(command[-2]).read_text(encoding='utf-8'))
                return SimpleNamespace(stdout='')

            with patch.object(install_service.os, 'getuid', return_value=0, create=True), \
                    patch.object(install_service.subprocess, 'run', side_effect=run), \
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    install_service.install_service(root, [])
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
            self.assertIn('WorkingDirectory={}\n'.format(str(root / 'lite3-dev-server').replace('%', '%%')),
                          units[0])
            self.assertIn('"-m" "lite3.server"', units[0])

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
            copied = []

            def capture(command):
                if command[0] == 'scp':
                    files = [Path(value) for value in command[1:-1] if Path(value).is_file()]
                    copied.append((command[-1], [(path.name, path.read_bytes() if path.suffix == '.zip'
                                                  else path.read_text(encoding='utf-8'))
                                                  for path in files]))
                return 0

            def manifest(_directory, path, _files):
                Path(path).write_text('{}', encoding='utf-8')
                return SimpleNamespace(build_id='sha256:test')

            args = launcher.parser().parse_args(['deploy', 'robot', '--backend', 'none', '--direct'])
            with patch.object(launcher, 'SERVER_BUNDLE', bundle), \
                    patch.object(launcher, 'write_deployment_manifest', side_effect=manifest), \
                    patch.object(launcher.subprocess, 'call', side_effect=capture), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(launcher.deploy(args, None), 0)
        self.assertIn(('robot:lite3-dev-server/lite3/one/', [('__init__.py', 'first'), ('camera.py', 'third')]), copied)
        self.assertIn(('robot:lite3-dev-server/lite3/two/', [('__init__.py', 'second')]), copied)
