"""Typed arm records used by the SDK."""
from dataclasses import dataclass
import sys
from typing import List, Literal, Optional, Union

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from ..angles import Angle
from ..limits import ValueRange as _Ranged

ArmJoint = Literal['base', 'shoulder', 'elbow', 'wrist', 'hand']
ArmFeedbackJoint = ArmJoint


@dataclass(frozen=True)
class ArmTargets:
    """Absolute joint targets. Omitted joints use their measured starting positions.

    Bounds are inclusive and expressed in degrees. Use ``Deg`` or ``Rad``.

    Args:
        base: -180 to 180 degrees.
        shoulder: -90 to 90 degrees.
        elbow: -90 to 90 degrees.
        wrist: -90 to 90 degrees.
        hand: -45 to 45 degrees.
    """
    base: Optional[Annotated[Angle, _Ranged(-180.0, 180.0)]] = None
    shoulder: Optional[Annotated[Angle, _Ranged(-90.0, 90.0)]] = None
    elbow: Optional[Annotated[Angle, _Ranged(-90.0, 90.0)]] = None
    wrist: Optional[Annotated[Angle, _Ranged(-90.0, 90.0)]] = None
    hand: Optional[Annotated[Angle, _Ranged(-45.0, 45.0)]] = None


@dataclass(frozen=True)
class ArmJointValues:
    """Potentially partial joint values in degrees."""
    base: Optional[float] = None
    shoulder: Optional[float] = None
    elbow: Optional[float] = None
    wrist: Optional[float] = None
    hand: Optional[float] = None


@dataclass(frozen=True)
class ArmPosition:
    base: float
    shoulder: float
    elbow: float
    wrist: float
    hand: float


@dataclass(frozen=True)
class ArmSample:
    position_deg: ArmPosition
    sample_monotonic: float


@dataclass(frozen=True)
class ArmCachedFeedback(ArmSample):
    moving: bool
    source: Literal['local_serial', 'ssh_serial']
    age_s: float
    fresh: bool
    observed: Literal[True]


@dataclass(frozen=True)
class ArmCommissioning:
    state: Literal['unavailable', 'readonly', 'pending_preflight', 'ready', 'recommission_required', 'closed']
    profile_loaded: bool
    nonce_consumed: bool


@dataclass(frozen=True)
class ArmObservationStatus:
    connected: bool
    reconnect_required: bool
    commissioning: ArmCommissioning
    cached_feedback: Optional[ArmCachedFeedback]


@dataclass(frozen=True)
class ArmDiagnosticOperation:
    operation_id: str
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified']
    reason: Optional[str]
    joint: ArmJoint
    delta_deg: float
    speed_deg_s: float
    observed_start: Optional[ArmSample]
    observed_end: Optional[ArmSample]
    targets_written: List[ArmPosition]
    hold_status: Literal['not_needed', 'requested', 'written', 'unavailable']
    observed_stationary: Optional[bool]
    stop_verified: Literal[False]


@dataclass(frozen=True)
class ArmHardwareOperation:
    operation_id: str
    kind: Literal['hardware_targets']
    simulated: Literal[False]
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault',
                   'failed', 'timed_out', 'commanded_unverified']
    action_started: bool
    timeout_s: float
    reason: Optional[str]
    interpolation: Optional[Literal['quintic']]
    requested_targets: ArmJointValues
    acceleration_deg_s2: float
    target_position_deg: Optional[ArmPosition]
    commanded_position_deg: Optional[ArmPosition]
    tolerance_deg: float
    observed_position_deg: Optional[ArmPosition]
    observed_moving: Optional[bool]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]
    joint: Optional[ArmJoint] = None
    delta_deg: Optional[float] = None
    speed_deg_s: Optional[float] = None
    controller_speed: Optional[float] = None
    planned_duration: Optional[float] = None
    reason_code: Optional[str] = None
    initial_feedback_unavailable: bool = False
    strict: bool = True


@dataclass(frozen=True)
class ArmElasticityOperation:
    """One mode command; its physical effect is unverified."""
    operation_id: str
    kind: Literal['adaptive_elasticity']
    enabled: bool
    phase: Literal['preflight', 'moving', 'stopping', 'cancelled', 'fault', 'commanded_unverified', 'timed_out']
    reason: Optional[str]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]
    reason_code: Optional[str] = None


ArmOperation = Union[ArmDiagnosticOperation, ArmHardwareOperation, ArmElasticityOperation]


@dataclass(frozen=True)
class ArmCapabilities:
    joints: List[ArmJoint]
    asynchronous: Literal[True]
    stop_verified: Literal[False]
    gripper_feedback: bool
    max_delta_deg: Optional[ArmJointValues] = None
    max_speed_deg_s: Optional[float] = None
    max_travel_deg: Optional[float] = None


@dataclass(frozen=True)
class ArmStatus:
    motion_enabled: bool
    reason: Optional[str]
    position_deg: Optional[ArmPosition]
    simulated: bool
    connected: Optional[bool] = None
    reconnect_required: Optional[bool] = None
    commissioning: Optional[ArmCommissioning] = None
    cached_feedback: Optional[ArmCachedFeedback] = None
    capabilities: Optional[ArmCapabilities] = None
    hardware_operation: Optional[ArmHardwareOperation] = None
    elasticity_operation: Optional[ArmElasticityOperation] = None


@dataclass(frozen=True)
class ObservedArmState:
    position_deg: ArmPosition
    moving: bool
    observed: Literal[True]
    motion_enabled: bool
    reason: Optional[str]
    sample_monotonic: Optional[float] = None


@dataclass(frozen=True)
class UnobservedArmState(ArmStatus):
    observed: Literal[False] = False


ArmState = Union[ObservedArmState, UnobservedArmState]


@dataclass(frozen=True)
class ArmGatewayReconnect:
    connected: Literal[False]
    reconnect_required: Literal[False]
    motion_enabled: bool
    reason: Optional[str]


ArmReconnectResponse = Union[ArmGatewayReconnect, UnobservedArmState]
