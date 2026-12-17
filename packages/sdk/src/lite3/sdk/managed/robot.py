"""Public async robot connection and read-only device views."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from lite3._compatibility import Compatibility
from lite3.connection import Connection, Profile, load_profile
from .. import api
from .._conversion import _arm_reconnect_record, _await
from .._records import from_wire
from .._public_types import CameraClientError, CameraFrame, LeasePolicy
from ..angles import Angle, Deg
from ..devices import ArmReader, DogReader, Speaker
from ..devices.camera import Camera
from ..settings import ExecutionSettings, requirements
from ._async_utils import run_blocking
from ._managed import Engine
from ._public_observations import _Observations
from .session import Control, _Session

if TYPE_CHECKING:
    from lite3.recording import Recorder
    from lite3.sequence import Sequence

_Result = TypeVar('_Result')


@dataclass(frozen=True)
class Diagnostics:
    """A passive status snapshot and the available camera sources."""

    status: api.ControlStatus | None
    cameras: api.CameraSourceCatalog | None
    camera_error: str | None
    compatibility: Compatibility


class Robot(_Observations):
    """Open one connection on async context entry. Use control() to request a lease."""

    def __init__(self, url: str | Profile, *, owner: str = 'python-sdk',
                 request_timeout: float = .5, poll_interval: float | None = None,
                 heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30.,
                 read_retries: int = 1, password: str | None = None,
                 startup_hook: Callable[[Robot], Awaitable[object]] | None = None) -> None:
        self._profile = url if isinstance(url, Profile) else Profile(url=url)
        self._profile_name: str | None = None
        self._password = password
        self._startup_hook = startup_hook
        self._options: dict[str, Any] = dict(
            owner=owner, request_timeout=request_timeout, poll_interval=poll_interval,
            heartbeat_interval=heartbeat_interval, lease_policy=lease_policy,
            preparation_timeout=preparation_timeout, cleanup_timeout=cleanup_timeout, read_retries=read_retries)
        self._connection: Connection | None = None
        self._session: _Session | None = None
        self._recorder: Recorder | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runtime: Engine | None = None
        self.camera = Camera(self)
        self.dog = DogReader(self)
        self.arm = ArmReader(self)
        self.speaker: Speaker[Awaitable[api.SpeakerStatus], Awaitable[None]] = Speaker(self)

    @classmethod
    def from_profile(cls, name: str, **options: Any) -> Self:
        robot = cls(Profile(), **options)
        robot._profile_name = name
        return robot

    @classmethod
    def from_ssh(cls, *, host: str = '192.168.1.103', jump: str | None = None,
                 **options: Any) -> Self:
        return cls(Profile(host=host, jump=jump), **options)

    @classmethod
    def connect(cls, profile: Profile, **options: Any) -> Self:
        return cls(profile, **options)

    def _open(self) -> None:
        if self._profile_name is not None:
            self._profile = load_profile(self._profile_name)
        requirements(self._profile.constraints)
        self._connection = Connection.open(self._profile, password=self._password)
        self._runtime = Engine(self._connection.url, **self._options)
        self._runtime._check_compatibility()

    async def __aenter__(self) -> Self:
        if self._loop is not None:
            raise RuntimeError('Create a new Robot for each connection')
        self._loop = asyncio.get_running_loop()
        try:
            await run_blocking(self._open)
            if self._startup_hook is not None:
                await self._startup_hook(self)
        except BaseException as error:
            try:
                await self.aclose()
            except BaseException as cleanup:
                raise error from cleanup
            raise
        finally:
            self._password = None
        return self

    async def __aexit__(self, kind: Any, error: BaseException | None, trace: Any) -> None:
        try:
            await self.aclose()
        except BaseException as cleanup:
            if error is not None:
                raise error from cleanup
            raise

    async def aclose(self) -> None:
        """Stop active work and finish recordings before closing the owned SSH tunnel."""
        try:
            try:
                if self._session is not None:
                    await run_blocking(self._session.stop_and_release)
            finally:
                if self._recorder is not None:
                    await self._recorder.__aexit__(None, None, None)
        finally:
            try:
                runtime, self._runtime = self._runtime, None
                if runtime is not None:
                    await run_blocking(runtime.close)
            finally:
                connection, self._connection = self._connection, None
                if connection is not None:
                    await run_blocking(connection.close)

    @property
    def _engine(self) -> Engine:
        if self._runtime is None:
            raise RuntimeError('Open the robot with async with before use')
        return self._runtime

    @property
    def _observer(self) -> Engine:
        if asyncio.get_running_loop() is not self._loop:
            raise RuntimeError('Use the event loop that opened this robot')
        return self._engine

    @property
    def compatibility(self) -> Compatibility:
        support = self._engine._client.compatibility
        if support is None:
            raise RuntimeError('The service identity is unavailable')
        return support

    @property
    def constraints(self) -> dict[str, Any]:
        return requirements(self._profile.constraints)

    async def diagnose(self) -> Diagnostics:
        """Read cached feedback and the source catalog without requesting control."""
        support = self.compatibility
        status = await self.status() if support.control else None
        cameras, error = None, None
        if support.camera:
            try:
                cameras = await self.camera.sources()
            except CameraClientError as exc:
                error = str(exc)
        else:
            error = 'Camera protocol is incompatible'
        return Diagnostics(status, cameras, error, support)

    def control(self, *, strict: bool = True, tolerance: Angle = Deg(5),
                completion_frequency: float = 20.) -> Control:
        return Control(self, ExecutionSettings(strict, tolerance, completion_frequency, self.constraints))

    async def _observe(self, method: str, *args: Any) -> Any:
        client = self._observer._observer
        result = await _await(self._observer._observe(lambda: getattr(client, method)(*args)))
        if method == 'arm_reconnect':
            return _arm_reconnect_record(result)
        if method in ('estop', 'reset'):
            return from_wire(api.ControlStatus, result)
        if method == 'speaker_status':
            return from_wire(api.SpeakerStatus, result)
        return result

    async def emergency_stop(self) -> api.ControlStatus:
        return cast(api.ControlStatus, await self._observe('estop'))

    async def reset(self, revision: str) -> api.ControlStatus:
        return cast(api.ControlStatus, await self._observe('reset', revision))

    async def _get_camera_frame(self, kind: api.CameraKind | None = None, *, source_id: str | None = None,
                                timeout: float = 10.) -> CameraFrame:
        return await _await(run_blocking(self._observer.get_camera_frame, kind, source_id=source_id, timeout=timeout))

    async def _camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, await _await(run_blocking(self._observer.camera_sources)))

    def _record_call(self, steps: list[tuple[str, dict[str, Any]]], settings: ExecutionSettings,
                     send: Callable[[], _Result]) -> _Result:
        recorder = self._recorder
        if recorder is None:
            return send()
        return cast(_Result, recorder.capture(steps, settings, send))

    def record(self, name: str, mode: str = 'teaching', **options: Any) -> Recorder:
        from lite3.recording import Recorder
        return Recorder(self, name, mode, **options)

    def sequence(self, *, constraints: dict[str, Any] | None = None) -> Sequence:
        from lite3.sequence import Sequence
        return Sequence(constraints=requirements(self.constraints, constraints or {}))

    async def load_sequence(self, path: str | Path) -> Sequence:
        from lite3.sequence import Sequence
        return await Sequence.load(path)
