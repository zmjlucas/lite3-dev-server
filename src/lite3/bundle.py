"""Identify and stage the complete Lite3 deployment bundle."""
import hashlib
from pathlib import Path
import stat
from typing import Iterable, List, Optional, Tuple

from . import _DEPENDENCY_ARCHIVE, provenance

BUNDLE_FILES = (
    'lite3/__init__.py',
    'lite3/_compatibility.py',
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
    'lite3/py.typed',
    'lite3/sdk/__init__.py',
    'lite3/sdk/__main__.py',
    'lite3/sdk/_camera.py',
    'lite3/sdk/_client.py',
    'lite3/sdk/_cli_execution.py',
    'lite3/sdk/_completion_poll.py',
    'lite3/sdk/_conversion.py',
    'lite3/sdk/_defaults.py',
    'lite3/sdk/_diagnostics.py',
    'lite3/sdk/_logging.py',
    'lite3/sdk/_posture.py',
    'lite3/sdk/_preflight.py',
    'lite3/sdk/_public_types.py',
    'lite3/sdk/_records.py',
    'lite3/sdk/_transport.py',
    'lite3/sdk/_validation.py',
    'lite3/sdk/angles.py',
    'lite3/sdk/api.py',
    'lite3/sdk/camera.py',
    'lite3/sdk/cli.py',
    'lite3/sdk/client.py',
    'lite3/sdk/limits.py',
    'lite3/sdk/managed/__init__.py',
    'lite3/sdk/managed/_async_managed.py',
    'lite3/sdk/managed/_async_utils.py',
    'lite3/sdk/managed/_managed.py',
    'lite3/sdk/managed/_managed_camera.py',
    'lite3/sdk/managed/_managed_execution.py',
    'lite3/sdk/managed/_managed_holding.py',
    'lite3/sdk/managed/_managed_lease.py',
    'lite3/sdk/managed/_managed_recovery.py',
    'lite3/sdk/managed/_managed_sequence.py',
    'lite3/sdk/managed/_managed_step.py',
    'lite3/sdk/managed/_managed_types.py',
    'lite3/sdk/managed/_observations.py',
    'lite3/sdk/managed/_policy.py',
    'lite3/sdk/managed/_startup.py',
    'lite3/sdk/managed/_step_evidence.py',
    'lite3/sdk/managed/_sync_public_observations.py',
    'lite3/sdk/managed/_public_observations.py',
    'lite3/sdk/managed/async_client.py',
    'lite3/sdk/managed/client.py',
    'lite3/sdk/mypy_plugin.py',
    'lite3/sdk/preflight.py',
    'lite3/sdk/py.typed',
    'lite3/sdk/records/__init__.py',
    'lite3/sdk/records/arm.py',
    'lite3/sdk/records/camera.py',
    'lite3/sdk/records/control.py',
    'lite3/sdk/records/dog.py',
    'lite3/sdk/validation.py',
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
    'lite3/server/control/service.py',
    'lite3/server/dog/__init__.py',
    'lite3/server/dog/actions.py',
    'lite3/server/dog/crawl.py',
    'lite3/server/dog/posture.py',
    'lite3/server/dog/speaker.py',
    'lite3/server/dog/state.py',
    'lite3/server/dog/state_capture.py',
    'lite3/server/dog/transitions.py',
    'lite3/server/http/__init__.py',
    'lite3/server/http/server.py',
    'lite3/server/http/web/console.html',
    'lite3/server/http/web/console.js',
    'lite3/server/http/web/dev_client.js',
    'lite3/server/main.py',
    'lite3/server/runtime_info.py',
    'lite3/tools/__init__.py',
    'lite3/tools/_dependencies.py',
    'lite3/tools/_deploy_output.py',
    'lite3/tools/deploy.py',
    'lite3/tools/launcher.py',
    'lite3/tools/remote/__init__.py',
    'lite3/tools/remote/camera_doctor.py',
    'lite3/tools/remote/check_camera_port.py',
    'lite3/tools/remote/deploy_helper.py',
    'lite3/tools/remote/diagnose_ros.sh',
    'lite3/tools/remote/ensure_camera.py',
    'lite3/tools/remote/install_service.py',
    'lite3/tools/remote/install_service.sh',
    'lite3/tools/remote/manage_service.py',
    'lite3/tools/remote/manage_service.sh',
    'lite3/tools/remote/prepare_deploy.sh',
    'lite3/tools/remote/probe_python_module.py',
    'lite3/tools/remote/run_doctor.sh',
    'lite3/tools/remote/view_camera.sh',
    'lite3/tools/remote/view_ros.sh',
    'lite3/server/__main__.py',
)


def bundle_path(directory: Path, name: str) -> Path:
    return Path(directory) / name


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
            path = bundle_path(directory, name)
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
        package_files = [(name[len('lite3/'):], data) for name, data in files if name.startswith('lite3/')]
        manifest = provenance.read_manifest(directory / 'lite3' / '_build.json', package_files)
        if manifest is not None:
            manifest = provenance.with_files(manifest, files)
    if directory.name == 'src' and (directory.parent / 'VERSION').is_file():
        return provenance.source_build_info(directory.parent, files, manifest)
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
        build = provenance.capture_build(directory.parent, files)
    else:
        build = provenance.with_files(build, files)
    provenance.write_manifest(path, build, files)
    return build
