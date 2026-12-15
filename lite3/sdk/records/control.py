"""Typed control records used by the SDK."""
from dataclasses import dataclass
from typing import List, Optional

from lite3.protocol.common import (CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION, PROTOCOL_HEADER,
                                   PROTOCOL_VERSION, ControlMode, Environment, MotionOperation, TargetTransport)
from .arm import ArmStatus
from .dog import DogStatus


@dataclass(frozen=True)
class ErrorResponse:
    error: str
    code: Optional[str] = None


@dataclass(frozen=True)
class ControlCapabilities:
    """Configured devices and support for concurrent velocity and arm targets."""

    dog: bool
    arm: bool
    concurrent_dog_arm: bool


@dataclass(frozen=True)
class ControlStatus:
    mode: ControlMode
    environment: Environment
    estop: bool
    safety_revision: str
    lease_active: bool
    owner: Optional[str]
    capabilities: ControlCapabilities
    dog: DogStatus
    arm: ArmStatus
    server_monotonic: float
    deployment_reserved: bool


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

