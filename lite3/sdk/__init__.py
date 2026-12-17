"""Typed device interfaces for Lite3."""
from pathlib import Path as _Path

from lite3.provenance import BuildInfo, sdk_build_info as _sdk_build_info

from ._logging import configure_logging, flush_logging
from .angles import Angle, Deg, Rad
from .limits import ValueRange
from .api import (
    ArmCachedFeedback, ArmCapabilities, ArmJointValues, ArmPosition, ArmTargets,
    ArmElasticityOperation, ArmFeedbackJoint, ArmGatewayReconnect, ArmHardwareOperation,
    ArmJoint, ArmObservationStatus, ArmOperation,
    ArmReconnectResponse, ArmSample, ArmState, ArmStatus, CAMERA_PROTOCOL_HEADER,
    CAMERA_PROTOCOL_VERSION, CameraBackend, CameraHealth, CameraHealthStatus, CameraKind,
    CameraSource, CameraSourceCatalog, ControlMode, ControlStatus, DogActionCapability,
    DogActionName, DogActionStatus, DogAutonomousStatus, DogCrawlStatus, DogCapabilities,
    DogActionCapabilities, DogFeedback, DogPhase, DogPostureName, DogPostureStatus, DogSequenceActionStatus,
    DogSequenceStatus, Posture, DogStatus, Environment, ErrorResponse, EulerAngles, MotionOperation,
    ObservedArmState, PreflightReason, PreflightResult, PROTOCOL_HEADER,
    PROTOCOL_VERSION, SpeakerStatus, TargetTransport,
    UnobservedArmState, Velocity, VelocityAxis, VelocityLimit, VelocityLimits, VelocityParameters,
)
from .managed import (AsyncManagedClient, ManagedClient, ReasonCode, SequenceStatus,
                      default_async_startup_hook, default_sync_startup_hook)
from ._public_types import (ActionResult, CameraClientError, CleanupError, ExecutionError, VerificationError,
                            CameraFrame, CameraFrameUnavailable, DepthFrame, DevClientError, DevClientTimeout,
                            LeasePolicy, ManagedPhase, PreflightError, SequenceResult)
from .managed.session import Control, AsyncControl, WaitCancelled
from .settings import ExecutionSettings, Readiness
from .records.control import ControlCapabilities
from .preflight import check_preflight
from .validation import validate_arm_jog, validate_dog_action, validate_velocity

BUILD_INFO = _sdk_build_info(_Path(__file__).resolve().parents[1])
__version__ = BUILD_INFO.version

__all__ = [
    'BUILD_INFO', 'BuildInfo', '__version__', 'Angle', 'Deg',
    'Rad', 'ReasonCode', 'SequenceStatus', 'ExecutionError', 'VerificationError',
    'ValueRange', 'ActionResult', 'ArmCachedFeedback', 'ArmCapabilities', 'ArmJointValues',
    'ArmPosition', 'ArmTargets', 'ArmElasticityOperation', 'ArmFeedbackJoint', 'ArmGatewayReconnect',
    'ArmHardwareOperation', 'ArmJoint', 'ArmObservationStatus', 'ArmOperation', 'ArmReconnectResponse',
    'ArmSample', 'ArmState', 'ArmStatus', 'AsyncManagedClient', 'CAMERA_PROTOCOL_HEADER',
    'CAMERA_PROTOCOL_VERSION', 'CameraBackend', 'CameraClientError', 'CameraFrame', 'CameraFrameUnavailable',
    'CameraHealth', 'CameraKind', 'CameraHealthStatus', 'CameraSource', 'CameraSourceCatalog',
    'CleanupError', 'ControlMode', 'ControlStatus', 'DepthFrame', 'DevClientError',
    'DevClientTimeout', 'DogActionCapabilities', 'DogActionCapability', 'DogActionName', 'DogActionStatus',
    'DogAutonomousStatus', 'DogCrawlStatus', 'DogCapabilities', 'DogFeedback', 'DogPhase',
    'DogStatus', 'DogPostureName', 'DogPostureStatus', 'DogSequenceActionStatus', 'DogSequenceStatus',
    'Posture', 'Environment', 'ErrorResponse', 'EulerAngles', 'LeasePolicy',
    'ManagedClient', 'ManagedPhase', 'MotionOperation', 'ObservedArmState', 'PreflightError',
    'PreflightReason', 'PreflightResult', 'PROTOCOL_HEADER', 'PROTOCOL_VERSION', 'SequenceResult',
    'SpeakerStatus', 'TargetTransport', 'UnobservedArmState', 'Velocity', 'VelocityAxis',
    'VelocityLimit', 'VelocityLimits', 'VelocityParameters', 'check_preflight', 'configure_logging',
    'default_async_startup_hook', 'default_sync_startup_hook', 'flush_logging', 'validate_arm_jog', 'validate_dog_action',
    'validate_velocity', 'Control', 'AsyncControl', 'WaitCancelled', 'ExecutionSettings',
    'Readiness', 'ControlCapabilities',
]
