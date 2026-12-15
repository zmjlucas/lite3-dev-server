"""Dog motion definitions and wire records for Lite3."""
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, TypedDict, Union

from .common import MotionRequest


DogPhase = Literal['disarmed', 'preparing', 'ready', 'moving', 'stopping', 'error']


DEFAULT_TRANSLATION_SPEED = 0.1
DEFAULT_TURN_SPEED = 0.2
MAX_ACTION_DURATION = 10.0


DogActionName = Literal['move_forward', 'move_backward', 'move_left', 'move_right', 'turn_left', 'turn_right']


DogPostureName = Literal['standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot']


Posture = Literal['lying', 'standing', 'unknown']


VelocityAxis = Literal['vx', 'vy', 'yaw']


VelocityLimit = Literal['vx', 'vy', 'yaw', 'ttl']


VELOCITY_LIMITS: Dict[VelocityLimit, float] = {'vx': 1.0, 'vy': 0.5, 'yaw': 0.3, 'ttl': 0.5}
SPEED_UNITS: Dict[VelocityAxis, Literal['m/s', 'rad/s']] = {'vx': 'm/s', 'vy': 'm/s', 'yaw': 'rad/s'}


@dataclass(frozen=True)
class DogActionSpec:
    """One signed axis for a timed command in autonomous mode."""

    axis: VelocityAxis
    sign: Literal[-1, 1]

    @property
    def default_speed(self) -> float:
        return DEFAULT_TURN_SPEED if self.axis == 'yaw' else DEFAULT_TRANSLATION_SPEED

    @property
    def max_speed(self) -> float:
        return VELOCITY_LIMITS[self.axis]

    @property
    def speed_unit(self) -> Literal['m/s', 'rad/s']:
        return SPEED_UNITS[self.axis]

    def velocity(self, speed: float) -> Dict[VelocityAxis, float]:
        values: Dict[VelocityAxis, float] = {'vx': 0., 'vy': 0., 'yaw': 0.}
        values[self.axis] = self.sign * speed
        return values


# Lite3_ROS e4ab5dc1, Jetson2Motion.cpp, CmdVelCallback passes linear.y
# unchanged to 0x0145 and negates angular.z for 0x0141.
DOG_ACTIONS: Dict[DogActionName, DogActionSpec] = {
    'move_forward': DogActionSpec('vx', 1),
    'move_backward': DogActionSpec('vx', -1),
    'move_left': DogActionSpec('vy', 1),
    'move_right': DogActionSpec('vy', -1),
    'turn_left': DogActionSpec('yaw', -1),
    'turn_right': DogActionSpec('yaw', 1),
}


def dog_action_spec(name: DogActionName) -> DogActionSpec:
    if not isinstance(name, str) or name not in DOG_ACTIONS:
        raise ValueError('Unsupported dog action')
    return DOG_ACTIONS[name]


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
    axis: VelocityAxis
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


class DogCapabilities(TypedDict):
    max_sequence_actions: int
    actions: Dict[DogActionName, DogActionCapability]
    max_duration: float


class DogStatus(TypedDict):
    sequence: Optional[DogSequenceStatus]
    stop_revision: Optional[str]
    stop_reason_code: Optional[str]
    phase: DogPhase
    velocity: Dict[VelocityAxis, float]
    limits: Dict[VelocityLimit, float]
    error: Optional[str]
    stop_verified: Literal[False]
    motion_enabled: bool
    feedback: DogFeedback
    action: Optional[DogActionStatus]
    actions_enabled: bool
    raw_velocity_ready: bool
    relaxed_velocity_ready: bool
    capabilities: DogCapabilities
    posture_action: Optional[DogPostureStatus]
    autonomous_action: Optional[DogAutonomousStatus]
    crawl_action: Optional[DogCrawlStatus]
    crawl_supported: bool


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
