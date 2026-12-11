"""Action records, validation, and evidence for managed execution."""

from dataclasses import dataclass, field
import math
import sys
from typing import Dict, Literal, Mapping, Optional, Sequence, Tuple, Union, cast

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from .. import _records
from ..angles import Angle
from .._defaults import get_default_tolerance
from ..limits import ValueRange as _Ranged
from .._client import DevClientError
from .._validation import _validate_parameters, validate_arm_jog, validate_dog_action
from ._policy import SequencePolicy as SequencePolicy
from lite3.protocol.wire import ArmJoint, ArmOperation, ControlStatus, DogActionName, DogPostureName

ManagedPhase = Literal['completed', 'cancelled', 'fault', 'timed_out', 'unknown', 'commanded_unverified',
                       'commanded_out_of_tolerance']
LeasePolicy = Literal['fail', 'wait']
_TERMINAL = ('completed', 'cancelled', 'fault', 'commanded_unverified', 'commanded_out_of_tolerance')
_POSTURE_PATHS = {'standUp': 'dog/stand-up', 'standUpIfNot': 'dog/stand-up-if-not',
                  'lieDown': 'dog/lie-down', 'lieDownIfNot': 'dog/lie-down-if-not'}


@dataclass(frozen=True)
class DogAction:
    """A timed dog translation or turn.

    Args:
        speed: Translation speed is 0 to 1 m/s, inclusive. Turn speed is
            0 to 0.3 rad/s. Defaults are 0.1 m/s and 0.2 rad/s.
    """

    name: DogActionName
    speed: Optional[Annotated[float, _Ranged(0.0, 1.0)]] = None
    duration: float = 1.0

    def __post_init__(self) -> None:
        validate_dog_action(self.name, self.speed, self.duration)


@dataclass(frozen=True)
class StandStill:
    """Keep the dog standing in place for a duration in seconds."""

    duration: float

    def __post_init__(self) -> None:
        _number(self.duration, 'duration')


@dataclass(frozen=True)
class Stall:
    """Wait for a duration in seconds without commanding the robot."""

    duration: float

    def __post_init__(self) -> None:
        _number(self.duration, 'duration')


@dataclass(frozen=True)
class _EnableHolding:
    """Prepare a standing dog and retain its lease."""


@dataclass(frozen=True)
class SetHolding:
    """Enable or release the client's standing hold across actions."""

    enabled: bool


@dataclass(frozen=True)
class SetAutonomous:
    """Select autonomous or manual dog control."""

    enabled: bool


@dataclass(frozen=True)
class ToggleCrawl:
    """Request one vendor crawl-height toggle."""


@dataclass(frozen=True)
class SetAdaptiveElasticity:
    """Select the arm's adaptive elasticity mode."""

    enabled: bool


@dataclass(frozen=True)
class DogPosture:
    """Strict or conditional posture operation, also usable in run_sequence."""

    name: DogPostureName


@dataclass(frozen=True)
class ArmJog:
    """Relative joint motion with explicit, consistent angular units."""

    joint: ArmJoint
    delta: Angle
    speed: Optional[Angle] = None
    acceleration: Optional[Angle] = None
    tolerance: Angle = field(default_factory=get_default_tolerance)

    def __post_init__(self) -> None:
        _validate(self)


@dataclass(frozen=True)
class ArmAction:
    """Absolute joint targets with optional quintic interpolation."""

    targets: Mapping[ArmJoint, Angle]
    speed: Optional[Angle] = None
    acceleration: Optional[Angle] = None
    interpolation: Optional[Literal['quintic']] = None
    tolerance: Angle = field(default_factory=get_default_tolerance)

    def __post_init__(self) -> None:
        _validate(self)


ManagedAction = Union[DogAction, StandStill, Stall, DogPosture, SetHolding, _EnableHolding, SetAutonomous, ToggleCrawl,
                      SetAdaptiveElasticity, ArmJog, ArmAction]


@dataclass(frozen=True)
class ActionResult:
    """Outcome with unchanged server evidence; physical stop stays unverified."""

    phase: ManagedPhase
    action_id: Optional[str] = None
    reason: Optional[str] = None
    status: Optional[ControlStatus] = None
    operation: Optional[ArmOperation] = None
    cleanup_error: Optional[str] = None


@dataclass(frozen=True)
class SequenceResult:
    """Sequence outcome, attempted step evidence, and scoped cleanup errors."""

    phase: ManagedPhase
    results: Tuple[ActionResult, ...] = ()
    reason: Optional[str] = None
    cleanup_error: Optional[str] = None
    _single_result: Optional[ActionResult] = field(default=None, repr=False, compare=False)
    _stopped_by_policy: bool = field(default=False, repr=False, compare=False)


class _Abort(Exception):
    def __init__(self, phase: ManagedPhase, reason: str) -> None:
        self.phase = phase
        self.reason = reason


class _HeartbeatFailure(Exception):
    def __init__(self, error: DevClientError) -> None:
        self.error = error


def _number(value: float, name: str, maximum: Optional[float] = None) -> None:
    valid = isinstance(value, (int, float)) and not isinstance(value, bool)
    try:
        valid = valid and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or value <= 0 or (maximum is not None and value > maximum):
        raise ValueError('{} is outside the permitted finite range'.format(name))


def _validate(action: ManagedAction) -> None:
    if isinstance(action, DogAction):
        validate_dog_action(action.name, action.speed, action.duration)
    elif isinstance(action, (StandStill, Stall)):
        _number(action.duration, 'duration')
    elif isinstance(action, _EnableHolding):
        pass
    elif isinstance(action, SetHolding):
        raise ValueError('SetHolding is available only through run')
    elif isinstance(action, (SetAutonomous, SetAdaptiveElasticity)):
        if type(action.enabled) is not bool:
            raise ValueError('enabled must be a boolean')
    elif isinstance(action, ToggleCrawl):
        pass
    elif isinstance(action, DogPosture):
        if action.name not in _POSTURE_PATHS:
            raise ValueError('Unsupported dog posture operation')
    elif isinstance(action, ArmJog):
        _validate_parameters('arm/jog', _arm_parameters(action))
    elif isinstance(action, ArmAction):
        if not isinstance(action.targets, Mapping):
            raise ValueError('Arm action targets must be a mapping')
        _validate_parameters('arm/action', _arm_parameters(action))
    else:
        raise ValueError('Expected a managed action')


def _arm_parameters(action: Union[ArmJog, ArmAction]) -> Dict[str, object]:
    if isinstance(action, ArmAction):
        return _records.arm_action_parameters(action.targets, action.speed, action.acceleration,
                                              action.tolerance, action.interpolation)
    return _records.arm_jog_parameters(action.joint, action.delta, action.speed,
                                       action.acceleration, action.tolerance)


def _available(state: ControlStatus) -> None:
    if state['mode'] != 'hardware':
        raise _Abort('fault', 'Target control mode does not permit actions')
    if state['dog']['simulated'] or state['arm']['simulated']:
        raise _Abort('fault', 'Target must use hardware transport')
    if state['estop'] or state['dog']['error']:
        raise _Abort('fault', 'Control is latched; explicit caller reset is required')


def _capabilities(actions: Sequence[ManagedAction], state: ControlStatus) -> None:
    _available(state)
    initialized = state['arm'].get('targets_initialized') is not False
    for action in actions:
        assert not isinstance(action, SetHolding)  # Holding is handled before execution.
        if isinstance(action, Stall):
            continue
        if isinstance(action, (DogAction, StandStill, DogPosture, _EnableHolding, SetAutonomous, ToggleCrawl)):
            if not state['dog']['motion_enabled']:
                raise _Abort('fault', 'Dog output is disabled on this target')
            if isinstance(action, (StandStill, _EnableHolding)):
                continue
            if isinstance(action, DogPosture):
                if 'posture_action' not in state['dog']:
                    raise _Abort('fault', 'Target does not support posture operations')
                continue
            if isinstance(action, SetAutonomous):
                if 'autonomous_action' not in state['dog']:
                    raise _Abort('fault', 'Target does not support autonomous mode switching')
                continue
            if isinstance(action, ToggleCrawl):
                if state['dog'].get('crawl_supported') is not True:
                    raise _Abort('fault', 'Target does not support crawl switching')
                continue
            dog_caps = state['dog'].get('capabilities')
            if dog_caps is None:
                raise _Abort('fault', 'Target dog action capability is unavailable')
            try:
                validate_dog_action(action.name, action.speed, action.duration,
                                    capabilities=dog_caps, limits=state['dog']['limits'])
            except ValueError as error:
                raise _Abort('fault', str(error)) from None
        else:
            arm = state['arm']
            if not arm['motion_enabled']:
                raise _Abort('fault', arm['reason'] or 'Arm motion is disabled on this target')
            if isinstance(action, SetAdaptiveElasticity):
                if 'elasticity_operation' not in arm:
                    raise _Abort('fault', 'Target does not support adaptive elasticity')
                initialized = False
                continue
            if isinstance(action, ArmAction):
                caps = arm.get('capabilities')
                if caps is None or 'max_delta_deg' in caps:
                    raise _Abort('fault', 'Arm target actions are unavailable on this target')
                if any(joint not in caps['joints'] for joint in action.targets):
                    raise _Abort('fault', 'Arm joint is unavailable on this target')
                if not initialized and set(action.targets) != set('bsewh'):
                    raise _Abort('fault', 'Set all five joint targets with arm/action first')
                if not initialized and action.interpolation is not None:
                    raise _Abort('fault', 'Interpolation requires saved five-joint targets')
                initialized = True
                continue
            caps = arm.get('capabilities')
            if caps is None:
                raise _Abort('fault', 'Arm capabilities are unavailable')
            if not initialized:
                raise _Abort('fault', 'Set all five joint targets with arm/action first')
            try:
                parameters = _arm_parameters(action)
                validate_arm_jog(action.joint, cast(float, parameters['delta']),
                                 cast(float, parameters['speed']), capabilities=caps)
            except ValueError as error:
                raise _Abort('fault', str(error)) from None
