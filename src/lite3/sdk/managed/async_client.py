"""Asynchronous managed SDK client."""
from types import TracebackType
from typing import Optional, Sequence, Type

from .. import api
from . import _async_managed as _async
from .._conversion import _action_result, _await, _sequence_result
from ._public_observations import _Observations
from .._public_types import (ActionResult, CameraFrame, DogPosture, LeasePolicy, ManagedAction,
                             SequencePolicy, SequenceResult, _wire_action)
from .._records import from_wire


class AsyncManagedClient(_Observations):
    """Awaitable managed actions with cancellation and scoped lease cleanup."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: float = .05, heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail') -> None:
        self._managed = _async.AsyncManagedClient(url, owner=owner, request_timeout=request_timeout,
                                                  poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                                  lease_policy=lease_policy)
        self._observer = self._managed

    async def run(self, action: ManagedAction, *, timeout: float = 30.0) -> ActionResult:
        return _action_result(await _await(self._managed.run(_wire_action(action), timeout=timeout)))

    async def set_holding(self, flag: bool) -> ActionResult:
        """Keep the dog standing between actions while the client is open."""
        return _action_result(await _await(self._managed.set_holding(flag)))

    async def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy,
                           timeout: float = 60.0) -> SequenceResult:
        steps = tuple(_wire_action(action) for action in actions)
        return _sequence_result(await _await(self._managed.run_sequence(steps, policy=policy, timeout=timeout)))

    async def get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                               timeout: float = 10.0) -> CameraFrame:
        return await _await(self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    async def camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, await _await(self._managed.camera_sources()))

    async def set_autonomous(self, enabled: bool, *, timeout: float = 30.0) -> ActionResult:
        """Request a mode switch and retain its typed dispatch evidence."""
        return _action_result(await _await(self._managed.set_autonomous(enabled, timeout=timeout)))

    async def toggle_crawl(self, *, timeout: float = 30.0) -> ActionResult:
        """Send one crawl/normal toggle and report unverified dispatch."""
        return _action_result(await _await(self._managed.toggle_crawl(timeout=timeout)))

    async def toggle_adaptive_elasticity(self, enabled: bool, *, timeout: float = 30.0) -> ActionResult:
        """Request the R5 elasticity mode and return its unverified outcome."""
        return _action_result(await _await(self._managed.toggle_adaptive_elasticity(enabled, timeout=timeout)))

    async def stand_up(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('standUp'), timeout=timeout)

    async def stand_up_if_not(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('standUpIfNot'), timeout=timeout)

    async def lie_down(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('lieDown'), timeout=timeout)

    async def lie_down_if_not(self, *, timeout: float = 30.0) -> ActionResult:
        return await self.run(DogPosture('lieDownIfNot'), timeout=timeout)

    def cancel(self) -> None:
        self._managed.cancel()

    async def aclose(self) -> None:
        await _await(self._managed.aclose())

    async def __aenter__(self) -> 'AsyncManagedClient':
        await self._managed.__aenter__()
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                        traceback: Optional[TracebackType]) -> None:
        await _await(self._managed.__aexit__(exception_type, exception, traceback))
