"""Embed the Lite3 package build identity in wheels and source archives."""
from pathlib import Path
import shutil
import sys

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist


ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / 'src' / 'lite3'
sys.path.insert(0, str(ROOT / 'src'))
from lite3 import provenance  # noqa: E402


class BuildPy(build_py):
    def run(self):
        if getattr(self, 'editable_mode', False):
            return super().run()
        info = provenance.sdk_build_info(PACKAGE)
        output = (Path(self.build_lib) / 'lite3').resolve()
        if output == PACKAGE or output in PACKAGE.parents or PACKAGE in output.parents:
            raise ValueError('The wheel staging directory must be separate from its sources')
        if output.exists():
            shutil.rmtree(str(output))
        super().run()
        files = list(provenance.source_files(output))
        provenance.write_manifest(output / '_build.json', provenance.with_files(info, files), files)


class SdistCommand(sdist):
    def make_release_tree(self, base_dir, files):
        info = provenance.sdk_build_info(PACKAGE)
        super().make_release_tree(base_dir, files)
        output = Path(base_dir) / 'src' / 'lite3'
        contents = list(provenance.source_files(output))
        provenance.write_manifest(output / '_build.json', provenance.with_files(info, contents), contents)


setup(cmdclass={'build_py': BuildPy, 'sdist': SdistCommand})
