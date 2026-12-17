"""Public SSH maintenance API. A running HTTP service is optional."""
import asyncio
from collections.abc import Callable
from pathlib import Path
import tempfile
from functools import partial

from lite3.connection import Profile
from lite3.provenance import BuildInfo
from .payload import build_payload
from .remote import BUNDLE_ROOT, doctor_script, remote_source
from .service import Progress, Service, ServiceResult


class Maintenance:
    """Inspect, install and maintain the robot service without a control session."""

    def __init__(self, profile: Profile, *, password: str | None = None,
                 progress: Callable[[Progress], None] | None = None, interactive: bool = False,
                 backend: str = 'realsense', control_mode: str = 'hardware') -> None:
        self.profile = profile
        self._client = partial(Service, profile, password=password, progress=progress,
                               interactive=interactive, backend=backend, control_mode=control_mode)

    async def _run(self, operation: Callable[[Service], ServiceResult]) -> ServiceResult:
        # Resolve the current route and perform the complete SSH operation off the event loop.
        return await asyncio.to_thread(lambda: operation(self._client()))

    async def payload(self) -> BuildInfo:
        """Check that diagnostics and bootstrap scripts are available before the first upload."""
        def prepare() -> BuildInfo:
            doctor_script(self.profile.port)
            for name in ('inspect_service.py', 'deploy_helper.py', 'install_service.py',
                         'install_service.sh', 'prepare_deploy.sh', 'manage_service.sh', 'manage_service.py'):
                remote_source(name)
            with tempfile.TemporaryDirectory() as directory:
                return build_payload(BUNDLE_ROOT, Path(directory) / 'service.zip')

        return await asyncio.to_thread(prepare)

    async def inspect(self) -> ServiceResult:
        return await self._run(Service.inspect)

    async def install(self, payload: Path | None = None) -> ServiceResult:
        return await self._run(lambda service: service.install(payload))

    async def upgrade(self, payload: Path | None = None) -> ServiceResult:
        return await self._run(lambda service: service.upgrade(payload))

    async def doctor(self) -> ServiceResult:
        return await self._run(Service.doctor)

    async def rollback(self) -> ServiceResult:
        return await self._run(Service.rollback)

    async def logs(self, lines: int = 50) -> ServiceResult:
        return await self._run(lambda service: service.logs(lines))

    async def status(self) -> ServiceResult:
        return await self._run(Service.status)

    async def restart(self, expected_build: str | None = None) -> ServiceResult:
        return await self._run(lambda service: service.restart(expected_build))
