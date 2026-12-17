"""Public SSH maintenance API. A running HTTP service is optional."""
import asyncio
from collections.abc import Callable
from pathlib import Path
import tempfile

from lite3.connection import Profile
from lite3.provenance import BuildInfo
from .payload import build_payload
from .remote import BUNDLE_ROOT
from .service import Progress, Service, ServiceResult


class Maintenance:
    """Inspect, install and maintain the robot service without a control session."""

    def __init__(self, profile: Profile, *, password: str | None = None,
                 progress: Callable[[Progress], None] | None = None, interactive: bool = False,
                 backend: str = 'realsense', control_mode: str = 'hardware') -> None:
        self.profile = profile
        self._options = dict(password=password, progress=progress, interactive=interactive,
                             backend=backend, control_mode=control_mode)

    async def _run(self, method: str, *args: object) -> ServiceResult:
        # Route discovery, SSH prompts and transfers must stay off the event loop.
        def invoke() -> ServiceResult:
            client = Service(self.profile, **self._options)
            return getattr(client, method)(*args)

        return await asyncio.to_thread(invoke)

    async def payload(self) -> BuildInfo:
        with tempfile.TemporaryDirectory() as directory:
            return await asyncio.to_thread(build_payload, BUNDLE_ROOT, Path(directory) / 'service.zip')

    async def inspect(self) -> ServiceResult:
        return await self._run('inspect')

    async def install(self, payload: Path | None = None) -> ServiceResult:
        return await self._run('install', payload)

    async def upgrade(self, payload: Path | None = None) -> ServiceResult:
        return await self._run('upgrade', payload)

    async def doctor(self) -> ServiceResult:
        return await self._run('doctor')

    async def rollback(self) -> ServiceResult:
        return await self._run('rollback')

    async def logs(self, lines: int = 50) -> ServiceResult:
        return await self._run('logs', lines)

    async def status(self) -> ServiceResult:
        return await self._run('status')

    async def restart(self, expected_build: str | None = None) -> ServiceResult:
        return await self._run('restart', expected_build)
