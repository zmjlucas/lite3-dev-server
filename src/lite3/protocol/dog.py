"""Dog wire records for Lite3."""
from typing import Dict, List, Literal, Optional, TypedDict, Union

from .common import MotionRequest


DogPhase = Literal['disarmed', 'preparing', 'ready', 'moving', 'stopping', 'error']


DEFAULT_TRANSLATION_SPEED = 0.1
DEFAULT_TURN_SPEED = 0.2


DogActionName = Literal['forward', 'backward', 'turn_left', 'turn_right']


DogPostureName = Literal['standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot']


Posture = Literal['lying', 'standing', 'unknown']


VelocityAxis = Literal['vx', 'vy', 'yaw']


VelocityLimit = Literal['vx', 'vy', 'yaw', 'ttl']


class EulerAngles(TypedDict):
    roll: float
    pitch: float
    yaw: float


class _OptionalDogFeedback(TypedDict, total=False):
    posture: Posture
    sample_monotonic: Optional[float]
    balanced: Optional[bool]
    balance_lost: bool
    initialization: Literal['awaiting_first_stand', 'initialized', 'unknown']
    orientation_deg: EulerAngles
    angular_velocity_rad_s: EulerAngles
    velocity_world: Dict[VelocityAxis, float]
    velocity_body: Dict[VelocityAxis, float]


class DogFeedback(_OptionalDogFeedback):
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


class _OptionalDogReason(TypedDict, total=False):
    reason_code: str


class DogActionStatus(_OptionalDogReason):
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['running', 'completed', 'cancelled', 'fault', 'timed_out']
    reason: Optional[str]
    remaining_s: float


class DogSequenceActionStatus(_OptionalDogReason):
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['queued', 'running', 'completed', 'cancelled', 'fault', 'timed_out']
    reason: Optional[str]
    remaining_s: float


class DogSequenceStatus(TypedDict):
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault', 'timed_out']
    actions: List[DogSequenceActionStatus]
    zeroed_at: Optional[float]


class DogActionCapability(TypedDict):
    axis: Literal['vx', 'yaw']
    sign: Literal[-1, 1]
    max_speed: float
    speed_unit: Literal['m/s', 'rad/s']


class DogPostureStatus(_OptionalDogReason):
    id: str
    name: DogPostureName
    phase: Literal['running', 'completed', 'commanded_unverified', 'cancelled', 'fault']
    reason: Optional[str]


class DogAutonomousStatus(_OptionalDogReason):
    id: str
    enabled: bool
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]


class DogCrawlStatus(_OptionalDogReason):
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    verified: Literal[False]


class _OptionalDogCapabilities(TypedDict, total=False):
    max_sequence_actions: int


class DogCapabilities(_OptionalDogCapabilities):
    actions: Dict[DogActionName, DogActionCapability]
    max_duration: float


class _OptionalDogStatus(TypedDict, total=False):
    raw_velocity_ready: bool
    relaxed_velocity_ready: bool
    capabilities: DogCapabilities
    posture_action: Optional[DogPostureStatus]
    autonomous_action: Optional[DogAutonomousStatus]
    crawl_action: Optional[DogCrawlStatus]
    crawl_supported: bool
    sequence: Optional[DogSequenceStatus]
    stop_revision: Optional[str]
    stop_reason_code: Optional[str]


class DogStatus(_OptionalDogStatus):
    phase: DogPhase
    velocity: Dict[VelocityAxis, float]
    limits: Dict[VelocityLimit, float]
    error: Optional[str]
    stop_verified: Literal[False]
    simulated: bool
    motion_enabled: bool
    feedback: DogFeedback
    action: Optional[DogActionStatus]
    actions_enabled: bool


class VelocityRequest(MotionRequest):
    vx: float
    vy: float
    yaw: float
    ttl: float


class _OptionalDogActionRequest(MotionRequest, total=False):
    speed: float
    timeout: float
    preparation_timeout: float


class DogActionRequest(_OptionalDogActionRequest):
    name: DogActionName
    duration: float


class DogActionStatusRequest(TypedDict):
    id: str
