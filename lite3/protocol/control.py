"""Control wire records for Lite3."""
from typing import Dict, List, Literal, Optional, TypedDict, Union

from .arm import ArmStatus
from .common import ControlMode, Environment, MotionOperation, TargetTransport
from .dog import DogStatus


class DeploymentApproval(TypedDict):
    pid: int
    expires_at: Optional[float]


class ControlCapabilities(TypedDict):
    dog: bool
    arm: bool
    concurrent_dog_arm: bool


class ControlStatus(TypedDict):
    deployment_reserved: bool
    server_monotonic: float
    mode: ControlMode
    environment: Environment
    estop: bool
    safety_revision: str
    lease_active: bool
    owner: Optional[str]
    capabilities: ControlCapabilities
    dog: DogStatus
    arm: ArmStatus


class PreflightReason(TypedDict):
    code: str
    message: str


class PreflightResult(TypedDict):
    ok: bool
    operation: MotionOperation
    target: TargetTransport
    reasons: List[PreflightReason]
    status: ControlStatus


class AcquireResponse(TypedDict):
    lease: str
    status: ControlStatus
