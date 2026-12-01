"""Public typed records for the Python SDK.

The device protocol uses JSON internally; callers use these dataclasses.
Angles in reported positions and limits are expressed in degrees.
"""
from dataclasses import dataclass
from typing import List, Literal, Optional, Union

from .angles import angle
from ._wire import (
    CAMERA_PROTOCOL_HEADER as CAMERA_PROTOCOL_HEADER,
    CAMERA_PROTOCOL_VERSION as CAMERA_PROTOCOL_VERSION,
    PROTOCOL_HEADER as PROTOCOL_HEADER,
    PROTOCOL_VERSION as PROTOCOL_VERSION,
    cameraBackend as cameraBackend,
    cameraHealthStatus as cameraHealthStatus,
    cameraKind as cameraKind,
    controlMode as controlMode,
    dogActionName as dogActionName,
    dogPhase as dogPhase,
    dogPostureName as dogPostureName,
    environment as environment,
    motionOperation as motionOperation,
    posture as posture,
    speedLevel as speedLevel,
    targetTransport as targetTransport,
    velocityAxis as velocityAxis,
    velocityLimit as velocityLimit,
)

armJoint = Literal['base', 'shoulder', 'elbow', 'wrist', 'hand']
armFeedbackJoint = armJoint


@dataclass(frozen=True)
class armTargets:
    """Absolute angular targets; omit a joint to preserve its previous target."""
    base: Optional[angle] = None
    shoulder: Optional[angle] = None
    elbow: Optional[angle] = None
    wrist: Optional[angle] = None
    hand: Optional[angle] = None


@dataclass(frozen=True)
class armJointValues:
    """Potentially partial joint values in degrees."""
    base: Optional[float] = None
    shoulder: Optional[float] = None
    elbow: Optional[float] = None
    wrist: Optional[float] = None
    hand: Optional[float] = None


@dataclass(frozen=True)
class armPosition:
    base: float
    shoulder: float
    elbow: float
    wrist: float
    hand: float


@dataclass(frozen=True)
class velocity:
    vx: float
    vy: float
    yaw: float


@dataclass(frozen=True)
class velocityLimits:
    vx: float
    vy: float
    yaw: float
    ttl: float


@dataclass(frozen=True)
class speedLevels:
    low: float
    medium: float
    high: float


@dataclass(frozen=True)
class cameraSource:
    id: str
    label: str
    device: str
    backend: cameraBackend
    available: bool
    error: Optional[str]
    kind: Optional[cameraKind] = None


@dataclass(frozen=True)
class cameraSourceCatalog:
    sources: List[cameraSource]
    selected: Optional[str]


@dataclass(frozen=True)
class cameraHealth:
    source: cameraBackend
    source_id: Optional[str]
    status: cameraHealthStatus
    frame_age_s: Optional[float]
    error: Optional[str]
    generation: int


@dataclass(frozen=True)
class errorResponse:
    error: str
    code: Optional[str] = None


@dataclass(frozen=True)
class dogFeedback:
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
    posture: Optional[posture] = None
    sample_monotonic: Optional[float] = None
    balanced: Optional[bool] = None
    initialization: Optional[Literal['awaiting_first_stand', 'initialized', 'unknown']] = None


@dataclass(frozen=True)
class dogActionStatus:
    speed_level: Optional[speedLevel]
    id: str
    name: dogActionName
    speed: float
    duration: float
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


@dataclass(frozen=True)
class dogSequenceActionStatus:
    speed_level: Optional[speedLevel]
    id: str
    name: dogActionName
    speed: float
    duration: float
    phase: Literal['queued', 'running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


@dataclass(frozen=True)
class dogSequenceStatus:
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    actions: List[dogSequenceActionStatus]
    zeroed_at: Optional[float]


@dataclass(frozen=True)
class dogActionCapability:
    axis: Literal['vx', 'yaw']
    sign: Literal[-1, 1]
    max_speed: float
    speed_unit: Literal['m/s', 'rad/s']


@dataclass(frozen=True)
class dogActionCapabilities:
    forward: Optional[dogActionCapability] = None
    backward: Optional[dogActionCapability] = None
    turn_left: Optional[dogActionCapability] = None
    turn_right: Optional[dogActionCapability] = None


@dataclass(frozen=True)
class dogPostureStatus:
    id: str
    name: dogPostureName
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


@dataclass(frozen=True)
class dogAutonomousStatus:
    """Writer dispatch outcome for a requested dog mode switch."""

    id: str
    enabled: bool
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


@dataclass(frozen=True)
class dogCapabilities:
    speed_levels: speedLevels
    actions: dogActionCapabilities
    max_duration: float
    max_sequence_actions: Optional[int] = None


@dataclass(frozen=True)
class dogStatus:
    speed_level: speedLevel
    phase: dogPhase
    velocity: velocity
    limits: velocityLimits
    error: Optional[str]
    stop_verified: Literal[False]
    simulated: bool
    motion_enabled: bool
    feedback: dogFeedback
    action: Optional[dogActionStatus]
    actions_enabled: bool
    raw_velocity_ready: Optional[bool] = None
    capabilities: Optional[dogCapabilities] = None
    posture_action: Optional[dogPostureStatus] = None
    autonomous_action: Optional[dogAutonomousStatus] = None
    sequence: Optional[dogSequenceStatus] = None
    stop_revision: Optional[str] = None


@dataclass(frozen=True)
class armSample:
    position_deg: armPosition
    sample_monotonic: float


@dataclass(frozen=True)
class armCachedFeedback(armSample):
    source: Literal['local_serial', 'ssh_serial']
    age_s: float
    fresh: bool
    observed: Literal[True]


@dataclass(frozen=True)
class armCommissioning:
    state: Literal['unavailable', 'simulated', 'readonly', 'pending_preflight', 'ready', 'recommission_required', 'closed']
    profile_loaded: bool
    nonce_consumed: bool


@dataclass(frozen=True)
class armObservationStatus:
    connected: bool
    reconnect_required: bool
    commissioning: armCommissioning
    cached_feedback: Optional[armCachedFeedback]


@dataclass(frozen=True)
class armDiagnosticOperation:
    operation_id: str
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified']
    reason: Optional[str]
    joint: armJoint
    delta_deg: float
    speed_deg_s: float
    observed_start: Optional[armSample]
    observed_end: Optional[armSample]
    targets_written: List[armPosition]
    hold_status: Literal['not_needed', 'requested', 'written', 'unavailable']
    observed_stationary: Optional[bool]
    stop_verified: Literal[False]


@dataclass(frozen=True)
class simulatedArmOperation:
    operation_id: str
    kind: Literal['simulated_targets']
    simulated: Literal[True]
    phase: Literal['moving', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    duration: float
    elapsed_s: float
    progress: float
    start_position_deg: armPosition
    target_position_deg: armPosition
    position_deg: armPosition
    stop_verified: Literal[False]


@dataclass(frozen=True)
class armHardwareOperation:
    operation_id: str
    kind: Literal['hardware_targets']
    simulated: Literal[False]
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified']
    reason: Optional[str]
    duration: float
    requested_targets: armJointValues
    acceleration_deg_s2: float
    target_position_deg: Optional[armPosition]
    commanded_position_deg: Optional[armPosition]
    tolerance_deg: float
    observed_position_deg: Optional[armPosition]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]
    joint: Optional[armJoint] = None
    delta_deg: Optional[float] = None
    speed_deg_s: Optional[float] = None
    controller_speed: Optional[float] = None
    planned_duration: Optional[float] = None


armOperation = Union[armDiagnosticOperation, simulatedArmOperation, armHardwareOperation]


@dataclass(frozen=True)
class armCapabilities:
    joints: List[armJoint]
    asynchronous: Literal[True]
    stop_verified: Literal[False]
    gripper_feedback: bool
    max_delta_deg: Optional[armJointValues] = None
    max_speed_deg_s: Optional[float] = None
    max_travel_deg: Optional[float] = None


@dataclass(frozen=True)
class armStatus:
    motion_enabled: bool
    reason: Optional[str]
    position_deg: Optional[armPosition]
    simulated: bool
    connected: Optional[bool] = None
    reconnect_required: Optional[bool] = None
    commissioning: Optional[armCommissioning] = None
    cached_feedback: Optional[armCachedFeedback] = None
    operation: Optional[armOperation] = None
    capabilities: Optional[armCapabilities] = None
    hardware_capabilities: Optional[armCapabilities] = None
    hardware_operation: Optional[armHardwareOperation] = None
    targets_initialized: Optional[bool] = None
    gripper_initialized: Optional[bool] = None


@dataclass(frozen=True)
class controlStatus:
    mode: controlMode
    environment: environment
    estop: bool
    safety_revision: str
    lease_active: bool
    dog: dogStatus
    arm: armStatus
    server_monotonic: Optional[float] = None


@dataclass(frozen=True)
class preflightReason:
    code: str
    message: str


@dataclass(frozen=True)
class preflightResult:
    ok: bool
    operation: motionOperation
    target: targetTransport
    reasons: List[preflightReason]
    status: controlStatus


@dataclass(frozen=True)
class acquireResponse:
    lease: str
    status: controlStatus


@dataclass(frozen=True)
class observedArmState:
    position_deg: armPosition
    observed: Literal[True]
    motion_enabled: bool
    reason: Optional[str]
    sample_monotonic: Optional[float] = None


@dataclass(frozen=True)
class unobservedArmState(armStatus):
    observed: Literal[False] = False


armState = Union[observedArmState, unobservedArmState]


@dataclass(frozen=True)
class armGatewayReconnect:
    connected: Literal[False]
    reconnect_required: Literal[False]
    motion_enabled: Literal[False]
    reason: str


armReconnectResponse = Union[armGatewayReconnect, unobservedArmState]


@dataclass(frozen=True)
class acquireRequest:
    owner: str


@dataclass(frozen=True)
class leaseRequest:
    lease: str


@dataclass(frozen=True)
class motionRequest(leaseRequest):
    seq: int


@dataclass(frozen=True)
class stopRequest:
    lease: Optional[str] = None


@dataclass(frozen=True)
class resetRequest:
    revision: str


@dataclass(frozen=True)
class velocityRequest(motionRequest):
    vx: float
    vy: float
    yaw: float
    ttl: float


@dataclass(frozen=True)
class dogActionRequest(motionRequest):
    name: dogActionName
    duration: float
    speed: Optional[float] = None


@dataclass(frozen=True)
class setSpeedRequest(motionRequest):
    level: Optional[speedLevel] = None


@dataclass(frozen=True)
class dogActionStatusRequest:
    id: str


@dataclass(frozen=True)
class armJogRequest(motionRequest):
    joint: armJoint
    delta: float
    speed: float
    acceleration: Optional[float] = None
    tolerance: Optional[float] = None


@dataclass(frozen=True)
class armOperationRequest:
    id: str


@dataclass(frozen=True)
class armActionRequest(motionRequest):
    targets: armJointValues
    duration: float
    speed: Optional[float] = None
    acceleration: Optional[float] = None
    tolerance: Optional[float] = None


@dataclass(frozen=True)
class velocityParameters:
    vx: float = 0.0
    vy: float = 0.0
    yaw: float = 0.0
    ttl: float = 0.3
