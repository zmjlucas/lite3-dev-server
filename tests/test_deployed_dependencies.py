"""Check that a staged robot can import Rich without installed packages."""
import contextlib
import io
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]


class DeployedDependenciesTests(TestCase):
    def test_dependency_archive_uses_recorded_files_and_stable_metadata(self):
        from lite3.tools import _dependencies
        from lite3.tools.launcher import read_deploy_source

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            package = root / 'rich'
            package.mkdir()
            source = package / '__init__.py'
            source.write_text('value = 1\n', encoding='utf-8')
            (package / 'unrecorded.txt').write_text('outside the distribution', encoding='utf-8')
            alias = root / 'site-packages-alias'
            try:
                alias.symlink_to(root, target_is_directory=True)
            except OSError:
                alias = root
            distribution = SimpleNamespace(files=[Path('rich/__init__.py')],
                                           locate_file=lambda path: alias / path)
            first, second = root / 'first.zip', root / 'second.zip'
            with patch.object(_dependencies, 'MODULES', ('rich',)), \
                    patch.object(_dependencies, 'DISTRIBUTIONS', ('rich',)), \
                    patch.object(_dependencies.metadata, 'distribution', return_value=distribution):
                os.utime(source, (1_000_000_000, 1_000_000_000))
                _dependencies.write_dependency_archive(first, read_deploy_source)
                os.utime(source, (1_100_000_000, 1_100_000_000))
                _dependencies.write_dependency_archive(second, read_deploy_source)
                linked = package / 'linked.py'
                try:
                    linked.symlink_to(source)
                except OSError:
                    pass
                else:
                    distribution.files.append(Path('rich/linked.py'))
                    with self.assertRaises(OSError):
                        _dependencies.write_dependency_archive(root / 'linked.zip', read_deploy_source)
            with ZipFile(first) as archive:
                self.assertEqual(archive.namelist(), ['rich/__init__.py'])
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_dependency_archive_supports_isolated_robot_import(self):
        from lite3 import bundle
        from lite3.tools._dependencies import write_dependency_archive
        from lite3.tools.launcher import read_deploy_source

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / 'lite3'
            package.mkdir()
            for name in ('__init__.py', '_logging.py'):
                shutil.copyfile(ROOT / 'src' / 'lite3' / name, package / name)
            archive = root / '_lite3_dependencies.zip'
            write_dependency_archive(archive, read_deploy_source)
            source = ('import logging, sys\n'
                      'import lite3._logging, markdown_it, mdurl, pygments, typing_extensions\n'
                      'from rich.logging import RichHandler\n'
                      'assert issubclass(lite3._logging.Lite3RichHandler, RichHandler)\n'
                      'logger = logging.getLogger("isolated")\n'
                      'logger.addHandler(lite3._logging.Lite3RichHandler(sys.stderr))\n'
                      'try:\n'
                      '    raise ValueError("rich error")\n'
                      'except ValueError:\n'
                      '    logger.exception("Failed")\n')
            result = subprocess.run([sys.executable, '-S', '-B', '-c', source], cwd=str(root),
                                    capture_output=True, text=True, timeout=3,
                                    env={'PYTHONPATH': str(root)})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('ValueError: rich error', result.stderr)

            server = package / 'server'
            camera = server / 'camera'
            camera.mkdir(parents=True)
            for name in ('__init__.py', '_logging.py'):
                shutil.copyfile(ROOT / 'src' / 'lite3' / 'server' / name, server / name)
            for name in ('__init__.py', 'wide_angle.py'):
                shutil.copyfile(ROOT / 'src' / 'lite3' / 'server' / 'camera' / name, camera / name)
            worker = subprocess.run([sys.executable, '-S', '-B', '-m', 'lite3.server.camera.wide_angle',
                                     '192.168.1.120', '70'], cwd=str(root), capture_output=True,
                                    text=True, timeout=3, env={'PYTHONPATH': str(root)})
            self.assertEqual(worker.returncode, 2, worker.stderr)
            self.assertEqual(worker.stdout, '')
            self.assertIn('ERROR', worker.stderr)
            self.assertIn('Cannot load OpenCV FFmpeg support', worker.stderr)

            with patch.object(bundle, 'BUNDLE_FILES', ('lite3/__init__.py', 'lite3/_logging.py')):
                captured, missing = bundle.read_bundle(root)
                self.assertEqual(missing, [])
                self.assertIn(archive.name, [name for name, _ in captured])
                expected = bundle.write_deployment_manifest(root, root / '_build.json', captured)
                self.assertEqual(bundle.server_build_info(root), expected)
                with archive.open('ab') as modified:
                    modified.write(b'changed')
                self.assertEqual(bundle.server_build_info(root).build_id, 'unknown')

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
            def capture(command):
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
