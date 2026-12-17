"""Typed dog records used by the SDK."""
from dataclasses import dataclass
import sys
from typing import List, Literal, Optional

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from ..limits import VELOCITY_RANGES
from lite3.protocol.dog import (DogActionName, DogPhase, DogPostureName, Posture,
                                VelocityAxis, VelocityLimit)


@dataclass(frozen=True)
class SpeakerStatus:
    enabled: Optional[bool]
    age_s: Optional[float]


@dataclass(frozen=True)
class Velocity:
    vx: float
    vy: float
    yaw: float


@dataclass(frozen=True)
class EulerAngles:
    roll: float
    pitch: float
    yaw: float


@dataclass(frozen=True)
class VelocityLimits:
    vx: float
    vy: float
    yaw: float
    ttl: float


@dataclass(frozen=True)
class DogFeedback:
    observed: bool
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
    orientation_deg: Optional[EulerAngles] = None
    angular_velocity_rad_s: Optional[EulerAngles] = None
    velocity_world: Optional[Velocity] = None
    velocity_body: Optional[Velocity] = None
    balance_lost: Optional[bool] = None


@dataclass(frozen=True)
class DogActionStatus:
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['running', 'completed', 'cancelled', 'fault', 'timed_out']
    reason: Optional[str]
    remaining_s: float
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class DogSequenceActionStatus:
    id: str
    name: DogActionName
    speed: float
    duration: float
    phase: Literal['queued', 'running', 'completed', 'cancelled', 'fault', 'timed_out']
    reason: Optional[str]
    remaining_s: float
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class DogSequenceStatus:
    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault', 'timed_out']
    actions: List[DogSequenceActionStatus]
    zeroed_at: Optional[float]


@dataclass(frozen=True)
class DogActionCapability:
    axis: VelocityAxis
    sign: Literal[-1, 1]
    max_speed: float
    speed_unit: Literal['m/s', 'rad/s']


@dataclass(frozen=True)
class DogActionCapabilities:
    move_forward: Optional[DogActionCapability] = None
    move_backward: Optional[DogActionCapability] = None
    move_left: Optional[DogActionCapability] = None
    move_right: Optional[DogActionCapability] = None
    turn_left: Optional[DogActionCapability] = None
    turn_right: Optional[DogActionCapability] = None


@dataclass(frozen=True)
class DogPostureStatus:
    id: str
    name: DogPostureName
    phase: Literal['running', 'completed', 'commanded_unverified', 'cancelled', 'fault']
    reason: Optional[str]
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class DogAutonomousStatus:
    """Writer dispatch outcome for a requested dog mode switch."""

    id: str
    enabled: bool
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class DogCrawlStatus:
    """Toggle dispatch evidence; body height remains unverified."""

    id: str
    phase: Literal['running', 'completed', 'cancelled', 'fault']
    reason: Optional[str]
    verified: Literal[False]
    reason_code: Optional[str] = None


@dataclass(frozen=True)
class DogCapabilities:
    actions: DogActionCapabilities
    max_duration: float
    max_sequence_actions: int


@dataclass(frozen=True)
class DogStatus:
    phase: DogPhase
    velocity: Velocity
    limits: VelocityLimits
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
    sequence: Optional[DogSequenceStatus]
    stop_revision: Optional[str]
    stop_reason_code: Optional[str]


@dataclass(frozen=True)
class VelocityParameters:
    """Raw velocity parameters.

    Args:
        vx: -1 to 1 m/s. Positive values move the dog forward.
        vy: -0.5 to 0.5 m/s. Positive values move the dog left.
        yaw: -0.3 to 0.3 rad/s. Positive values turn the dog right.
    """

    vx: Annotated[float, VELOCITY_RANGES['vx']] = 0.0
    vy: Annotated[float, VELOCITY_RANGES['vy']] = 0.0
    yaw: Annotated[float, VELOCITY_RANGES['yaw']] = 0.0
    ttl: float = 0.3

    def __post_init__(self) -> None:
        from .._validation import validate_velocity
        validate_velocity(self.vx, self.vy, self.yaw, self.ttl)

