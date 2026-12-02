"""Public typed records for the Python SDK.

The device protocol uses JSON internally; callers use these dataclasses.
Angles in reported positions and limits are expressed in degrees.
"""
from dataclasses import dataclass
from typing import List, Literal, Optional, Union

from .angles import Angle
from ._wire import (
    CAMERA_PROTOCOL_HEADER as CAMERA_PROTOCOL_HEADER,
    CAMERA_PROTOCOL_VERSION as CAMERA_PROTOCOL_VERSION,
    PROTOCOL_HEADER as PROTOCOL_HEADER,
    PROTOCOL_VERSION as PROTOCOL_VERSION,
    CameraBackend as CameraBackend,
    CameraHealthStatus as CameraHealthStatus,
    CameraKind as CameraKind,
    ControlMode as ControlMode,
    DogActionName as DogActionName,
    DogPhase as DogPhase,
    DogPostureName as DogPostureName,
    Environment as Environment,
    MotionOperation as MotionOperation,
    Posture as Posture,
    SpeedLevel as SpeedLevel,
    TargetTransport as TargetTransport,
    VelocityAxis as VelocityAxis,
    VelocityLimit as VelocityLimit,
)

ArmJoint = Literal['base', 'shoulder', 'elbow', 'wrist', 'hand']
ArmFeedbackJoint = ArmJoint


@dataclass(frozen=True)
class ArmTargets:
    """Absolute angular targets; omit a joint to preserve its previous target."""
    base: Optional[Angle] = None
    shoulder: Optional[Angle] = None
    elbow: Optional[Angle] = None
    wrist: Optional[Angle] = None
    hand: Optional[Angle] = None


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
class Velocity:
    vx: float
    vy: float
    yaw: float


@dataclass(frozen=True)
class VelocityLimits:
    vx: float
    vy: float
    yaw: float
    ttl: float


@dataclass(frozen=True)
class SpeedLevels:
    low: float
    medium: float
    high: float


@dataclass(frozen=True)
class CameraSource:
    id: str
    label: str
    device: str
    backend: CameraBackend
    available: bool
    error: Optional[str]
    kind: Optional[CameraKind] = None


@dataclass(frozen=True)
class CameraSourceCatalog:
    sources: List[CameraSource]
    selected: Optional[str]


@dataclass(frozen=True)
class CameraHealth:
    source: CameraBackend
    source_id: Optional[str]
    status: CameraHealthStatus
    frame_age_s: Optional[float]
    error: Optional[str]
    generation: int


@dataclass(frozen=True)
class ErrorResponse:
    error: str
    code: Optional[str] = None


@dataclass(frozen=True)
class DogFeedback:
    observed: bool
    simulated: bool
    fresh: bool
    age_s: Optional[float]
    basic_state: Optional[int]
    gait_state: Optional[int]
    motion_state: Optional[int]
    standing: bool
    motion_ready: bool
    reason: Optional[str]
    posture: Optional[Posture] = None
    sample_monotonic: Optional[float] = None
    balanced: Optional[bool] = None
    initialization: Optional[Literal['awaiting_first_stand', 'initialized', 'unknown']] = None


@dataclass(frozen=True)
class DogActionStatus:
    speed_level: Optional[SpeedLevel]
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


@dataclass(frozen=True)
class DogSequenceActionStatus:
    speed_level: Optional[SpeedLevel]
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['queued', 'running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


@dataclass(frozen=True)
class DogSequenceStatus:
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    actions: List[DogSequenceActionStatus]
    zeroed_at: Optional[float]


@dataclass(frozen=True)
class DogActionCapability:
    axis: Literal['vx', 'yaw']
    sign: Literal[-1, 1]
    max_speed: float
    speed_unit: Literal['m/s', 'rad/s']


@dataclass(frozen=True)
class DogActionCapabilities:
    forward: Optional[DogActionCapability] = None
    backward: Optional[DogActionCapability] = None
    turn_left: Optional[DogActionCapability] = None
    turn_right: Optional[DogActionCapability] = None


@dataclass(frozen=True)
class DogPostureStatus:
    id: str
    name: DogPostureName
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


@dataclass(frozen=True)
class DogAutonomousStatus:
    """Writer dispatch outcome for a requested dog mode switch."""

    id: str
    enabled: bool
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


@dataclass(frozen=True)
class DogCapabilities:
    speed_levels: SpeedLevels
    actions: DogActionCapabilities
    max_duration: float
    max_sequence_actions: Optional[int] = None


@dataclass(frozen=True)
class DogStatus:
    speed_level: SpeedLevel
    phase: DogPhase
    velocity: Velocity
    limits: VelocityLimits
    error: Optional[str]
    stop_verified: Literal[False]
    simulated: bool
    motion_enabled: bool
    feedback: DogFeedback
    action: Optional[DogActionStatus]
    actions_enabled: bool
    raw_velocity_ready: Optional[bool] = None
    capabilities: Optional[DogCapabilities] = None
    posture_action: Optional[DogPostureStatus] = None
    autonomous_action: Optional[DogAutonomousStatus] = None
    sequence: Optional[DogSequenceStatus] = None
    stop_revision: Optional[str] = None


@dataclass(frozen=True)
class ArmSample:
    position_deg: ArmPosition
    sample_monotonic: float


@dataclass(frozen=True)
class ArmCachedFeedback(ArmSample):
    source: Literal['local_serial', 'ssh_serial']
    age_s: float
    fresh: bool
    observed: Literal[True]


@dataclass(frozen=True)
class ArmCommissioning:
    state: Literal['unavailable', 'simulated', 'readonly', 'pending_preflight', 'ready', 'recommission_required', 'closed']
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
class SimulatedArmOperation:
    operation_id: str
    kind: Literal['simulated_targets']
    simulated: Literal[True]
    phase: Literal['moving', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    duration: float
    elapsed_s: float
    progress: float
    start_position_deg: ArmPosition
    target_position_deg: ArmPosition
    position_deg: ArmPosition
    stop_verified: Literal[False]


@dataclass(frozen=True)
class ArmHardwareOperation:
    operation_id: str
    kind: Literal['hardware_targets']
    simulated: Literal[False]
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified']
    reason: Optional[str]
    duration: float
    requested_targets: ArmJointValues
    acceleration_deg_s2: float
    target_position_deg: Optional[ArmPosition]
    commanded_position_deg: Optional[ArmPosition]
    tolerance_deg: float
    observed_position_deg: Optional[ArmPosition]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]
    joint: Optional[ArmJoint] = None
    delta_deg: Optional[float] = None
    speed_deg_s: Optional[float] = None
    controller_speed: Optional[float] = None
    planned_duration: Optional[float] = None


ArmOperation = Union[ArmDiagnosticOperation, SimulatedArmOperation, ArmHardwareOperation]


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
    operation: Optional[ArmOperation] = None
    capabilities: Optional[ArmCapabilities] = None
    hardware_capabilities: Optional[ArmCapabilities] = None
    hardware_operation: Optional[ArmHardwareOperation] = None
    targets_initialized: Optional[bool] = None
    gripper_initialized: Optional[bool] = None


@dataclass(frozen=True)
class ControlStatus:
    mode: ControlMode
    environment: Environment
    estop: bool
    safety_revision: str
    lease_active: bool
    dog: DogStatus
    arm: ArmStatus
    server_monotonic: Optional[float] = None


@dataclass(frozen=True)
class PreflightReason:
    code: str
    message: str


@dataclass(frozen=True)
class PreflightResult:
    ok: bool
    operation: MotionOperation
    target: TargetTransport
    reasons: List[PreflightReason]
    status: ControlStatus


@dataclass(frozen=True)
class AcquireResponse:
    lease: str
    status: ControlStatus


@dataclass(frozen=True)
class ObservedArmState:
    position_deg: ArmPosition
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
    motion_enabled: Literal[False]
    reason: str


ArmReconnectResponse = Union[ArmGatewayReconnect, UnobservedArmState]


@dataclass(frozen=True)
class AcquireRequest:
    owner: str


@dataclass(frozen=True)
class LeaseRequest:
    lease: str


@dataclass(frozen=True)
class MotionRequest(LeaseRequest):
    seq: int


@dataclass(frozen=True)
class StopRequest:
    lease: Optional[str] = None


@dataclass(frozen=True)
class ResetRequest:
    revision: str


@dataclass(frozen=True)
class VelocityRequest(MotionRequest):
    vx: float
    vy: float
    yaw: float
    ttl: float


@dataclass(frozen=True)
class DogActionRequest(MotionRequest):
    name: DogActionName
    duration: float
    speed: Optional[float] = None


@dataclass(frozen=True)
class SetSpeedRequest(MotionRequest):
    level: Optional[SpeedLevel] = None


@dataclass(frozen=True)
class DogActionStatusRequest:
    id: str


@dataclass(frozen=True)
class ArmJogRequest(MotionRequest):
    joint: ArmJoint
    delta: float
    speed: float
    acceleration: Optional[float] = None
    tolerance: Optional[float] = None


@dataclass(frozen=True)
class ArmOperationRequest:
    id: str


@dataclass(frozen=True)
class ArmActionRequest(MotionRequest):
    targets: ArmJointValues
    duration: float
    speed: Optional[float] = None
    acceleration: Optional[float] = None
    tolerance: Optional[float] = None


@dataclass(frozen=True)
class VelocityParameters:
    vx: float = 0.0
    vy: float = 0.0
    yaw: float = 0.0
    ttl: float = 0.3
