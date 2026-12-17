"""Public service maintenance operations, independent of any control session."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import tempfile
from typing import Any, Callable, Dict, Optional

from lite3.connection import Profile
from lite3.protocol.common import PROTOCOL_VERSION
from lite3.provenance import BuildInfo
from .payload import build_payload, inspect_payload
from .remote import BUNDLE_ROOT, Remote, doctor_script, quoted_command, remote_shell, remote_source


@dataclass(frozen=True)
class Progress:
    stage: str
    message: str


@dataclass(frozen=True)
class ServiceResult:
    action: str
    target: str
    output: str
    build_id: Optional[str] = None
    backup: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)


class Service:
    """Use one SSH target. Activation always checks the active process and control state."""

    def __init__(self, profile: Profile, *, password: Optional[str] = None,
                 progress: Optional[Callable[[Progress], None]] = None,
                 interactive: bool = True, backend: str = 'realsense', control_mode: str = 'hardware') -> None:
        if backend not in ('realsense', 'none') or control_mode not in ('disabled', 'readonly', 'hardware'):
            raise ValueError('Check the camera backend and control mode.')
        self.remote = Remote(profile, password, interactive=interactive)
        self.profile = profile
        self.progress = progress
        self.backend = backend
        self.control_mode = control_mode

    def _emit(self, stage: str, message: str) -> None:
        if self.progress:
            self.progress(Progress(stage, message))

    def _manager(self, action: str, *options: str) -> str:
        self._emit(action, 'Service {} on {}.'.format(action, self.remote.target))
        command = remote_shell('manage_service.sh', remote_source('manage_service.py'),
                               action, '--port', self.profile.port, '--client-protocol', PROTOCOL_VERSION, *options)
        return self.remote.ssh(command, privileged=action != 'idle')

    def inspect(self) -> ServiceResult:
        """Read the service selection and runtime headers without changing the host."""
        self._emit('inspect', 'Read the current service and system requirements.')
        command = quoted_command(['python3', '-B', '-c', remote_source('inspect_service.py'),
                                  self.profile.port, self.backend, self.control_mode])
        data = json.loads(self.remote.ssh(command))
        if not isinstance(data, dict) or 'installed' not in data:
            raise RuntimeError('The host did not return its service inventory.')
        return ServiceResult('inspect', self.remote.target, json.dumps(data, indent=2),
                             data.get('build_id'), data=data)

    def install(self, payload: Optional[Path] = None) -> ServiceResult:
        return self._activate('install', payload)

    def upgrade(self, payload: Optional[Path] = None) -> ServiceResult:
        return self._activate('upgrade', payload)

    def _activate(self, action: str, payload: Optional[Path]) -> ServiceResult:
        with tempfile.TemporaryDirectory(prefix='lite3-deploy-') as directory:
            upload = Path(directory) / (secrets.token_hex(16) + '.zip')
            build: BuildInfo
            if payload is None:
                build = build_payload(BUNDLE_ROOT, upload)
            else:
                shutil.copyfile(payload, upload)
                build = inspect_payload(upload)
            digest = hashlib.sha256(upload.read_bytes()).hexdigest()
            current = self.inspect().data
            if current.get('missing'):
                raise RuntimeError('Missing host requirements: ' + ', '.join(current['missing']))
            if action == 'install' and current['installed']:
                raise RuntimeError('A service is already installed. Select upgrade.')
            if action == 'upgrade' and not current['installed']:
                raise RuntimeError('No installed service. Select install.')
            self._manager('idle')
            self._emit('backup', 'Save the previous service and unit for rollback.')
            saved = json.loads(self.remote.ssh(quoted_command(
                ['python3', '-B', '-c', remote_source('deploy_helper.py'), 'backup'])))
            backup = saved['path'] if saved else None
            if backup:
                self._emit('backup', 'Previous installation saved to ' + backup)
            self._emit('upload', 'Upload and verify ' + build.build_id)
            self.remote.upload(upload)
            options = ['--source', self.backend, '--port', str(self.profile.port), '--env', 'dist',
                       '--control-mode', self.control_mode, '--dog-host', '192.168.1.120',
                       '--dog-state-port', '43897', '--dog-state-interface', 'eth0']
            if self.backend != 'none':
                options.extend(['--wide-angle-host', '192.168.1.120'])
            self._emit(action, 'Install the selected server files and boot service.')
            self.remote.ssh(remote_shell('install_service.sh', remote_source('install_service.py'),
                                        upload.name, digest, build.build_id, *options), privileged=True)
            activation = self.restart(build.build_id)
            return ServiceResult(action, self.remote.target, activation.output, build.build_id, backup,
                                 {'version': build.version, 'source_commit': build.source_commit,
                                  'upload_sha256': digest})

    def rollback(self) -> ServiceResult:
        previous = self.inspect().data.get('previous_build')
        if not previous:
            raise RuntimeError('There is no previous release to restore.')
        self._manager('idle')
        self._emit('rollback', 'Restore the previous release and its boot options.')
        self.remote.ssh(remote_shell('install_service.sh', remote_source('install_service.py'),
                                    'rollback', previous), privileged=True)
        activation = self.restart(previous)
        return ServiceResult('rollback', self.remote.target, activation.output, previous)

    def restart(self, expected_build: Optional[str] = None) -> ServiceResult:
        options = ['--expect-build', expected_build] if expected_build else []
        output = self._manager('restart', *options)
        self._emit('ready', 'Verified the service process, build and protocols.')
        return ServiceResult('restart', self.remote.target, output, expected_build)

    def status(self) -> ServiceResult:
        return ServiceResult('status', self.remote.target, self._manager('status'))

    def logs(self, lines: int = 50) -> ServiceResult:
        return ServiceResult('logs', self.remote.target, self._manager('logs', '--lines', str(lines)))

    def doctor(self) -> ServiceResult:
        self._emit('doctor', 'Inspect the service, devices and host dependencies.')
        output = self.remote.ssh(doctor_script(self.profile.port))
        return ServiceResult('doctor', self.remote.target, output)
