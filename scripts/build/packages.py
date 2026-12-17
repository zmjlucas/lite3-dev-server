"""Build the robot ZIP once. Carry its verified bytes into every distribution."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from lite3.deployment.payload import build_payload, inspect_payload
from lite3.provenance import BuildInfo, capture_build, sdk_sources, source_files, with_files, write_manifest


ROOT = Path(__file__).resolve().parents[2]
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
DIST = ROOT / 'dist'


def service(*, rebuild: bool = False) -> Path:
    """Validate a CI input, or build from the current checkout for development."""
    DIST.mkdir(exist_ok=True)
    supplied = os.environ.get('LITE3_SERVICE_ARCHIVE')
    path = Path(supplied).resolve() if supplied else DIST / f'lite3-service-{VERSION}.zip'
    identity = capture_build(ROOT, [])
    production = os.environ.get('LITE3_RELEASE') == '1'
    if production and (identity.source_dirty is not False or not identity.source_commit):
        raise RuntimeError('Release the clean merge commit from main.')
    if not supplied and (rebuild or not path.is_file() or (identity.source_dirty and not production)):
        build_payload(ROOT, path)
    info = inspect_payload(path)
    if (info.version, info.source_commit, info.source_dirty) != (VERSION, identity.source_commit, identity.source_dirty):
        if supplied or production:
            raise RuntimeError(f'The service archive is from a different revision: {path}')
        build_payload(ROOT, path)
    return path


def stage_sdk(package: Path, archive: Path) -> BuildInfo:
    """The wheel and worker expose the same source and service identity."""
    for relative, content in sdk_sources(ROOT):
        destination = package / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    shutil.copyfile(archive, package / 'lite3-service.zip')
    info = with_files(inspect_payload(archive), source_files(package))
    write_manifest(package / '_build.json', info)
    return info


def build_sdk() -> None:
    archive = service()
    with tempfile.TemporaryDirectory(prefix='lite3 sdk ') as directory:
        stage = Path(directory)
        package = stage / 'lite3'
        stage_sdk(package, archive)
        shutil.copy(ROOT / 'packages/sdk/pyproject.toml', stage)
        for name in ('VERSION', 'LICENSE'):
            shutil.copy(ROOT / name, stage)
        subprocess.run([sys.executable, '-m', 'build', '--no-isolation', '--outdir', str(DIST), str(stage)],
                       cwd=stage, check=True)
    wheel = DIST / f'lite3_sdk-{VERSION}-py3-none-any.whl'
    with ZipFile(wheel) as installed:
        if installed.read('lite3/lite3-service.zip') != archive.read_bytes():
            raise RuntimeError('The wheel did not preserve the selected robot service.')
        if any(path.startswith('lite3/server/') for path in installed.namelist()):
            raise RuntimeError('Service implementation leaked into the SDK package.')
    print(wheel)
