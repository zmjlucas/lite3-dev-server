"""Typed Python client and JSON contracts for Lite3 Dev Server."""
from pathlib import Path as _Path

from lite3.provenance import BuildInfo, sdk_build_info as _sdk_build_info

from ._logging import configure_logging, flush_logging
from ._defaults import (get_default_completion_frequency, get_default_tolerance,
                        set_default_completion_frequency, set_default_tolerance)
from .angles import Angle, Deg, Rad
from .limits import ValueRange
from .api import (
    AcquireResponse, ArmCachedFeedback, ArmCapabilities, ArmJointValues, ArmPosition, ArmTargets,
    ArmCommissioning, ArmDiagnosticOperation, ArmElasticityOperation, ArmFeedbackJoint, ArmGatewayReconnect, ArmHardwareOperation,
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
from .managed import (Allow, AsyncManagedClient, CANCELLED, FAILED, TIMED_OUT, COMMANDED_UNVERIFIED,
                      COMPLETED, Disallow, FAULT, ManagedClient, SequenceOutcome, SequenceStatus,
                      default_async_startup_hook, default_sync_startup_hook)
from ._public_types import (
    ActionResult, ArmAction, ArmJog, CameraClientError, CleanupError,
    CameraFrame, CameraFrameUnavailable, CameraStream, DepthFrame, DevClientError,
    DevClientTimeout, DogAction, DogPosture, LeasePolicy, ManagedAction,
    ManagedPhase, MotionParameters, PreflightError, SequenceAction, SequencePolicy, SequenceResult, StandStill, Stall,
    SetAdaptiveElasticity, SetAutonomous, SetHolding, ToggleCrawl,
)

from .client import DevClient
from .camera import CameraClient
from .preflight import check_preflight
from .validation import validate_arm_jog, validate_dog_action, validate_velocity

BUILD_INFO = _sdk_build_info(_Path(__file__).resolve().parents[1])
__version__ = BUILD_INFO.version

__all__ = [
    'BUILD_INFO', 'BuildInfo', '__version__', 'Angle', 'Deg', 'Rad', 'Allow', 'Disallow',
    'SequenceOutcome', 'SequenceStatus', 'COMPLETED', 'FAILED', 'TIMED_OUT', 'COMMANDED_UNVERIFIED', 'FAULT', 'CANCELLED',
    'ValueRange',
    'AcquireResponse', 'ActionResult', 'ArmAction', 'ArmCachedFeedback',
    'ArmCapabilities', 'ArmJointValues', 'ArmPosition', 'ArmTargets', 'ArmCommissioning', 'ArmDiagnosticOperation', 'ArmElasticityOperation', 'ArmFeedbackJoint',
    'ArmGatewayReconnect', 'ArmHardwareOperation', 'ArmJog', 'ArmJoint', 'ArmObservationStatus',
    'ArmOperation', 'ArmReconnectResponse', 'ArmSample', 'ArmState',
    'ArmStatus', 'AsyncManagedClient', 'CAMERA_PROTOCOL_HEADER', 'CAMERA_PROTOCOL_VERSION', 'CameraBackend',
    'CameraClient', 'CameraClientError', 'CameraFrame', 'CameraFrameUnavailable', 'CameraHealth', 'CameraKind',
    'CameraHealthStatus', 'CameraSource', 'CameraSourceCatalog', 'CameraStream', 'CleanupError', 'ControlMode',
    'ControlStatus', 'DepthFrame', 'DevClient', 'DevClientError', 'DevClientTimeout', 'DogAction',
    'DogActionCapabilities', 'DogActionCapability', 'DogActionName', 'DogActionStatus',
    'DogAutonomousStatus', 'DogCrawlStatus', 'DogCapabilities', 'DogFeedback', 'DogPhase', 'DogStatus',
    'DogPosture', 'DogPostureName', 'DogPostureStatus', 'DogSequenceActionStatus', 'DogSequenceStatus', 'Posture',
    'Environment', 'ErrorResponse', 'EulerAngles', 'LeasePolicy', 'ManagedAction',
    'ManagedClient', 'ManagedPhase', 'MotionOperation', 'MotionParameters', 'ObservedArmState',
    'PreflightError', 'PreflightReason', 'PreflightResult', 'PROTOCOL_HEADER',
    'PROTOCOL_VERSION', 'SequenceAction', 'SequencePolicy', 'SequenceResult', 'SpeakerStatus', 'StandStill', 'Stall',
    'SetAdaptiveElasticity', 'SetAutonomous', 'SetHolding', 'ToggleCrawl',
    'TargetTransport', 'UnobservedArmState', 'Velocity', 'VelocityAxis', 'VelocityLimit', 'VelocityLimits', 'VelocityParameters',
    'check_preflight', 'configure_logging', 'default_async_startup_hook', 'default_sync_startup_hook',
    'flush_logging', 'get_default_completion_frequency',
    'get_default_tolerance', 'set_default_completion_frequency', 'set_default_tolerance',
    'validate_arm_jog', 'validate_dog_action',
    'validate_velocity',
]
