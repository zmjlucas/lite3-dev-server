"""Typed Python client and JSON contracts for Lite3 Dev Server."""
from pathlib import Path as _Path

from ._build_info import BuildInfo, sdk_build_info as _sdk_build_info
from ._logging import configure_logging, flush_logging
from .angles import Angle, Deg, Rad
from .api import (
    AcquireRequest, AcquireResponse, ArmActionRequest, ArmCachedFeedback, ArmCapabilities, ArmJointValues, ArmPosition, ArmTargets,
    ArmCommissioning, ArmDiagnosticOperation, ArmFeedbackJoint, ArmGatewayReconnect, ArmHardwareOperation,
    ArmJogRequest, ArmJoint, ArmObservationStatus, ArmOperation, ArmOperationRequest,
    ArmReconnectResponse, ArmSample, ArmState, ArmStatus, CAMERA_PROTOCOL_HEADER,
    CAMERA_PROTOCOL_VERSION, CameraBackend, CameraHealth, CameraHealthStatus, CameraKind,
    CameraSource, CameraSourceCatalog, ControlMode, ControlStatus, DogActionCapability,
    DogActionName, DogActionRequest, DogActionStatus, DogActionStatusRequest, DogAutonomousStatus, DogCapabilities,
    DogActionCapabilities, DogFeedback, DogPhase, DogPostureName, DogPostureStatus, DogSequenceActionStatus,
    DogSequenceStatus, Posture, DogStatus, Environment, ErrorResponse, LeaseRequest, MotionOperation,
    MotionRequest, ObservedArmState, PreflightReason, PreflightResult, PROTOCOL_HEADER,
    PROTOCOL_VERSION, ResetRequest, SetSpeedRequest, SpeedLevel, SimulatedArmOperation, StopRequest, TargetTransport,
    UnobservedArmState, Velocity, VelocityAxis, VelocityLimit, VelocityLimits, VelocityParameters, VelocityRequest, SpeedLevels,
)
from ._public import (
    ActionResult, ArmAction, ArmJog, AsyncManagedClient, CameraClient, CameraClientError,
    CameraFrame, CameraFrameUnavailable, CameraStream, DepthFrame, DevClient, DevClientError,
    DevClientTimeout, DogAction, DogPosture, LeasePolicy, ManagedAction, ManagedClient,
    ManagedPhase, MotionParameters, PreflightError, SequencePolicy, SequenceResult, SetSpeed,
    check_preflight, validate_arm_jog, validate_dog_action, validate_speed_level, validate_velocity,
)

BUILD_INFO = _sdk_build_info(_Path(__file__).resolve().parent)
__version__ = BUILD_INFO.version

__all__ = [
    'BUILD_INFO', 'BuildInfo', '__version__', 'Angle', 'Deg', 'Rad',
    'AcquireRequest', 'AcquireResponse', 'ActionResult', 'ArmAction', 'ArmActionRequest', 'ArmCachedFeedback',
    'ArmCapabilities', 'ArmJointValues', 'ArmPosition', 'ArmTargets', 'ArmCommissioning', 'ArmDiagnosticOperation', 'ArmFeedbackJoint',
    'ArmGatewayReconnect', 'ArmHardwareOperation', 'ArmJog', 'ArmJogRequest', 'ArmJoint', 'ArmObservationStatus',
    'ArmOperation', 'ArmOperationRequest', 'ArmReconnectResponse', 'ArmSample', 'ArmState',
    'ArmStatus', 'AsyncManagedClient', 'CAMERA_PROTOCOL_HEADER', 'CAMERA_PROTOCOL_VERSION', 'CameraBackend',
    'CameraClient', 'CameraClientError', 'CameraFrame', 'CameraFrameUnavailable', 'CameraHealth', 'CameraKind',
    'CameraHealthStatus', 'CameraSource', 'CameraSourceCatalog', 'CameraStream', 'ControlMode',
    'ControlStatus', 'DepthFrame', 'DevClient', 'DevClientError', 'DevClientTimeout', 'DogAction',
    'DogActionCapabilities', 'DogActionCapability', 'DogActionName', 'DogActionRequest', 'DogActionStatus',
    'DogActionStatusRequest', 'DogAutonomousStatus', 'DogCapabilities', 'DogFeedback', 'DogPhase', 'DogStatus',
    'DogPosture', 'DogPostureName', 'DogPostureStatus', 'DogSequenceActionStatus', 'DogSequenceStatus', 'Posture',
    'Environment', 'ErrorResponse', 'LeasePolicy', 'LeaseRequest', 'ManagedAction',
    'ManagedClient', 'ManagedPhase', 'MotionOperation', 'MotionParameters', 'MotionRequest', 'ObservedArmState',
    'PreflightError', 'PreflightReason', 'PreflightResult', 'PROTOCOL_HEADER',
    'PROTOCOL_VERSION', 'ResetRequest', 'SequencePolicy', 'SequenceResult', 'SimulatedArmOperation',
    'SetSpeed', 'SetSpeedRequest', 'SpeedLevel', 'StopRequest', 'TargetTransport', 'UnobservedArmState', 'Velocity', 'VelocityAxis', 'VelocityLimit', 'VelocityLimits', 'VelocityParameters', 'SpeedLevels',
    'VelocityRequest', 'check_preflight', 'configure_logging', 'flush_logging', 'validate_arm_jog', 'validate_dog_action',
    'validate_speed_level', 'validate_velocity',
]
