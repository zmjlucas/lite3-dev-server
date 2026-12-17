"""Stage pinned, pure-Python service dependencies independently of the SDK."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile
from typing import Callable
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lite3 import _DEPENDENCY_ARCHIVE


ARCHIVE_NAME = _DEPENDENCY_ARCHIVE


def write_dependency_archive(root: Path, destination: Path, read_source: Callable[[Path], bytes]) -> None:
    """Only source builds need uv. Installed clients use the embedded archive."""
    pins = root / 'services/robot/requirements.txt'
    digest = sha256(pins.read_bytes()).hexdigest()
    cache = root / '.cache' / 'service' / digest
    archive = cache / ARCHIVE_NAME
    if not archive.is_file():
        cache.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=cache) as temporary:
            stage = Path(temporary).resolve()
            packages = stage / 'python'
            subprocess.run(['uv', 'pip', 'install', '--quiet', '--target', str(packages),
                            '--only-binary', ':all:', '--python-version', '3.8', '--no-deps',
                            '--requirement', str(pins)], check=True)
            with ZipFile(stage / ARCHIVE_NAME, 'w') as output:
                for path in sorted(packages.rglob('*')):
                    relative = path.relative_to(packages)
                    if not path.is_file() or relative.parts[0] in ('bin', 'Scripts', '__pycache__'):
                        continue
                    if relative.parts[0].endswith('.dist-info'):
                        if not path.name.lower().startswith(('license', 'notice', 'copying')):
                            continue
                    elif path.suffix != '.py':
                        continue
                    info = ZipInfo(relative.as_posix())
                    info.compress_type = ZIP_DEFLATED
                    output.writestr(info, read_source(path))
            (stage / ARCHIVE_NAME).replace(archive)
    destination.write_bytes(archive.read_bytes())
