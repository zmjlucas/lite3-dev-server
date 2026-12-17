"""Typed device interfaces for Lite3."""
from pathlib import Path as _Path
from typing import TYPE_CHECKING

from lite3.provenance import BuildInfo, sdk_build_info as _sdk_build_info

from ._logging import configure_logging, flush_logging
from .angles import Angle, Deg, Rad
from .limits import ValueRange
from .api import (
    ArmCachedFeedback, ArmCapabilities, ArmJointValues, ArmPosition, ArmTargets,
    ArmElasticityOperation, ArmFeedbackJoint, ArmGatewayReconnect, ArmHardwareOperation,
    ArmJoint, ArmObservationStatus, ArmOperation,
    ArmReconnectResponse, ArmSample, ArmState, ArmStatus, CameraBackend, CameraHealth, CameraHealthStatus, CameraKind,
    CameraSource, CameraSourceCatalog, ControlMode, ControlStatus, DogActionCapability,
    DogActionName, DogActionStatus, DogAutonomousStatus, DogCrawlStatus, DogCapabilities,
    DogActionCapabilities, DogFeedback, DogPhase, DogPostureName, DogPostureStatus, DogSequenceActionStatus,
    DogSequenceStatus, Posture, DogStatus, Environment, ErrorResponse, EulerAngles, MotionOperation,
    ObservedArmState, PreflightReason, PreflightResult, SpeakerStatus, TargetTransport,
    UnobservedArmState, Velocity, VelocityAxis, VelocityLimit, VelocityLimits, VelocityParameters,
)
from lite3.protocol.verification import ReasonCode
from lite3._compatibility import Compatibility
from lite3.connection import Profile, list_profiles, save_profile, load_profile, SshSetup, ssh_setup, askpass_answer
from lite3.deployment.async_service import Maintenance
from lite3.deployment import Progress, ServiceResult, inspect_payload
from .managed._policy import SequenceStatus
from .managed.robot import Diagnostics, Robot
from ._public_types import (ActionResult, CameraClientError, CleanupError, ExecutionError, VerificationError,
                            CameraFrame, CameraFrameUnavailable, DepthFrame, DevClientError, DevClientTimeout,
                            LeasePolicy, ManagedPhase, PreflightError, SequenceResult)
from .managed.session import Control, ControlBusyError, WaitCancelled
from .settings import ExecutionSettings, Readiness, requirements
from .records.control import ControlCapabilities
from .preflight import check_preflight
from .validation import validate_arm_jog, validate_dog_action, validate_velocity

from .commands import CommandPreview, preview
from .devices import JOINTS

# Recording and sequence implementations also use SDK types. Resolve these
# exports after package initialization, irrespective of module import order.
if TYPE_CHECKING:
    from lite3.sequence import Sequence, Step, RunResult, Runner, export_python
    from lite3.sequence.model import METHODS
    from lite3.recording import Recorder, Recording, Review, TimelineSample, review_steps
else:
    def __getattr__(name: str) -> object:
        if name in {'Sequence', 'Step', 'RunResult', 'Runner', 'export_python'}:
            from lite3 import sequence
            return getattr(sequence, name)
        if name == 'METHODS':
            from lite3.sequence.model import METHODS
            return METHODS
        if name in {'Recorder', 'Recording', 'Review', 'TimelineSample', 'review_steps'}:
            from lite3 import recording
            return getattr(recording, name)
        raise AttributeError(name)

BUILD_INFO = _sdk_build_info(_Path(__file__).resolve().parents[1])
__version__ = BUILD_INFO.version

__all__ = [
    'BUILD_INFO', 'BuildInfo', '__version__', 'Angle', 'Deg',
    'Rad', 'ReasonCode', 'SequenceStatus', 'ExecutionError', 'VerificationError',
    'ValueRange', 'ActionResult', 'ArmCachedFeedback', 'ArmCapabilities', 'ArmJointValues',
    'ArmPosition', 'ArmTargets', 'ArmElasticityOperation', 'ArmFeedbackJoint', 'ArmGatewayReconnect',
    'ArmHardwareOperation', 'ArmJoint', 'ArmObservationStatus', 'ArmOperation', 'ArmReconnectResponse',
    'ArmSample', 'ArmState', 'ArmStatus', 'Robot', 'CameraBackend', 'CameraClientError', 'CameraFrame', 'CameraFrameUnavailable',
    'CameraHealth', 'CameraKind', 'CameraHealthStatus', 'CameraSource', 'CameraSourceCatalog',
    'CleanupError', 'ControlMode', 'ControlStatus', 'DepthFrame', 'DevClientError',
    'DevClientTimeout', 'DogActionCapabilities', 'DogActionCapability', 'DogActionName', 'DogActionStatus',
    'DogAutonomousStatus', 'DogCrawlStatus', 'DogCapabilities', 'DogFeedback', 'DogPhase',
    'DogStatus', 'DogPostureName', 'DogPostureStatus', 'DogSequenceActionStatus', 'DogSequenceStatus',
    'Posture', 'Environment', 'ErrorResponse', 'EulerAngles', 'LeasePolicy',
    'ManagedPhase', 'MotionOperation', 'ObservedArmState', 'PreflightError',
    'PreflightReason', 'PreflightResult', 'SequenceResult',
    'SpeakerStatus', 'TargetTransport', 'UnobservedArmState', 'Velocity', 'VelocityAxis',
    'VelocityLimit', 'VelocityLimits', 'VelocityParameters', 'check_preflight', 'configure_logging',
    'flush_logging', 'validate_arm_jog', 'validate_dog_action',
    'validate_velocity', 'Control', 'ControlBusyError', 'WaitCancelled', 'ExecutionSettings',
    'Readiness', 'ControlCapabilities', 'Profile', 'load_profile', 'list_profiles', 'save_profile',
    'Diagnostics', 'Compatibility', 'Sequence', 'Step', 'Runner', 'RunResult', 'export_python',
    'Recorder', 'Recording', 'Review', 'TimelineSample', 'review_steps', 'CommandPreview', 'preview',
    'inspect_payload', 'Maintenance', 'Progress', 'ServiceResult', 'ssh_setup', 'askpass_answer', 'SshSetup', 'JOINTS', 'METHODS', 'requirements',
]
