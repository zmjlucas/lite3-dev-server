"""Dataclass-based SDK facade over the validated protocol implementation."""
from dataclasses import dataclass
import sys
from types import TracebackType
from typing import Any, Awaitable, Callable, Optional, Sequence, Tuple, Type, TypeVar, Union, cast

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from . import api, _camera, _client, _managed, _async_managed as _async
from . import _preflight, _validation
from ._records import DEFAULT_JOG_SPEED, dog_action_parameters, from_wire, joint_to_wire, targets_to_wire, to_wire
from .angles import Angle, Deg
from .limits import ValueRange as _Ranged

DogAction = _managed.DogAction
DogPosture = _managed.DogPosture
SetSpeed = _managed.SetSpeed
LeasePolicy = _managed.LeasePolicy
SequencePolicy = _managed.SequencePolicy
ManagedPhase = _managed.ManagedPhase
DevClientError = _client.DevClientError
CameraClientError = _camera.CameraClientError
CameraFrame = _camera.CameraFrame
DepthFrame = _camera.DepthFrame
CameraStream = _camera.CameraStream


class PreflightError(DevClientError):
    """Local preflight rejection with a typed decision record."""

    def __init__(self, result: api.PreflightResult) -> None:
        super().__init__('Preflight blocked: ' + '; '.join(reason.message for reason in result.reasons))
        self.result = result


class DevClientTimeout(DevClientError, TimeoutError):
    """An arm wait timed out; operation contains the latest known snapshot."""

    def __init__(self, operation_id: str, operation: Optional[api.ArmOperation]) -> None:
        super().__init__('Timed out waiting for arm operation ' + operation_id)
        self.operation_id = operation_id
        self.operation = operation


class CameraFrameUnavailable(CameraClientError):
    """A frame is unavailable; health describes the source's current state."""

    def __init__(self, health: api.CameraHealth) -> None:
        super().__init__(health.error or 'Camera frame unavailable: ' + health.status, 503)
        self.health = health


@dataclass(frozen=True)
class ArmJog:
    """Relative motion for a fully named joint with explicit angular units.

    Args:
        speed: 0 to 360 degrees per second, inclusive. Use ``Deg`` or ``Rad``.
    """

    joint: api.ArmJoint
    delta: Angle
    speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0)]] = None
    acceleration: Optional[Angle] = None
    tolerance: Angle = Deg(1)

    def __post_init__(self) -> None:
        _wire_action(self)


@dataclass(frozen=True)
class ArmAction:
    """Absolute joint targets; omitted targets retain their last commanded value.

    Args:
        speed: 0 to 360 degrees per second, inclusive. Use ``Deg`` or ``Rad``.
    """

    targets: api.ArmTargets
    duration: float
    speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0)]] = None
    acceleration: Optional[Angle] = None
    tolerance: Angle = Deg(1)

    def __post_init__(self) -> None:
        _wire_action(self)


ManagedAction = Union[DogAction, DogPosture, SetSpeed, ArmJog, ArmAction]
MotionParameters = Union[DogAction, SetSpeed, ArmJog, ArmAction, api.VelocityParameters]


@dataclass(frozen=True)
class ActionResult:
    """One managed outcome and the available status and operation evidence."""

    phase: ManagedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[api.ControlStatus] = None
    operation: Optional[api.ArmOperation] = None
    cleanup_error: Optional[str] = None


@dataclass(frozen=True)
class SequenceResult:
    """Sequence outcome and cleanup error, with attempted step evidence in order."""

    phase: ManagedPhase
    results: Tuple[ActionResult, ...] = ()
    reason: Optional[str] = None
    cleanup_error: Optional[str] = None


def _wire_action(action: ManagedAction) -> _managed.ManagedAction:
    if isinstance(action, ArmJog):
        return _managed.ArmJog(joint_to_wire(action.joint), action.delta, action.speed, action.acceleration, action.tolerance)
    if isinstance(action, ArmAction):
        return _managed.ArmAction(targets_to_wire(action.targets), action.duration, action.speed, action.acceleration, action.tolerance)
    if isinstance(action, (DogAction, DogPosture, SetSpeed)):
        return action
    raise ValueError('Expected a managed action dataclass')


def _parameters(value: Optional[MotionParameters]) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, (ArmAction, ArmJog)):
        return _managed._arm_parameters(cast(Any, _wire_action(value)))
    if isinstance(value, DogAction):
        return dog_action_parameters(value.name, value.speed, value.duration)
    if isinstance(value, (SetSpeed, api.VelocityParameters)):
        return to_wire(value)
    raise TypeError('parameters must be a motion parameter dataclass')



def _arm_operation_record(value: Any) -> api.ArmOperation:
    return cast(api.ArmOperation, from_wire(cast(Type[Any], api.ArmOperation), value))


def _arm_state_record(value: Any) -> api.ArmState:
    return cast(api.ArmState, from_wire(cast(Type[Any], api.ArmState), value))


def _arm_reconnect_record(value: Any) -> api.ArmReconnectResponse:
    return cast(api.ArmReconnectResponse, from_wire(cast(Type[Any], api.ArmReconnectResponse), value))


def _action_result(value: _managed.ActionResult) -> ActionResult:
    return ActionResult(value.phase, value.action_id, value.reason,
                        from_wire(api.ControlStatus, value.status) if value.status is not None else None,
                        _arm_operation_record(value.operation) if value.operation is not None else None,
                        value.cleanup_error)


def _sequence_result(value: _managed.SequenceResult) -> SequenceResult:
    return SequenceResult(value.phase, tuple(_action_result(item) for item in value.results),
                          value.reason, value.cleanup_error)


def _convert_error(error: Exception) -> Exception:
    if isinstance(error, _client.PreflightError):
        return PreflightError(from_wire(api.PreflightResult, error.result))
    if isinstance(error, _client.DevClientTimeout):
        return DevClientTimeout(error.operation_id,
                                _arm_operation_record(error.operation) if error.operation is not None else None)
    if isinstance(error, _camera.CameraFrameUnavailable):
        return CameraFrameUnavailable(from_wire(api.CameraHealth, error.health))
    return error


_T = TypeVar('_T')


def _call(operation: Callable[[], _T]) -> _T:
    try:
        return operation()
    except (DevClientError, CameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise


async def _await(operation: Awaitable[_T]) -> _T:
    try:
        return await operation
    except (DevClientError, CameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise


class DevClient:
    """Explicit synchronous control client with dataclass inputs and results."""
    MAX_RESPONSE = _client.DevClient.MAX_RESPONSE

    def __init__(self, url: str, timeout: float = 2.0, *, target: Optional[api.TargetTransport] = None) -> None:
        self._client = _client.DevClient(url, timeout, target=target)

    @property
    def url(self) -> str:
        return self._client.url

    @url.setter
    def url(self, value: str) -> None:
        self._client.url = value

    @property
    def timeout(self) -> float:
        return self._client.timeout

    @timeout.setter
    def timeout(self, value: float) -> None:
        self._client.timeout = value

    @property
    def target(self) -> Optional[api.TargetTransport]:
        return self._client.target

    @property
    def lease(self) -> Optional[str]:
        return self._client.lease

    def status(self) -> api.ControlStatus:
        """Read the service status and its typed dog and arm snapshots."""
        return from_wire(api.ControlStatus, _call(self._client.status))

    def preflight(self, operation: api.MotionOperation, *, status: Optional[api.ControlStatus] = None,
                  parameters: Optional[MotionParameters] = None) -> api.PreflightResult:
        """Evaluate readiness for the selected target using typed parameters."""
        if status is not None and not isinstance(status, api.ControlStatus):
            raise TypeError('status must be a ControlStatus dataclass')
        return from_wire(api.PreflightResult, _call(lambda: self._client.preflight(
            operation, status=to_wire(status), parameters=_parameters(parameters))))

    def acquire(self, owner: str = 'python-sdk') -> api.AcquireResponse:
        """Acquire the shared control lease after protocol and target checks."""
        return from_wire(api.AcquireResponse, _call(lambda: self._client.acquire(owner)))

    def heartbeat(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.heartbeat))

    def stand(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stand))

    def stand_up(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stand_up))

    def stand_up_if_not(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stand_up_if_not))

    def lie_down(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.lie_down))

    def lie_down_if_not(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.lie_down_if_not))

    def velocity(self, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0, ttl: float = .3) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.velocity(vx, vy, yaw, ttl)))

    def set_speed(self, level: api.SpeedLevel = 'low') -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.set_speed(level)))

    def dog_action(self, name: api.DogActionName, speed: Optional[float] = None, duration: float = 1.0) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.dog_action(name, speed, duration)))

    def dog_action_status(self, action_id: str) -> api.DogActionStatus:
        return from_wire(api.DogActionStatus, _call(lambda: self._client.dog_action_status(action_id)))

    def forward(self, duration: float = 1.0) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.forward(duration)))

    def backward(self, duration: float = 1.0) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.backward(duration)))

    def turn_left(self, speed: float = .2, duration: float = 1.0) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.turn_left(speed, duration)))

    def turn_right(self, speed: float = .2, duration: float = 1.0) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.turn_right(speed, duration)))

    def stop(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stop))

    def release(self) -> Optional[api.ControlStatus]:
        status = _call(self._client.release)
        return from_wire(api.ControlStatus, status) if status is not None else None

    def estop(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.estop))

    def reset(self, revision: str) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(lambda: self._client.reset(revision)))

    def arm_jog(self, joint: api.ArmJoint, delta: Angle,
                speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0)]] = None, *,
                acceleration: Optional[Angle] = None, tolerance: Angle = Deg(1)) -> api.ControlStatus:
        """Submit a relative joint motion with explicit angular units.

        Args:
            speed: 0 to 360 degrees per second, inclusive. Use ``Deg`` or ``Rad``.
        """
        wire_joint = joint_to_wire(joint)
        return from_wire(api.ControlStatus, _call(lambda: self._client.arm_jog(
            wire_joint, delta, speed, acceleration=acceleration, tolerance=tolerance)))

    def arm_action(self, targets: api.ArmTargets, duration: float, *,
                   speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0)]] = None,
                   acceleration: Optional[Angle] = None, tolerance: Angle = Deg(1)) -> api.ControlStatus:
        """Submit absolute targets. The first hardware action requires all five joints.

        Omitted joints retain their last submitted targets. Hardware completion
        uses controller feedback and the chosen tolerance.

        Args:
            speed: 0 to 360 degrees per second, inclusive. Use ``Deg`` or ``Rad``.
        """
        values = targets_to_wire(targets)
        return from_wire(api.ControlStatus, _call(lambda: self._client.arm_action(
            values, duration, speed=speed, acceleration=acceleration, tolerance=tolerance)))

    def arm_operation(self, operation_id: str) -> api.ArmOperation:
        return _arm_operation_record(_call(lambda: self._client.arm_operation(operation_id)))

    def wait_arm_operation(self, operation_id: str, timeout: float = 30.0, poll_interval: float = .1,
                           renew_lease: bool = True, heartbeat_interval: float = .5) -> api.ArmOperation:
        """Poll one operation and optionally renew the lease until it terminates.

        A timeout raises DevClientTimeout with the latest available snapshot.
        """
        return _arm_operation_record(_call(lambda: self._client.wait_arm_operation(
            operation_id, timeout, poll_interval, renew_lease, heartbeat_interval)))

    def arm_stop(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.arm_stop))

    def arm_state(self) -> api.ArmState:
        return _arm_state_record(_call(self._client.arm_state))

    def arm_reconnect(self) -> api.ArmReconnectResponse:
        return _arm_reconnect_record(_call(self._client.arm_reconnect))

    def close(self) -> None:
        _call(self._client.close)

    def __enter__(self) -> 'DevClient':
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        _call(lambda: self._client.__exit__(exception_type, exception, traceback))



class _Observations:
    _observer: Any

    async def get_status(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, await _await(self._observer.get_status()))

    async def get_dog_status(self) -> api.DogStatus:
        return from_wire(api.DogStatus, await _await(self._observer.get_dog_status()))

    async def get_speed(self) -> api.SpeedLevel:
        return cast(api.SpeedLevel, await _await(self._observer.get_speed()))

    async def get_arm_status(self) -> api.ArmStatus:
        return from_wire(api.ArmStatus, await _await(self._observer.get_arm_status()))

    async def get_arm_state(self) -> api.ArmState:
        return _arm_state_record(await _await(self._observer.get_arm_state()))

    async def get_dog_action_status(self, action_id: str) -> api.DogActionStatus:
        return from_wire(api.DogActionStatus, await _await(self._observer.get_dog_action_status(action_id)))

    async def get_arm_operation(self, operation_id: str) -> api.ArmOperation:
        return _arm_operation_record(await _await(self._observer.get_arm_operation(operation_id)))


class ManagedClient(_Observations):
    """Synchronous bounded actions with scoped lease renewal and cleanup."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: float = .05, heartbeat_interval: float = .4, lease_policy: LeasePolicy = 'fail') -> None:
        self._managed = _managed.ManagedClient(url, owner=owner, request_timeout=request_timeout,
                                               poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                               lease_policy=lease_policy)
        self._observer = self._managed

    def run(self, action: ManagedAction, *, timeout: float = 30.0) -> ActionResult:
        return _action_result(_call(lambda: self._managed.run(_wire_action(action), timeout=timeout)))

    def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy, timeout: float = 60.0) -> SequenceResult:
        steps = tuple(_wire_action(action) for action in actions)
        return _sequence_result(_call(lambda: self._managed.run_sequence(steps, policy=policy, timeout=timeout)))

    def get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                         timeout: float = 10.0) -> CameraFrame:
        return _call(lambda: self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    def camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(self._managed.camera_sources))

    def set_speed(self, level: api.SpeedLevel = 'low', *, timeout: float = 30.0) -> ActionResult:
        return self.run(SetSpeed(level), timeout=timeout)

    def stand_up(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('standUp'), timeout=timeout)

    def stand_up_if_not(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('standUpIfNot'), timeout=timeout)

    def lie_down(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('lieDown'), timeout=timeout)

    def lie_down_if_not(self, *, timeout: float = 30.0) -> ActionResult:
        return self.run(DogPosture('lieDownIfNot'), timeout=timeout)

    def cancel(self) -> None:
        self._managed.cancel()

    def close(self) -> None:
        _call(self._managed.close)

    def __enter__(self) -> 'ManagedClient':
        self._managed.__enter__()
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        _call(lambda: self._managed.__exit__(exception_type, exception, traceback))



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

    async def run_sequence(self, actions: Sequence[ManagedAction], *, policy: SequencePolicy,
                           timeout: float = 60.0) -> SequenceResult:
        steps = tuple(_wire_action(action) for action in actions)
        return _sequence_result(await _await(self._managed.run_sequence(steps, policy=policy, timeout=timeout)))

    async def get_camera_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                               timeout: float = 10.0) -> CameraFrame:
        return await _await(self._managed.get_camera_frame(kind, source_id=source_id, timeout=timeout))

    async def camera_sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, await _await(self._managed.camera_sources()))

    async def set_speed(self, level: api.SpeedLevel = 'low', *, timeout: float = 30.0) -> ActionResult:
        return await self.run(SetSpeed(level), timeout=timeout)

    async def set_autonomous(self, enabled: bool, *, timeout: float = 30.0) -> ActionResult:
        """Request a mode switch and retain its typed dispatch evidence."""
        return _action_result(await _await(self._managed.set_autonomous(enabled, timeout=timeout)))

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



class CameraClient:
    """Read camera metadata, snapshots and streams with bounded HTTP requests."""

    def __init__(self, url: str, timeout: float = 5.0, max_frame_bytes: int = 16 * 1024 * 1024,
                 max_depth_bytes: int = 16 * 1024 * 1024) -> None:
        self._client = _camera.CameraClient(url, timeout, max_frame_bytes, max_depth_bytes)

    @property
    def url(self) -> str:
        return self._client.url

    @url.setter
    def url(self, value: str) -> None:
        self._client.url = value

    @property
    def timeout(self) -> float:
        return self._client.timeout

    @timeout.setter
    def timeout(self, value: float) -> None:
        self._client.timeout = value

    @property
    def max_frame_bytes(self) -> int:
        return self._client.max_frame_bytes

    @max_frame_bytes.setter
    def max_frame_bytes(self, value: int) -> None:
        self._client.max_frame_bytes = value

    @property
    def max_depth_bytes(self) -> int:
        return self._client.max_depth_bytes

    @max_depth_bytes.setter
    def max_depth_bytes(self, value: int) -> None:
        self._client.max_depth_bytes = value

    def sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(self._client.sources))

    def health(self) -> api.CameraHealth:
        return from_wire(api.CameraHealth, _call(self._client.health))

    def select_source(self, source_id: str) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(lambda: self._client.select_source(source_id)))

    def snapshot(self) -> bytes:
        return _call(self._client.snapshot)

    def get_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                  timeout: float = 10.0) -> CameraFrame:
        return _call(lambda: self._client.get_frame(kind, source_id=source_id, timeout=timeout))

    def stream(self) -> CameraStream:
        return _call(self._client.stream)


def check_preflight(status: api.ControlStatus, operation: api.MotionOperation, target: api.TargetTransport, *,
                    owns_lease: bool = False, parameters: Optional[MotionParameters] = None) -> api.PreflightResult:
    if not isinstance(status, api.ControlStatus):
        raise TypeError('status must be a ControlStatus dataclass')
    return from_wire(api.PreflightResult, _preflight.check_preflight(
        to_wire(status), operation, target, owns_lease=owns_lease, parameters=_parameters(parameters)))


def validate_speed_level(level: api.SpeedLevel) -> None:
    _validation.validate_speed_level(level)


def validate_dog_action(name: api.DogActionName, speed: Optional[float] = None, duration: float = 1., *,
                        capabilities: Optional[api.DogCapabilities] = None, limits: Optional[api.VelocityLimits] = None,
                        speed_level: api.SpeedLevel = 'low') -> api.Velocity:
    if capabilities is not None and not isinstance(capabilities, api.DogCapabilities):
        raise TypeError('capabilities must be a DogCapabilities dataclass')
    if limits is not None and not isinstance(limits, api.VelocityLimits):
        raise TypeError('limits must be a VelocityLimits dataclass')
    return from_wire(api.Velocity, _validation.validate_dog_action(
        name, speed, duration, capabilities=to_wire(capabilities), limits=to_wire(limits), speed_level=speed_level))


def validate_velocity(vx: float = 0., vy: float = 0., yaw: float = 0., ttl: float = .3, *,
                      limits: Optional[api.VelocityLimits] = None) -> None:
    if limits is not None and not isinstance(limits, api.VelocityLimits):
        raise TypeError('limits must be a VelocityLimits dataclass')
    _validation.validate_velocity(vx, vy, yaw, ttl, limits=to_wire(limits))


def validate_arm_jog(joint: api.ArmJoint, delta: float,
                     speed: Annotated[float, _Ranged(0.0, 360.0)] = DEFAULT_JOG_SPEED, *,
                     capabilities: Optional[api.ArmCapabilities] = None,
                     position_deg: Optional[api.ArmPosition] = None) -> None:
    """Validate a fully named joint and numeric degree-based jog limits.

    Args:
        speed: 0 to 360 degrees per second, inclusive.
    """
    if capabilities is not None and not isinstance(capabilities, api.ArmCapabilities):
        raise TypeError('capabilities must be an ArmCapabilities dataclass')
    if position_deg is not None and not isinstance(position_deg, api.ArmPosition):
        raise TypeError('position_deg must be an ArmPosition dataclass')
    _validation.validate_arm_jog(joint_to_wire(joint), delta, speed,
                                 capabilities=to_wire(capabilities), position_deg=to_wire(position_deg))
