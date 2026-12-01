"""Dataclass-based SDK facade over the validated protocol implementation."""
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Awaitable, Callable, Optional, Sequence, Tuple, Type, TypeVar, Union, cast

from . import api, _camera, _client, _managed, _async_managed as _async
from . import _preflight, _validation
from ._records import from_wire, joint_to_wire, targets_to_wire, to_wire
from .angles import angle, deg

dogAction = _managed.dogAction
dogPosture = _managed.dogPosture
setSpeed = _managed.setSpeed
leasePolicy = _managed.leasePolicy
sequencePolicy = _managed.sequencePolicy
managedPhase = _managed.managedPhase
devClientError = _client.devClientError
cameraClientError = _camera.cameraClientError
cameraFrame = _camera.cameraFrame
depthFrame = _camera.depthFrame
cameraStream = _camera.cameraStream


class preflightError(devClientError):
    """Local preflight rejection with a typed decision record."""

    def __init__(self, result: api.preflightResult) -> None:
        super().__init__('Preflight blocked: ' + '; '.join(reason.message for reason in result.reasons))
        self.result = result


class devClientTimeout(devClientError, TimeoutError):
    """An arm wait timed out; operation contains the latest known snapshot."""

    def __init__(self, operation_id: str, operation: Optional[api.armOperation]) -> None:
        super().__init__('Timed out waiting for arm operation ' + operation_id)
        self.operation_id = operation_id
        self.operation = operation


class cameraFrameUnavailable(cameraClientError):
    """A frame is unavailable; health describes the source's current state."""

    def __init__(self, health: api.cameraHealth) -> None:
        super().__init__(health.error or 'Camera frame unavailable: ' + health.status, 503)
        self.health = health


@dataclass(frozen=True)
class armJog:
    """Relative motion for a fully named joint with explicit angular units."""

    joint: api.armJoint
    delta: angle
    speed: Optional[angle] = None
    acceleration: Optional[angle] = None
    tolerance: angle = deg(1)

    def __post_init__(self) -> None:
        _wire_action(self)


@dataclass(frozen=True)
class armAction:
    """Absolute joint targets; omitted targets retain their last commanded value."""

    targets: api.armTargets
    duration: float
    speed: Optional[angle] = None
    acceleration: Optional[angle] = None
    tolerance: angle = deg(1)

    def __post_init__(self) -> None:
        _wire_action(self)


managedAction = Union[dogAction, dogPosture, setSpeed, armJog, armAction]
motionParameters = Union[dogAction, setSpeed, armJog, armAction, api.velocityParameters]


@dataclass(frozen=True)
class actionResult:
    """One managed outcome and the available status and operation evidence."""

    phase: managedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[api.controlStatus] = None
    operation: Optional[api.armOperation] = None
    cleanup_error: Optional[str] = None


@dataclass(frozen=True)
class sequenceResult:
    """Managed outcomes in execution order, with the sequence phase and reason."""

    phase: managedPhase
    results: Tuple[actionResult, ...] = ()
    reason: Optional[str] = None


def _wire_action(action: managedAction) -> _managed.managedAction:
    if isinstance(action, armJog):
        return _managed.armJog(joint_to_wire(action.joint), action.delta, action.speed, action.acceleration, action.tolerance)
    if isinstance(action, armAction):
        return _managed.armAction(targets_to_wire(action.targets), action.duration, action.speed, action.acceleration, action.tolerance)
    if isinstance(action, (dogAction, dogPosture, setSpeed)):
        return action
    raise ValueError('Expected a managed action dataclass')


def _parameters(value: Optional[motionParameters]) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, (armAction, armJog)):
        return _managed._arm_parameters(cast(Any, _wire_action(value)))
    if isinstance(value, (dogAction, setSpeed, api.velocityParameters)):
        return to_wire(value)
    raise TypeError('parameters must be a motion parameter dataclass')



def _arm_operation_record(value: Any) -> api.armOperation:
    return cast(api.armOperation, from_wire(cast(Type[Any], api.armOperation), value))


def _arm_state_record(value: Any) -> api.armState:
    return cast(api.armState, from_wire(cast(Type[Any], api.armState), value))


def _arm_reconnect_record(value: Any) -> api.armReconnectResponse:
    return cast(api.armReconnectResponse, from_wire(cast(Type[Any], api.armReconnectResponse), value))


def _action_result(value: _managed.actionResult) -> actionResult:
    return actionResult(value.phase, value.action_id, value.reason,
                        from_wire(api.controlStatus, value.status) if value.status is not None else None,
                        _arm_operation_record(value.operation) if value.operation is not None else None,
                        value.cleanup_error)


def _sequence_result(value: _managed.sequenceResult) -> sequenceResult:
    return sequenceResult(value.phase, tuple(_action_result(item) for item in value.results), value.reason)


def _convert_error(error: Exception) -> Exception:
    if isinstance(error, _client.preflightError):
        return preflightError(from_wire(api.preflightResult, error.result))
    if isinstance(error, _client.devClientTimeout):
        return devClientTimeout(error.operation_id,
                                _arm_operation_record(error.operation) if error.operation is not None else None)
    if isinstance(error, _camera.cameraFrameUnavailable):
        return cameraFrameUnavailable(from_wire(api.cameraHealth, error.health))
    return error


_T = TypeVar('_T')


def _call(operation: Callable[[], _T]) -> _T:
    try:
        return operation()
    except (devClientError, cameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise


async def _await(operation: Awaitable[_T]) -> _T:
    try:
        return await operation
    except (devClientError, cameraClientError) as error:
        converted = _convert_error(error)
        if converted is not error:
            raise converted from error
        raise


class devClient:
    """Explicit synchronous control client with dataclass inputs and results."""
    MAX_RESPONSE = _client.devClient.MAX_RESPONSE

    def __init__(self, url: str, timeout: float = 2.0, *, target: Optional[api.targetTransport] = None) -> None:
        self._client = _client.devClient(url, timeout, target=target)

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
    def target(self) -> Optional[api.targetTransport]:
        return self._client.target

    @property
    def lease(self) -> Optional[str]:
        return self._client.lease

    def status(self) -> api.controlStatus:
        """Read the service status and its typed dog and arm snapshots."""
        return from_wire(api.controlStatus, _call(self._client.status))

    def preflight(self, operation: api.motionOperation, *, status: Optional[api.controlStatus] = None,
                  parameters: Optional[motionParameters] = None) -> api.preflightResult:
        """Evaluate readiness for the selected target using typed parameters."""
        if status is not None and not isinstance(status, api.controlStatus):
            raise TypeError('status must be a controlStatus dataclass')
        return from_wire(api.preflightResult, _call(lambda: self._client.preflight(
            operation, status=to_wire(status), parameters=_parameters(parameters))))

    def acquire(self, owner: str = 'python-sdk') -> api.acquireResponse:
        """Acquire the shared control lease after protocol and target checks."""
        return from_wire(api.acquireResponse, _call(lambda: self._client.acquire(owner)))

    def heartbeat(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.heartbeat))

    def stand(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.stand))

    def stand_up(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.stand_up))

    def stand_up_if_not(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.stand_up_if_not))

    def lie_down(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.lie_down))

    def lie_down_if_not(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.lie_down_if_not))

    def velocity(self, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0, ttl: float = .3) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.velocity(vx, vy, yaw, ttl)))

    def set_speed(self, level: api.speedLevel = 'low') -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.set_speed(level)))

    def dog_action(self, name: api.dogActionName, speed: Optional[float] = None, duration: float = 1.0) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.dog_action(name, speed, duration)))

    def dog_action_status(self, action_id: str) -> api.dogActionStatus:
        return from_wire(api.dogActionStatus, _call(lambda: self._client.dog_action_status(action_id)))

    def forward(self, duration: float = 1.0) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.forward(duration)))

    def backward(self, duration: float = 1.0) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.backward(duration)))

    def turn_left(self, speed: float = .2, duration: float = 1.0) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.turn_left(speed, duration)))

    def turn_right(self, speed: float = .2, duration: float = 1.0) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.turn_right(speed, duration)))

    def stop(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.stop))

    def release(self) -> Optional[api.controlStatus]:
        status = _call(self._client.release)
        return from_wire(api.controlStatus, status) if status is not None else None

    def estop(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.estop))

    def reset(self, revision: str) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(lambda: self._client.reset(revision)))

    def arm_jog(self, joint: api.armJoint, delta: angle, speed: Optional[angle] = None, *,
                acceleration: Optional[angle] = None, tolerance: angle = deg(1)) -> api.controlStatus:
        """Submit a relative joint motion with explicit angular units."""
        wire_joint = joint_to_wire(joint)
        return from_wire(api.controlStatus, _call(lambda: self._client.arm_jog(
            wire_joint, delta, speed, acceleration=acceleration, tolerance=tolerance)))

    def arm_action(self, targets: api.armTargets, duration: float, *, speed: Optional[angle] = None,
                   acceleration: Optional[angle] = None, tolerance: angle = deg(1)) -> api.controlStatus:
        """Submit absolute targets. The first hardware action requires all five joints.

        Omitted joints retain their last submitted targets. Hardware completion
        uses controller feedback and the chosen tolerance.
        """
        values = targets_to_wire(targets)
        return from_wire(api.controlStatus, _call(lambda: self._client.arm_action(
            values, duration, speed=speed, acceleration=acceleration, tolerance=tolerance)))

    def arm_operation(self, operation_id: str) -> api.armOperation:
        return _arm_operation_record(_call(lambda: self._client.arm_operation(operation_id)))

    def wait_arm_operation(self, operation_id: str, timeout: float = 30.0, poll_interval: float = .1,
                           renew_lease: bool = True, heartbeat_interval: float = .5) -> api.armOperation:
        """Poll one operation and optionally renew the lease until it terminates.

        A timeout raises devClientTimeout with the latest available snapshot.
        """
        return _arm_operation_record(_call(lambda: self._client.wait_arm_operation(
            operation_id, timeout, poll_interval, renew_lease, heartbeat_interval)))

    def arm_stop(self) -> api.controlStatus:
        return from_wire(api.controlStatus, _call(self._client.arm_stop))

    def arm_state(self) -> api.armState:
        return _arm_state_record(_call(self._client.arm_state))

    def arm_reconnect(self) -> api.armReconnectResponse:
        return _arm_reconnect_record(_call(self._client.arm_reconnect))

    def close(self) -> None:
        _call(self._client.close)

    def __enter__(self) -> 'devClient':
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        _call(lambda: self._client.__exit__(exception_type, exception, traceback))



class _observations:
    _observer: Any

    async def get_status(self) -> api.controlStatus:
        return from_wire(api.controlStatus, await _await(self._observer.get_status()))

    async def get_dog_status(self) -> api.dogStatus:
        return from_wire(api.dogStatus, await _await(self._observer.get_dog_status()))

    async def get_speed(self) -> api.speedLevel:
        return cast(api.speedLevel, await _await(self._observer.get_speed()))

    async def get_arm_status(self) -> api.armStatus:
        return from_wire(api.armStatus, await _await(self._observer.get_arm_status()))

    async def get_arm_state(self) -> api.armState:
        return _arm_state_record(await _await(self._observer.get_arm_state()))

    async def get_dog_action_status(self, action_id: str) -> api.dogActionStatus:
        return from_wire(api.dogActionStatus, await _await(self._observer.get_dog_action_status(action_id)))

    async def get_arm_operation(self, operation_id: str) -> api.armOperation:
        return _arm_operation_record(await _await(self._observer.get_arm_operation(operation_id)))


class managedClient(_observations):
    """Synchronous bounded actions with scoped lease renewal and cleanup."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: float = .05, heartbeat_interval: float = .4, lease_policy: leasePolicy = 'fail') -> None:
        self._managed = _managed.managedClient(url, owner=owner, request_timeout=request_timeout,
                                               poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                               lease_policy=lease_policy)
        self._observer = self._managed

    def run(self, action: managedAction, *, timeout: float = 30.0) -> actionResult:
        return _action_result(_call(lambda: self._managed.run(_wire_action(action), timeout=timeout)))

    def run_sequence(self, actions: Sequence[managedAction], *, policy: sequencePolicy, timeout: float = 60.0) -> sequenceResult:
        steps = tuple(_wire_action(action) for action in actions)
        return _sequence_result(_call(lambda: self._managed.run_sequence(steps, policy=policy, timeout=timeout)))

    def get_camera_frame(self, kind: api.cameraKind, *, timeout: float = 10.0) -> cameraFrame:
        return _call(lambda: self._managed.get_camera_frame(kind, timeout=timeout))

    def set_speed(self, level: api.speedLevel = 'low', *, timeout: float = 30.0) -> actionResult:
        return self.run(setSpeed(level), timeout=timeout)

    def stand_up(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('standUp'), timeout=timeout)

    def stand_up_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('standUpIfNot'), timeout=timeout)

    def lie_down(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('lieDown'), timeout=timeout)

    def lie_down_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return self.run(dogPosture('lieDownIfNot'), timeout=timeout)

    def cancel(self) -> None:
        self._managed.cancel()

    def close(self) -> None:
        _call(self._managed.close)

    def __enter__(self) -> 'managedClient':
        self._managed.__enter__()
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                 traceback: Optional[TracebackType]) -> None:
        _call(lambda: self._managed.__exit__(exception_type, exception, traceback))



class asyncManagedClient(_observations):
    """Awaitable managed actions with cancellation and scoped lease cleanup."""

    def __init__(self, url: str, *, owner: str = 'python-managed-sdk', request_timeout: float = .5,
                 poll_interval: float = .05, heartbeat_interval: float = .4, lease_policy: leasePolicy = 'fail') -> None:
        self._managed = _async.asyncManagedClient(url, owner=owner, request_timeout=request_timeout,
                                                  poll_interval=poll_interval, heartbeat_interval=heartbeat_interval,
                                                  lease_policy=lease_policy)
        self._observer = self._managed

    async def run(self, action: managedAction, *, timeout: float = 30.0) -> actionResult:
        return _action_result(await _await(self._managed.run(_wire_action(action), timeout=timeout)))

    async def run_sequence(self, actions: Sequence[managedAction], *, policy: sequencePolicy,
                           timeout: float = 60.0) -> sequenceResult:
        steps = tuple(_wire_action(action) for action in actions)
        return _sequence_result(await _await(self._managed.run_sequence(steps, policy=policy, timeout=timeout)))

    async def get_camera_frame(self, kind: api.cameraKind, *, timeout: float = 10.0) -> cameraFrame:
        return await _await(self._managed.get_camera_frame(kind, timeout=timeout))

    async def set_speed(self, level: api.speedLevel = 'low', *, timeout: float = 30.0) -> actionResult:
        return await self.run(setSpeed(level), timeout=timeout)

    async def set_autonomous(self, enabled: bool, *, timeout: float = 30.0) -> actionResult:
        """Request a mode switch and retain its typed dispatch evidence."""
        return _action_result(await _await(self._managed.set_autonomous(enabled, timeout=timeout)))

    async def stand_up(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('standUp'), timeout=timeout)

    async def stand_up_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('standUpIfNot'), timeout=timeout)

    async def lie_down(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('lieDown'), timeout=timeout)

    async def lie_down_if_not(self, *, timeout: float = 30.0) -> actionResult:
        return await self.run(dogPosture('lieDownIfNot'), timeout=timeout)

    def cancel(self) -> None:
        self._managed.cancel()

    async def aclose(self) -> None:
        await _await(self._managed.aclose())

    async def __aenter__(self) -> 'asyncManagedClient':
        await self._managed.__aenter__()
        return self

    async def __aexit__(self, exception_type: Optional[Type[BaseException]], exception: Optional[BaseException],
                        traceback: Optional[TracebackType]) -> None:
        await _await(self._managed.__aexit__(exception_type, exception, traceback))



class cameraClient:
    """Read camera metadata, snapshots and streams with bounded HTTP requests."""

    def __init__(self, url: str, timeout: float = 5.0, max_frame_bytes: int = 16 * 1024 * 1024,
                 max_depth_bytes: int = 16 * 1024 * 1024) -> None:
        self._client = _camera.cameraClient(url, timeout, max_frame_bytes, max_depth_bytes)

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

    def sources(self) -> api.cameraSourceCatalog:
        return from_wire(api.cameraSourceCatalog, _call(self._client.sources))

    def health(self) -> api.cameraHealth:
        return from_wire(api.cameraHealth, _call(self._client.health))

    def select_source(self, source_id: str) -> api.cameraSourceCatalog:
        return from_wire(api.cameraSourceCatalog, _call(lambda: self._client.select_source(source_id)))

    def snapshot(self) -> bytes:
        return _call(self._client.snapshot)

    def get_frame(self, kind: api.cameraKind, *, timeout: float = 10.0) -> cameraFrame:
        return _call(lambda: self._client.get_frame(kind, timeout=timeout))

    def stream(self) -> cameraStream:
        return _call(self._client.stream)


def check_preflight(status: api.controlStatus, operation: api.motionOperation, target: api.targetTransport, *,
                    owns_lease: bool = False, parameters: Optional[motionParameters] = None) -> api.preflightResult:
    if not isinstance(status, api.controlStatus):
        raise TypeError('status must be a controlStatus dataclass')
    return from_wire(api.preflightResult, _preflight.check_preflight(
        to_wire(status), operation, target, owns_lease=owns_lease, parameters=_parameters(parameters)))


def validate_speed_level(level: api.speedLevel) -> None:
    _validation.validate_speed_level(level)


def validate_dog_action(name: api.dogActionName, speed: Optional[float] = None, duration: float = 1., *,
                        capabilities: Optional[api.dogCapabilities] = None, limits: Optional[api.velocityLimits] = None,
                        speed_level: api.speedLevel = 'low') -> api.velocity:
    if capabilities is not None and not isinstance(capabilities, api.dogCapabilities):
        raise TypeError('capabilities must be a dogCapabilities dataclass')
    if limits is not None and not isinstance(limits, api.velocityLimits):
        raise TypeError('limits must be a velocityLimits dataclass')
    return from_wire(api.velocity, _validation.validate_dog_action(
        name, speed, duration, capabilities=to_wire(capabilities), limits=to_wire(limits), speed_level=speed_level))


def validate_velocity(vx: float = 0., vy: float = 0., yaw: float = 0., ttl: float = .3, *,
                      limits: Optional[api.velocityLimits] = None) -> None:
    if limits is not None and not isinstance(limits, api.velocityLimits):
        raise TypeError('limits must be a velocityLimits dataclass')
    _validation.validate_velocity(vx, vy, yaw, ttl, limits=to_wire(limits))


def validate_arm_jog(joint: api.armJoint, delta: float, speed: float = 2., *,
                     capabilities: Optional[api.armCapabilities] = None,
                     position_deg: Optional[api.armPosition] = None) -> None:
    """Validate a fully named joint and numeric degree-based jog limits."""
    if capabilities is not None and not isinstance(capabilities, api.armCapabilities):
        raise TypeError('capabilities must be an armCapabilities dataclass')
    if position_deg is not None and not isinstance(position_deg, api.armPosition):
        raise TypeError('position_deg must be an armPosition dataclass')
    _validation.validate_arm_jog(joint_to_wire(joint), delta, speed,
                                 capabilities=to_wire(capabilities), position_deg=to_wire(position_deg))
