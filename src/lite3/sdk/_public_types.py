"""Public motion, result, and error types."""
from dataclasses import dataclass, field
import sys
from typing import Any, Literal, Optional, Tuple, Union, cast

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from . import api, _camera, _client
from .managed import _managed_types as _managed
from .managed._policy import SequenceStatus
from lite3.protocol.verification import ReasonCode
from ._records import dog_action_parameters, joint_to_wire, targets_to_wire, to_wire
from .angles import Angle
from ._defaults import get_default_tolerance
from .limits import ValueRange as _Ranged


DogAction = _managed.DogAction
DogPosture = _managed.DogPosture
StandStill = _managed.StandStill
Stall = _managed.Stall
SetAutonomous = _managed.SetAutonomous
SetAdaptiveElasticity = _managed.SetAdaptiveElasticity
SetHolding = _managed.SetHolding
ToggleCrawl = _managed.ToggleCrawl
LeasePolicy = _managed.LeasePolicy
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
        speed: Greater than 0 and less than 360 degrees per second. Use ``Deg`` or ``Rad``.
        tolerance: Uses the current SDK default at construction, initially ``Deg(5)``.
        timeout: Server action time limit in seconds after the first feedback read.
    """

    joint: api.ArmJoint
    delta: Angle
    speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0, lo_inclusive=False, hi_inclusive=False)]] = None
    acceleration: Optional[Angle] = None
    tolerance: Angle = field(default_factory=get_default_tolerance)
    timeout: float = 30.0

    def __post_init__(self) -> None:
        _wire_action(self)


@dataclass(frozen=True)
class ArmAction:
    """Absolute joint targets. Omitted joints use their measured starting positions.

    Args:
        speed: Greater than 0 and less than 360 degrees per second. Use ``Deg`` or ``Rad``.
        tolerance: Uses the current SDK default at construction, initially ``Deg(5)``.
        timeout: Server action time limit in seconds after the first feedback read.
    """

    targets: api.ArmTargets
    speed: Optional[Annotated[Angle, _Ranged(0.0, 360.0, lo_inclusive=False, hi_inclusive=False)]] = None
    acceleration: Optional[Angle] = None
    interpolation: Optional[Literal['quintic']] = None
    tolerance: Angle = field(default_factory=get_default_tolerance)
    timeout: float = 30.0

    def __post_init__(self) -> None:
        _wire_action(self)


SequenceAction = Union[DogAction, StandStill, Stall, DogPosture, SetAutonomous, SetAdaptiveElasticity, ToggleCrawl,
                       ArmJog, ArmAction]
ManagedAction = Union[SequenceAction, SetHolding]
MotionParameters = Union[DogAction, ArmJog, ArmAction, api.VelocityParameters]


@dataclass(frozen=True)
class ActionResult:
    """The observed outcome of one action, including any check that failed.

    A reason_code can accompany a completed action if feedback was missing.
    """

    phase: ManagedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[api.ControlStatus] = None
    operation: Optional[api.ArmOperation] = None
    reason_code: Optional[ReasonCode] = None


@dataclass(frozen=True)
class SequenceResult:
    """Sequence status and one trace entry for each requested action.

    The sequence reason_code explains why execution stopped. See trace for
    the checks that failed while the sequence continued.
    """

    status: SequenceStatus
    trace: Tuple[Optional[ActionResult], ...] = ()
    reason: Optional[str] = None
    reason_code: Optional[ReasonCode] = None

    @property
    def results(self) -> Tuple[ActionResult, ...]:
        """Return the actions that have a recorded result."""
        return tuple(result for result in self.trace if result is not None)


class _ManagedError(DevClientError):
    def __init__(self, message: str, result: Union[ActionResult, SequenceResult]) -> None:
        super().__init__(message, code=self._code)
        self.result = result

    _code: str


class ExecutionError(_ManagedError):
    """The SDK could not complete or confirm command delivery."""

    _code = 'execution_error'


class VerificationError(_ManagedError):
    """The command was sent and the required verification failed."""

    _code = 'verification_error'


class CleanupError(_ManagedError):
    """A managed lease release or stop recovery failed. The result retains the available evidence."""

    _code = 'cleanup_error'


def _wire_action(action: ManagedAction) -> _managed.ManagedAction:
    if isinstance(action, ArmJog):
        return _managed.ArmJog(joint_to_wire(action.joint), action.delta, action.speed, action.acceleration,
                               action.tolerance, action.timeout)
    if isinstance(action, ArmAction):
        return _managed.ArmAction(targets_to_wire(action.targets), speed=action.speed,
                                  acceleration=action.acceleration, interpolation=action.interpolation,
                                  tolerance=action.tolerance, timeout=action.timeout)
    if isinstance(action, (DogAction, StandStill, Stall, DogPosture, SetAutonomous, SetAdaptiveElasticity,
                           SetHolding, ToggleCrawl)):
        return action
    raise ValueError('Expected a managed action dataclass')


def _parameters(value: Optional[MotionParameters]) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, (ArmAction, ArmJog)):
        return _managed._arm_parameters(cast(Any, _wire_action(value)))
    if isinstance(value, DogAction):
        return dog_action_parameters(value.name, value.speed, value.duration, timeout=value.timeout)
    if isinstance(value, api.VelocityParameters):
        return to_wire(value)
    raise TypeError('parameters must be a motion parameter dataclass')
