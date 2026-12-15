"""Synchronous managed SDK client."""
from inspect import isawaitable, iscoroutine
from types import TracebackType
from typing import Any, Callable, Optional, Sequence, Type, cast

from ..devices import Dog, Arm, Speaker, action, Params
from ..devices.camera import Camera
from ..angles import Angle, Deg
from ..settings import ExecutionSettings
from .session import Control
from .robot import Robot

from .. import api
from . import _managed
from .._conversion import _call
from ._sync_public_observations import _SyncObservations
from ._startup import _print_default_notice, default_sync_startup_hook
from .._public_types import (ActionResult, CameraFrame, LeasePolicy, ManagedAction, SequenceAction,
                             SequenceResult, _wire_action)
from .._records import from_wire


class ManagedClient(Robot, _SyncObservations):
    """Synchronous actions, scoped lease cleanup, and configurable control-read retries."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: Optional[float] = None, heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail',
                 preparation_timeout: float = 30., cleanup_timeout: float = 30.,
                 read_retries: int = 1,
                 startup_hook: Optional[Callable[['ManagedClient'], object]] = default_sync_startup_hook) -> None:
        self._managed = _managed.ManagedClient(url, owner=owner, request_timeout=request_timeout,
                                               poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                               lease_policy=lease_policy, preparation_timeout=preparation_timeout,
                                               cleanup_timeout=cleanup_timeout, read_retries=read_retries)
        self._observer = self._managed
        self._startup_hook = startup_hook
        self._engine = self._managed
        self.camera = Camera(self)
        self.dog: Dog[ActionResult, api.DogStatus, api.DogActionStatus, api.ControlStatus] = Dog(self)
        self.arm: Arm[ActionResult, api.ArmStatus, api.ArmOperation, api.ArmState, api.ArmReconnectResponse] = Arm(self)
        self.speaker: Speaker[api.SpeakerStatus, None] = Speaker(self)

    def control(self, *, strict: bool = True, tolerance: Angle = Deg(5),
                completion_frequency: float = 20.) -> Control:
        return Control(self, ExecutionSettings(strict, tolerance, completion_frequency, self.constraints))

    def _observe(self, method: str, *args: Any) -> Any:
        return self._managed._observe_sync(lambda: self._read(method, *args))

    def emergency_stop(self) -> api.ControlStatus:
        return cast(api.ControlStatus, self._observe('estop'))

    def reset(self, revision: str) -> api.ControlStatus:
        return cast(api.ControlStatus, self._observe('reset', revision))

    def _submit(self, name: str, args: Params) -> ActionResult:
        self._independent()
        settings = ExecutionSettings(constraints=self.constraints)
        if self._recorder is not None or settings.constraints:
            with self.control() as control:
                return control._submit(name, args)
        return self._run(action(name, args))

    def _run(self, action: ManagedAction) -> ActionResult:
        """Run one action with the current strict setting and retain its evidence."""
        return _call(lambda: self._managed.run(_wire_action(action)))

    def _run_sequence(self, actions: Sequence[SequenceAction]) -> SequenceResult:
        """Capture the strict setting once. Inspect trace for the outcome of each step.

        A finished sequence can contain failed checks in relaxed mode.
        An empty trace slot indicates that the step has no result.
        """
        steps = tuple(_wire_action(action) for action in actions)
        return _call(lambda: self._managed.run_sequence(steps))

    def _get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                         timeout: float = 10.0) -> CameraFrame:
        return _call(lambda: self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    def _camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(self._managed.camera_sources))

    def close(self) -> None:
        try:
            if self._session is not None:
                self._session.stop_and_release()
        finally:
            try:
                self._managed.close()
            finally:
                if self._connection is not None:
                    self._connection.close()

    def __enter__(self) -> 'ManagedClient':
        try:
            self._managed.__enter__()
            if self._startup_hook is not None:
                result = self._startup_hook(self)
                if isawaitable(result):
                    if iscoroutine(result):
                        result.close()
                    raise TypeError('ManagedClient startup_hook must be synchronous')
            if self._startup_hook is default_sync_startup_hook:
                _print_default_notice(type(self).__name__)
        except BaseException as startup_error:
            try:
                self.close()
            except BaseException as close_error:
                raise startup_error from close_error
            raise
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        self.close()
