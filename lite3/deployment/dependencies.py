"""Stage the pure Python dependencies required by the deployed package."""
from importlib import metadata
from pathlib import Path
from typing import Callable
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lite3 import _DEPENDENCY_ARCHIVE


MODULES = ('rich', 'markdown_it', 'mdurl', 'pygments', 'typing_extensions')
DISTRIBUTIONS = ('rich', 'markdown-it-py', 'mdurl', 'pygments', 'typing-extensions')
ARCHIVE_NAME = _DEPENDENCY_ARCHIVE


def write_dependency_archive(destination: Path, read_source: Callable[[Path], bytes]) -> None:
    """Copy recorded dependency files and licenses into an importable archive."""
    with ZipFile(str(destination), 'w', ZIP_DEFLATED) as archive:
        for module, name in zip(MODULES, DISTRIBUTIONS):
            distribution = metadata.distribution(name)
            if distribution.files is None:
                raise RuntimeError('Cannot list files for the {} dependency'.format(name))
            root = Path(distribution.locate_file('')).resolve()
            for entry in sorted(distribution.files, key=str):
                entry_name = str(entry)
                package_file = (entry.parts and entry.parts[0] == module) or entry_name == module + '.py'
                license_file = '.dist-info/' in entry_name and 'license' in entry_name.lower()
                if (not (package_file or license_file) or '..' in entry.parts or
                        '__pycache__' in entry.parts or entry.suffix == '.pyc'):
                    continue
                info = ZipInfo(entry_name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                archive.writestr(info, read_source(root / entry))
