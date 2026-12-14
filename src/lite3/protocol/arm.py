"""Arm wire records for Lite3."""
from typing import Dict, List, Literal, Optional, TypedDict, Union

from .common import MotionRequest


ArmJoint = Literal['b', 's', 'e', 'w', 'h']


ArmFeedbackJoint = Literal['b', 's', 'e', 'w', 'h']


class ArmSample(TypedDict):
    position_deg: Dict[ArmFeedbackJoint, float]
    sample_monotonic: float


class _CachedArmSample(ArmSample):
    moving: bool


class ArmCachedFeedback(_CachedArmSample):
    """Last observation; times use the gateway host's monotonic clock."""

    source: Literal['local_serial', 'ssh_serial']
    age_s: float
    fresh: bool
    observed: Literal[True]


class ArmObservationStatus(TypedDict):
    connected: bool
    reconnect_required: bool
    closed: bool
    cached_feedback: Optional[ArmCachedFeedback]


class _OptionalArmReason(TypedDict, total=False):
    reason_code: str


class _OptionalArmHardwareFields(_OptionalArmReason, total=False):
    joint: ArmJoint
    delta_deg: float
    speed_deg_s: float
    controller_speed: float
    planned_duration: Optional[float]
    initial_feedback_unavailable: bool
    strict: bool


class ArmHardwareOperation(_OptionalArmHardwareFields):
    operation_id: str
    kind: Literal['hardware_targets']
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault',
                   'failed', 'timed_out', 'commanded_unverified']
    action_started: bool
    timeout_s: float
    reason: Optional[str]
    interpolation: Optional[Literal['quintic']]
    requested_targets: Dict[ArmJoint, float]
    acceleration_deg_s2: float
    target_position_deg: Optional[Dict[ArmJoint, float]]
    commanded_position_deg: Optional[Dict[ArmJoint, float]]
    tolerance_deg: float
    observed_position_deg: Optional[Dict[ArmJoint, float]]
    observed_moving: Optional[bool]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]


class ArmElasticityOperation(_OptionalArmReason):
    operation_id: str
    kind: Literal['adaptive_elasticity']
    enabled: bool
    phase: Literal['preflight', 'moving', 'stopping', 'cancelled', 'fault', 'commanded_unverified', 'timed_out']
    reason: Optional[str]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]


ArmOperation = Union[ArmHardwareOperation, ArmElasticityOperation]


class ArmCapabilities(TypedDict):
    joints: List[ArmJoint]
    asynchronous: Literal[True]
    stop_verified: Literal[False]
    gripper_feedback: bool
    adaptive_elasticity_supported: bool


class _OptionalArmStatus(TypedDict, total=False):
    connected: bool
    reconnect_required: bool
    closed: bool
    cached_feedback: Optional[ArmCachedFeedback]
    capabilities: ArmCapabilities
    hardware_operation: Optional[ArmHardwareOperation]
    elasticity_operation: Optional[ArmElasticityOperation]


class ArmStatus(_OptionalArmStatus):
    motion_enabled: bool
    reason: Optional[str]


class _OptionalArmSample(TypedDict, total=False):
    sample_monotonic: float


class ObservedArmState(_OptionalArmSample):
    """Feedback positions in degrees for all five joints.

    The shoulder sign follows the target direction.
    """

    position_deg: Dict[ArmFeedbackJoint, float]
    moving: bool
    observed: Literal[True]
    motion_enabled: bool
    reason: Optional[str]


class UnobservedArmState(ArmStatus):
    observed: Literal[False]


ArmState = Union[ObservedArmState, UnobservedArmState]


class ArmGatewayReconnect(TypedDict):
    """A reconnect clears the gateway latch and leaves the transport unopened."""

    connected: Literal[False]
    reconnect_required: Literal[False]
    motion_enabled: bool
    reason: Optional[str]


ArmReconnectResponse = Union[ArmGatewayReconnect, UnobservedArmState]


class _OptionalArmMotionRequest(TypedDict, total=False):
    acceleration: float
    tolerance: float
    completion_frequency: float
    timeout: float
    preparation_timeout: float


class ArmJogRequest(MotionRequest, _OptionalArmMotionRequest):
    joint: ArmJoint
    delta: float
    speed: float


class ArmOperationRequest(TypedDict):
    id: str


class _OptionalArmActionRequest(_OptionalArmMotionRequest, total=False):
    speed: float
    interpolation: Optional[Literal['quintic']]


class ArmActionRequest(MotionRequest, _OptionalArmActionRequest):
    targets: Dict[ArmJoint, float]
