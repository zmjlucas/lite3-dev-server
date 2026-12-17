"""Lite3 SDK, server, protocol, and deployment tools."""
from pathlib import Path as _Path
import sys as _sys
from pkgutil import extend_path as _extend_path

__path__ = _extend_path(__path__, __name__)


_DEPENDENCY_ARCHIVE = '_lite3_dependencies.zip'
_dependencies = _Path(__file__).resolve().parent.parent / _DEPENDENCY_ARCHIVE
if _dependencies.is_file():
    _sys.path.insert(0, str(_dependencies))
