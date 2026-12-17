"""Identify and stage the complete Lite3 deployment bundle."""
import hashlib
from pathlib import Path
import stat
from typing import Iterable, List, Optional, Tuple

from . import _DEPENDENCY_ARCHIVE, provenance

def source_path(root: Path, name: str) -> Path:
    if not (root / 'packages/sdk/src').is_dir():
        return root / name
    if name == 'LICENSE':
        return root / name
    if name.startswith('lite3/server/'):
        return root / 'services/robot/src' / name
    if name.startswith('lite3/protocol/'):
        return root / 'packages/protocol/src' / name
    return root / 'packages/sdk/src' / name


BUNDLE_FILES = (
    'LICENSE',
    'lite3/__init__.py',
    'lite3/_logging.py',
    'lite3/bundle.py',
    'lite3/protocol/__init__.py',
    'lite3/protocol/_fields.py',
    'lite3/protocol/arm.py',
    'lite3/protocol/arm_validation.py',
    'lite3/protocol/camera.py',
    'lite3/protocol/camera_validation.py',
    'lite3/protocol/common.py',
    'lite3/protocol/control.py',
    'lite3/protocol/control_validation.py',
    'lite3/protocol/dog.py',
    'lite3/protocol/dog_validation.py',
    'lite3/protocol/requests.py',
    'lite3/protocol/speaker.py',
    'lite3/protocol/verification.py',
    'lite3/protocol/wire.py',
    'lite3/provenance.py',
    'lite3/server/__init__.py',
    'lite3/server/_logging.py',
    'lite3/server/arm/__init__.py',
    'lite3/server/arm/gateway.py',
    'lite3/server/arm/motion.py',
    'lite3/server/arm/operations.py',
    'lite3/server/arm/trajectory.py',
    'lite3/server/arm/worker.py',
    'lite3/server/camera/__init__.py',
    'lite3/server/camera/capture.py',
    'lite3/server/camera/controller.py',
    'lite3/server/camera/sessions.py',
    'lite3/server/camera/sources.py',
    'lite3/server/camera/wide_angle.py',
    'lite3/server/control/__init__.py',
    'lite3/server/control/application.py',
    'lite3/server/control/ownership.py',
    'lite3/server/control/service.py',
    'lite3/server/dog/__init__.py',
    'lite3/server/dog/actions.py',
    'lite3/server/dog/crawl.py',
    'lite3/server/dog/drive.py',
    'lite3/server/dog/posture.py',
    'lite3/server/dog/speaker.py',
    'lite3/server/dog/state.py',
    'lite3/server/dog/state_capture.py',
    'lite3/server/dog/transitions.py',
    'lite3/server/http/__init__.py',
    'lite3/server/http/server.py',
    'lite3/server/main.py',
    'lite3/server/runtime_info.py',
    'lite3/server/__main__.py',
)


def build_id(contents: Iterable[Tuple[str, bytes]]) -> str:
    """Hash captured (relative POSIX path, bytes) pairs independent of location."""
    digest = hashlib.sha256()
    for name, content in sorted(contents):
        digest.update(name.encode('utf-8') + b'\0')
        digest.update(str(len(content)).encode('ascii') + b'\0')
        digest.update(content)
    return 'sha256:' + digest.hexdigest()


def read_bundle(directory: Path) -> Tuple[List[Tuple[str, bytes]], List[str]]:
    """Read the package files from their common parent directory."""
    files = []
    unavailable = []
    for name in BUNDLE_FILES:
        try:
            path = source_path(directory, name)
            if stat.S_ISREG(path.lstat().st_mode):
                files.append((name, path.read_bytes()))
                continue
        except OSError:
            pass
        unavailable.append(name)
    dependencies = Path(directory) / _DEPENDENCY_ARCHIVE
    try:
        if dependencies.is_file():
            files.append((_DEPENDENCY_ARCHIVE, dependencies.read_bytes()))
    except OSError:
        unavailable.append(_DEPENDENCY_ARCHIVE)
    return files, unavailable


def _recorded_build(directory: Path, files: List[Tuple[str, bytes]]) -> Optional[provenance.BuildInfo]:
    directory = Path(directory)
    manifest = provenance.read_manifest(directory / '_build.json', files)
    if manifest is None:
        # The installed SDK manifest covers the full wheel, including client tools.
        manifest = provenance.read_manifest(directory / 'lite3' / '_build.json')
        if manifest is not None:
            manifest = provenance.with_files(manifest, files)
    if (directory / 'VERSION').is_file():
        return provenance.source_build_info(directory, files, manifest)
    return manifest


def server_build_info(directory: Path) -> provenance.BuildInfo:
    """Resolve a complete deployment or installed package's build identity."""
    files, unavailable = read_bundle(directory)
    build = None if unavailable else _recorded_build(directory, files)
    return build if build is not None else provenance.UNKNOWN_BUILD


def write_deployment_manifest(directory: Path, path: Path, files: List[Tuple[str, bytes]]) -> provenance.BuildInfo:
    """Identify the exact captured upload and preserve its source revision."""
    directory = Path(directory)
    build = _recorded_build(directory, files)
    if build is None:
        build = provenance.capture_build(directory, files)
    else:
        build = provenance.with_files(build, files)
    from lite3.protocol.common import CAMERA_PROTOCOL_VERSION, PROTOCOL_VERSION
    import json
    provenance.write_manifest(path, build, files)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest.update(control_protocol=PROTOCOL_VERSION, camera_protocol=CAMERA_PROTOCOL_VERSION)
    path.write_text(json.dumps(manifest, sort_keys=True) + '\n', encoding='utf-8')
    return build
