"""JSON request and response contracts for the Lite3 control and camera APIs."""
from typing import Dict, List, Literal, Optional, TypedDict, Union


# Every API response carries exactly one protocol version header.
PROTOCOL_HEADER = 'X-Lite3-Dev-Protocol'
PROTOCOL_VERSION = '3'
CAMERA_PROTOCOL_HEADER = 'X-Lite3-Camera-Protocol'
CAMERA_PROTOCOL_VERSION = '1'

cameraBackend = Literal['realsense', 'v4l2', 'rtsp', 'none']
cameraHealthStatus = Literal['starting', 'live', 'stale', 'error']
cameraKind = Literal['wide_angle', 'arm', 'depth']


class _optionalCameraSource(TypedDict, total=False):
    kind: cameraKind


class cameraSource(_optionalCameraSource):
    id: str
    label: str
    device: str
    backend: cameraBackend
    available: bool
    error: Optional[str]


class cameraSourceCatalog(TypedDict):
    sources: List[cameraSource]
    selected: Optional[str]


class cameraHealth(TypedDict):
    source: cameraBackend
    source_id: Optional[str]
    status: cameraHealthStatus
    frame_age_s: Optional[float]
    error: Optional[str]
    generation: int


class _optionalErrorCode(TypedDict, total=False):
    code: str


class errorResponse(_optionalErrorCode):
    """HTTP error envelope. A semantic code, when present, is stable across messages."""

    error: str


environment = Literal['dev', 'dist']
controlMode = Literal['disabled', 'readonly', 'hardware']
targetTransport = Literal['simulation', 'hardware']
motionOperation = Literal['acquire', 'dog/stand', 'dog/stand-up', 'dog/stand-up-if-not',
                          'dog/lie-down', 'dog/lie-down-if-not', 'dog/set-speed', 'dog/velocity', 'dog/action', 'arm/jog', 'arm/action']
dogPhase = Literal['disarmed', 'preparing', 'ready', 'moving', 'stopping', 'error']
speedLevel = Literal['low', 'medium', 'high']
dogActionName = Literal['forward', 'backward', 'turn_left', 'turn_right']
dogPostureName = Literal['standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot']
posture = Literal['lying', 'standing', 'unknown']
velocityAxis = Literal['vx', 'vy', 'yaw']
velocityLimit = Literal['vx', 'vy', 'yaw', 'ttl']
armJoint = Literal['b', 's', 'e', 'w', 'h']
armFeedbackJoint = Literal['b', 's', 'e', 'w', 'h']


class _optionalDogFeedback(TypedDict, total=False):
    posture: posture
    sample_monotonic: Optional[float]
    balanced: Optional[bool]
    initialization: Literal['awaiting_first_stand', 'initialized', 'unknown']


class dogFeedback(_optionalDogFeedback):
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


class dogActionStatus(TypedDict):
    speed_level: Optional[speedLevel]
    id: str
    name: dogActionName
    speed: float
    duration: float
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


class dogSequenceActionStatus(TypedDict):
    speed_level: Optional[speedLevel]
    id: str
    name: dogActionName
    speed: float
    duration: float
    phase: Literal['queued', 'running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    remaining_s: float


class dogSequenceStatus(TypedDict):
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    actions: List[dogSequenceActionStatus]
    zeroed_at: Optional[float]


class dogActionCapability(TypedDict):
    axis: Literal['vx', 'yaw']
    sign: Literal[-1, 1]
    max_speed: float
    speed_unit: Literal['m/s', 'rad/s']


class dogPostureStatus(TypedDict):
    id: str
    name: dogPostureName
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


class dogAutonomousStatus(TypedDict):
    id: str
    enabled: bool
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


class _optionalDogCapabilities(TypedDict, total=False):
    max_sequence_actions: int


class dogCapabilities(_optionalDogCapabilities):
    speed_levels: Dict[speedLevel, float]
    actions: Dict[dogActionName, dogActionCapability]
    max_duration: float


class _optionalDogStatus(TypedDict, total=False):
    raw_velocity_ready: bool
    capabilities: dogCapabilities
    posture_action: Optional[dogPostureStatus]
    autonomous_action: Optional[dogAutonomousStatus]
    sequence: Optional[dogSequenceStatus]
    stop_revision: Optional[str]


class dogStatus(_optionalDogStatus):
    speed_level: speedLevel
    phase: dogPhase
    velocity: Dict[velocityAxis, float]
    limits: Dict[velocityLimit, float]
    error: Optional[str]
    stop_verified: Literal[False]
    simulated: bool
    motion_enabled: bool
    feedback: dogFeedback
    action: Optional[dogActionStatus]
    actions_enabled: bool


class armSample(TypedDict):
    position_deg: Dict[armFeedbackJoint, float]
    sample_monotonic: float


class armCachedFeedback(armSample):
    """Last observation; times use the gateway host's monotonic clock."""

    source: Literal['local_serial', 'ssh_serial']
    age_s: float
    fresh: bool
    observed: Literal[True]


class armCommissioning(TypedDict):
    state: Literal['unavailable', 'simulated', 'readonly', 'pending_preflight',
                   'ready', 'recommission_required', 'closed']
    profile_loaded: bool
    nonce_consumed: bool


class armObservationStatus(TypedDict):
    connected: bool
    reconnect_required: bool
    commissioning: armCommissioning
    cached_feedback: Optional[armCachedFeedback]


class armDiagnosticOperation(TypedDict):
    operation_id: str
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled',
                   'fault', 'commanded_unverified']
    reason: Optional[str]
    joint: Literal['b', 'e', 'h']
    delta_deg: float
    speed_deg_s: float
    observed_start: Optional[armSample]
    observed_end: Optional[armSample]
    targets_written: List[Dict[armJoint, float]]
    hold_status: Literal['not_needed', 'requested', 'written', 'unavailable']
    observed_stationary: Optional[bool]
    stop_verified: Literal[False]


class simulatedArmOperation(TypedDict):
    operation_id: str
    kind: Literal['simulated_targets']
    simulated: Literal[True]
    phase: Literal['moving', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    duration: float
    elapsed_s: float
    progress: float
    start_position_deg: Dict[armJoint, float]
    target_position_deg: Dict[armJoint, float]
    position_deg: Dict[armJoint, float]
    stop_verified: Literal[False]


class _optionalArmHardwareJog(TypedDict, total=False):
    joint: armJoint
    delta_deg: float
    speed_deg_s: float
    controller_speed: float
    planned_duration: Optional[float]


class armHardwareOperation(_optionalArmHardwareJog):
    operation_id: str
    kind: Literal['hardware_targets']
    simulated: Literal[False]
    phase: Literal['preflight', 'moving', 'stopping', 'completed', 'cancelled', 'fault', 'commanded_unverified']
    reason: Optional[str]
    duration: float
    requested_targets: Dict[armJoint, float]
    acceleration_deg_s2: float
    target_position_deg: Optional[Dict[armJoint, float]]
    commanded_position_deg: Optional[Dict[armJoint, float]]
    tolerance_deg: float
    observed_position_deg: Optional[Dict[armJoint, float]]
    writes: int
    hold_status: Literal['not_needed', 'unavailable']
    stop_verified: Literal[False]


armOperation = Union[armDiagnosticOperation, simulatedArmOperation, armHardwareOperation]


class _optionalArmLimits(TypedDict, total=False):
    max_delta_deg: Dict[armJoint, float]
    max_speed_deg_s: float
    max_travel_deg: float


class armCapabilities(_optionalArmLimits):
    joints: List[armJoint]
    asynchronous: Literal[True]
    stop_verified: Literal[False]
    gripper_feedback: bool


class _optionalArmStatus(TypedDict, total=False):
    # Additions to protocol v1; older servers may omit these fields.
    connected: bool
    reconnect_required: bool
    commissioning: armCommissioning
    cached_feedback: Optional[armCachedFeedback]
    operation: Optional[armOperation]
    capabilities: armCapabilities
    hardware_capabilities: armCapabilities
    hardware_operation: Optional[armHardwareOperation]
    targets_initialized: bool
    gripper_initialized: bool


class armStatus(_optionalArmStatus):
    motion_enabled: bool
    reason: Optional[str]
    position_deg: Optional[Dict[armJoint, float]]
    simulated: bool


class _optionalControlStatus(TypedDict, total=False):
    server_monotonic: float


class controlStatus(_optionalControlStatus):
    mode: controlMode
    environment: environment
    estop: bool
    safety_revision: str
    lease_active: bool
    dog: dogStatus
    arm: armStatus


class preflightReason(TypedDict):
    code: str
    message: str


class preflightResult(TypedDict):
    ok: bool
    operation: motionOperation
    target: targetTransport
    reasons: List[preflightReason]
    status: controlStatus


class acquireResponse(TypedDict):
    lease: str
    status: controlStatus


class _optionalArmSample(TypedDict, total=False):
    sample_monotonic: float


class observedArmState(_optionalArmSample):
    """Controller-reported positions in degrees for all five joints."""

    position_deg: Dict[armFeedbackJoint, float]
    observed: Literal[True]
    motion_enabled: bool
    reason: Optional[str]


class unobservedArmState(armStatus):
    observed: Literal[False]


armState = Union[observedArmState, unobservedArmState]


class armGatewayReconnect(TypedDict):
    """A reconnect clears the gateway latch and leaves the transport unopened."""

    connected: Literal[False]
    reconnect_required: Literal[False]
    motion_enabled: Literal[False]
    reason: str


armReconnectResponse = Union[armGatewayReconnect, unobservedArmState]


class acquireRequest(TypedDict):
    owner: str


class leaseRequest(TypedDict):
    lease: str


class motionRequest(leaseRequest):
    seq: int


class stopRequest(TypedDict, total=False):
    lease: str


class resetRequest(TypedDict):
    revision: str


class velocityRequest(motionRequest):
    vx: float
    vy: float
    yaw: float
    ttl: float


class _optionalDogActionRequest(motionRequest, total=False):
    speed: float


class dogActionRequest(_optionalDogActionRequest):
    name: dogActionName
    duration: float


class setSpeedRequest(motionRequest, total=False):
    level: speedLevel


class dogActionStatusRequest(TypedDict):
    id: str


class _optionalArmMotionRequest(TypedDict, total=False):
    acceleration: float
    tolerance: float


class armJogRequest(motionRequest, _optionalArmMotionRequest):
    joint: armJoint
    delta: float
    speed: float


class armOperationRequest(TypedDict):
    id: str


class _optionalArmActionRequest(_optionalArmMotionRequest, total=False):
    speed: float


class armActionRequest(motionRequest, _optionalArmActionRequest):
    targets: Dict[armJoint, float]
    duration: float
