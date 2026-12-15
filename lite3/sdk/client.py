"""Explicit SDK control client."""
import sys
from types import TracebackType
from typing import Literal, Optional, Type

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from lite3.protocol.dog import DEFAULT_TRANSLATION_SPEED, DEFAULT_TURN_SPEED
from . import api, _client
from ._conversion import _arm_operation_record, _arm_state_record, _arm_reconnect_record, _call
from ._public_types import MotionParameters, _parameters
from ._public_types import DevClientError as DevClientError
from ._public_types import DevClientTimeout as DevClientTimeout
from ._public_types import PreflightError as PreflightError
from ._records import from_wire, joint_to_wire, targets_to_wire, to_wire
from .angles import Angle
from .limits import DOG_SPEED_RANGE, DOG_SPEED_RANGES, VELOCITY_RANGES, ValueRange as _Ranged


class DevClient:
    """Explicit synchronous control client with configurable control-read retries."""
    MAX_RESPONSE = _client.DevClient.MAX_RESPONSE

    def __init__(self, url: str, timeout: float = 2.0, *, target: api.TargetTransport = 'hardware',
                 read_retries: int = 1) -> None:
        self._client = _client.DevClient(url, timeout, target=target, read_retries=read_retries)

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
    def target(self) -> api.TargetTransport:
        return self._client.target

    @property
    def lease(self) -> Optional[str]:
        return self._client.lease

    def status(self) -> api.ControlStatus:
        """Read the service status and its typed dog and arm snapshots."""
        return from_wire(api.ControlStatus, _call(self._client.status))

    def set_speaker(self, enabled: bool) -> None:
        """Send the speaker switch command without acquiring a motion lease."""
        _call(lambda: self._client.set_speaker(enabled))

    def query_speaker(self) -> None:
        """Request speaker feedback; this does not wait for a response."""
        _call(self._client.query_speaker)

    def speaker_status(self) -> api.SpeakerStatus:
        """Read the last observed speaker state and its age."""
        return from_wire(api.SpeakerStatus, _call(self._client.speaker_status))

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

    def stand_up(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stand_up))

    def stand_up_if_not(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.stand_up_if_not))

    def lie_down(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.lie_down))

    def lie_down_if_not(self) -> api.ControlStatus:
        return from_wire(api.ControlStatus, _call(self._client.lie_down_if_not))

    def toggle_crawl(self) -> api.ControlStatus:
        """Request one crawl/normal toggle while retaining the control lease."""
        return from_wire(api.ControlStatus, _call(self._client.toggle_crawl))

    def toggle_adaptive_elasticity(self, enabled: bool, *,
                                   preparation_timeout: Optional[float] = None) -> api.ControlStatus:
        """Select the R5 elasticity mode. Preparation can wait up to 30 seconds by default."""
        return from_wire(api.ControlStatus, _call(lambda: self._client.toggle_adaptive_elasticity(
            enabled, preparation_timeout=preparation_timeout)))

    def velocity(self, vx: Annotated[float, VELOCITY_RANGES['vx']] = 0.0,
                 vy: Annotated[float, VELOCITY_RANGES['vy']] = 0.0,
                 yaw: Annotated[float, VELOCITY_RANGES['yaw']] = 0.0, ttl: float = .3) -> api.ControlStatus:
        """Send raw velocity.

        Args:
            vx: -1 to 1 m/s. Positive values move the dog forward.
            vy: -0.5 to 0.5 m/s. Positive values move the dog left.
            yaw: -0.3 to 0.3 rad/s. Positive values turn the dog right.
        """
        return from_wire(api.ControlStatus, _call(lambda: self._client.velocity(vx, vy, yaw, ttl)))

    def dog_action(self, name: api.DogActionName,
                   speed: Optional[Annotated[float, DOG_SPEED_RANGE]] = None,
                   duration: float = 1.0, *, timeout: Optional[float] = None,
                   preparation_timeout: Optional[float] = None) -> api.ControlStatus:
        """Start an action with its requested speed.

        Args:
            speed: 0 to 1 m/s forward or backward, 0 to 0.5 m/s sideways, or
                0 to 0.3 rad/s for turns. Defaults are 0.1 m/s and 0.2 rad/s.
        """
        return from_wire(api.ControlStatus, _call(lambda: self._client.dog_action(
            name, speed, duration, timeout=timeout, preparation_timeout=preparation_timeout)))

    def dog_action_status(self, action_id: str) -> api.DogActionStatus:
        return from_wire(api.DogActionStatus, _call(lambda: self._client.dog_action_status(action_id)))

    def move_forward(self, *, duration: float = 1.0,
                     speed: Annotated[float, DOG_SPEED_RANGES['vx']] = DEFAULT_TRANSLATION_SPEED) -> api.ControlStatus:
        """Move forward for the specified time in seconds.

        Args:
            speed: 0 to 1 m/s, inclusive. Default is 0.1 m/s.
        """
        return self.dog_action('move_forward', speed=speed, duration=duration)

    def move_backward(self, *, duration: float = 1.0,
                      speed: Annotated[float, DOG_SPEED_RANGES['vx']] = DEFAULT_TRANSLATION_SPEED) -> api.ControlStatus:
        """Move backward for the specified time in seconds.

        Args:
            speed: 0 to 1 m/s, inclusive. Default is 0.1 m/s.
        """
        return self.dog_action('move_backward', speed=speed, duration=duration)

    def move_left(self, *, duration: float = 1.0,
                  speed: Annotated[float, DOG_SPEED_RANGES['vy']] = DEFAULT_TRANSLATION_SPEED) -> api.ControlStatus:
        """Move left for the specified time in seconds with zero commanded yaw rate.

        Args:
            speed: 0 to 0.5 m/s, inclusive. Default is 0.1 m/s.
        """
        return self.dog_action('move_left', speed=speed, duration=duration)

    def move_right(self, *, duration: float = 1.0,
                   speed: Annotated[float, DOG_SPEED_RANGES['vy']] = DEFAULT_TRANSLATION_SPEED) -> api.ControlStatus:
        """Move right for the specified time in seconds with zero commanded yaw rate.

        Args:
            speed: 0 to 0.5 m/s, inclusive. Default is 0.1 m/s.
        """
        return self.dog_action('move_right', speed=speed, duration=duration)

    def turn_left(self, *, duration: float = 1.0,
                  speed: Annotated[float, DOG_SPEED_RANGES['yaw']] = DEFAULT_TURN_SPEED) -> api.ControlStatus:
        """Turn left for the specified time in seconds.

        Args:
            speed: 0 to 0.3 rad/s, inclusive. Default is 0.2 rad/s.
        """
        return self.dog_action('turn_left', speed=speed, duration=duration)

    def turn_right(self, *, duration: float = 1.0,
                   speed: Annotated[float, DOG_SPEED_RANGES['yaw']] = DEFAULT_TURN_SPEED) -> api.ControlStatus:
        """Turn right for the specified time in seconds.

        Args:
            speed: 0 to 0.3 rad/s, inclusive. Default is 0.2 rad/s.
        """
        return self.dog_action('turn_right', speed=speed, duration=duration)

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
                speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0, lo_inclusive=False, hi_inclusive=False)]] = None, *,
                acceleration: Optional[Angle] = None, tolerance: Optional[Angle] = None,
                timeout: float = 30.0, preparation_timeout: Optional[float] = None) -> api.ControlStatus:
        """Submit a relative joint motion with explicit angular units.

        Args:
            speed: Greater than 0 and less than 360 degrees per second. Use ``Deg`` or ``Rad``.
            tolerance: ``None`` uses the current SDK default, initially ``Deg(5)``.
            timeout: Server action time limit in seconds after the first fresh sample.
            preparation_timeout: Seconds to wait for that sample. The server default is 30.
        """
        wire_joint = joint_to_wire(joint)
        return from_wire(api.ControlStatus, _call(lambda: self._client.arm_jog(
            wire_joint, delta, speed, acceleration=acceleration, tolerance=tolerance, timeout=timeout,
            preparation_timeout=preparation_timeout)))

    def arm_action(self, targets: api.ArmTargets, *,
                   speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0, lo_inclusive=False, hi_inclusive=False)]] = None,
                   acceleration: Optional[Angle] = None, tolerance: Optional[Angle] = None,
                   interpolation: Optional[Literal['quintic']] = None, timeout: float = 30.0,
                   preparation_timeout: Optional[float] = None) -> api.ControlStatus:
        """Submit absolute targets. Omitted joints use their measured starting positions.

        The server checks all five joints against the selected angular tolerance.

        Args:
            speed: Greater than 0 and less than 360 degrees per second. Use ``Deg`` or ``Rad``.
            tolerance: ``None`` uses the current SDK default, initially ``Deg(5)``.
            timeout: Server action time limit in seconds after the first fresh sample.
            preparation_timeout: Seconds to wait for that sample. The server default is 30.
        """
        values = targets_to_wire(targets)
        return from_wire(api.ControlStatus, _call(lambda: self._client.arm_action(
            values, speed=speed, acceleration=acceleration, tolerance=tolerance, interpolation=interpolation,
            timeout=timeout, preparation_timeout=preparation_timeout)))

    def arm_operation(self, operation_id: str) -> api.ArmOperation:
        return _arm_operation_record(_call(lambda: self._client.arm_operation(operation_id)))

    def wait_arm_operation(self, operation_id: str, timeout: Optional[float] = None, poll_interval: Optional[float] = None,
                           renew_lease: bool = True, heartbeat_interval: float = .5) -> api.ArmOperation:
        """Poll one operation and optionally renew the lease until it terminates.

        The default wait follows a hardware target operation through its final feedback read.
        An explicit wait timeout raises DevClientTimeout with the latest available snapshot.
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
