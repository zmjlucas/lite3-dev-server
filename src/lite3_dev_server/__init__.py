"""Typed Python client and JSON contracts for Lite3 Dev Server."""
from pathlib import Path as _Path

from ._build_info import buildInfo, sdk_build_info as _sdk_build_info
from ._logging import configure_logging, flush_logging
from .angles import angle, deg, rad
from .api import (
    acquireRequest, acquireResponse, armActionRequest, armCachedFeedback, armCapabilities, armJointValues, armPosition, armTargets,
    armCommissioning, armDiagnosticOperation, armFeedbackJoint, armGatewayReconnect, armHardwareOperation,
    armJogRequest, armJoint, armObservationStatus, armOperation, armOperationRequest,
    armReconnectResponse, armSample, armState, armStatus, CAMERA_PROTOCOL_HEADER,
    CAMERA_PROTOCOL_VERSION, cameraBackend, cameraHealth, cameraHealthStatus, cameraKind,
    cameraSource, cameraSourceCatalog, controlMode, controlStatus, dogActionCapability,
    dogActionName, dogActionRequest, dogActionStatus, dogActionStatusRequest, dogAutonomousStatus, dogCapabilities,
    dogActionCapabilities, dogFeedback, dogPhase, dogPostureName, dogPostureStatus, dogSequenceActionStatus,
    dogSequenceStatus, posture, dogStatus, environment, errorResponse, leaseRequest, motionOperation,
    motionRequest, observedArmState, preflightReason, preflightResult, PROTOCOL_HEADER,
    PROTOCOL_VERSION, resetRequest, setSpeedRequest, speedLevel, simulatedArmOperation, stopRequest, targetTransport,
    unobservedArmState, velocity, velocityAxis, velocityLimit, velocityLimits, velocityParameters, velocityRequest, speedLevels,
)
from ._public import (
    actionResult, armAction, armJog, asyncManagedClient, cameraClient, cameraClientError,
    cameraFrame, cameraFrameUnavailable, cameraStream, depthFrame, devClient, devClientError,
    devClientTimeout, dogAction, dogPosture, leasePolicy, managedAction, managedClient,
    managedPhase, motionParameters, preflightError, sequencePolicy, sequenceResult, setSpeed,
    check_preflight, validate_arm_jog, validate_dog_action, validate_speed_level, validate_velocity,
)

BUILD_INFO = _sdk_build_info(_Path(__file__).resolve().parent)
__version__ = BUILD_INFO.version

__all__ = [
    'BUILD_INFO', 'buildInfo', '__version__', 'angle', 'deg', 'rad',
    'acquireRequest', 'acquireResponse', 'actionResult', 'armAction', 'armActionRequest', 'armCachedFeedback',
    'armCapabilities', 'armJointValues', 'armPosition', 'armTargets', 'armCommissioning', 'armDiagnosticOperation', 'armFeedbackJoint',
    'armGatewayReconnect', 'armHardwareOperation', 'armJog', 'armJogRequest', 'armJoint', 'armObservationStatus',
    'armOperation', 'armOperationRequest', 'armReconnectResponse', 'armSample', 'armState',
    'armStatus', 'asyncManagedClient', 'CAMERA_PROTOCOL_HEADER', 'CAMERA_PROTOCOL_VERSION', 'cameraBackend',
    'cameraClient', 'cameraClientError', 'cameraFrame', 'cameraFrameUnavailable', 'cameraHealth', 'cameraKind',
    'cameraHealthStatus', 'cameraSource', 'cameraSourceCatalog', 'cameraStream', 'controlMode',
    'controlStatus', 'depthFrame', 'devClient', 'devClientError', 'devClientTimeout', 'dogAction',
    'dogActionCapabilities', 'dogActionCapability', 'dogActionName', 'dogActionRequest', 'dogActionStatus',
    'dogActionStatusRequest', 'dogAutonomousStatus', 'dogCapabilities', 'dogFeedback', 'dogPhase', 'dogStatus',
    'dogPosture', 'dogPostureName', 'dogPostureStatus', 'dogSequenceActionStatus', 'dogSequenceStatus', 'posture',
    'environment', 'errorResponse', 'leasePolicy', 'leaseRequest', 'managedAction',
    'managedClient', 'managedPhase', 'motionOperation', 'motionParameters', 'motionRequest', 'observedArmState',
    'preflightError', 'preflightReason', 'preflightResult', 'PROTOCOL_HEADER',
    'PROTOCOL_VERSION', 'resetRequest', 'sequencePolicy', 'sequenceResult', 'simulatedArmOperation',
    'setSpeed', 'setSpeedRequest', 'speedLevel', 'stopRequest', 'targetTransport', 'unobservedArmState', 'velocity', 'velocityAxis', 'velocityLimit', 'velocityLimits', 'velocityParameters', 'speedLevels',
    'velocityRequest', 'check_preflight', 'configure_logging', 'flush_logging', 'validate_arm_jog', 'validate_dog_action',
    'validate_speed_level', 'validate_velocity',
]
