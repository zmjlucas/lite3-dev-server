"""Classify HTTP transport failures and report actionable diagnostics."""
import errno
from http.client import IncompleteRead
import logging
import socket
import ssl
from typing import Mapping, Optional, Union, cast
from urllib.error import HTTPError, URLError

from lite3.protocol.verification import Decision, ReasonCode, decide, feedback_missing, reason_code
from lite3.protocol.wire import (ArmHardwareOperation, ArmOperation, ControlStatus, DogActionStatus,
                                 DogCrawlStatus, DogPostureStatus)
from ._logging import safe_log
from ._records import _JOINT_FROM_WIRE


_LOGGER = logging.getLogger('lite3.sdk.diagnostics')
_NETWORK_ERRNOS = frozenset(
    value for value in (
        getattr(errno, name, None) for name in (
            'ECONNREFUSED', 'ECONNRESET', 'ECONNABORTED', 'ETIMEDOUT',
            'EHOSTUNREACH', 'EHOSTDOWN', 'ENETUNREACH', 'ENETDOWN', 'EPIPE',
        )
    ) if value is not None
)


def report_decision(label: str, decision: Decision, phase: str, cause: Optional[ReasonCode],
                    reason: Optional[str], operation: Optional[ArmOperation] = None,
                    status: Optional[ControlStatus] = None, remaining: int = 0) -> None:
    """Emit a single message with the available evidence when a step finishes."""
    details = []
    if operation is not None and operation.get('kind') == 'hardware_targets':
        arm = cast(ArmHardwareOperation, operation)
        if (phase == 'completed' and not arm['writes'] and arm['requested_targets']
                and not arm['observed_moving']):
            safe_log(_LOGGER, logging.INFO, 'Arm action skipped: requested targets are within tolerance.')
            return
        if arm.get('initial_feedback_unavailable'):
            details.append('Starting position unavailable.')
            if arm['writes']:
                details.append('Sent the full direct target.')
        if arm['observed_moving'] and phase in ('completed', 'failed'):
            details.append('The controller still reported movement at the deadline.')
        target, measured, tolerance = arm['target_position_deg'], arm['observed_position_deg'], arm['tolerance_deg']
        if cause == ReasonCode.COMMAND_CONSTRUCTION_FAILED and arm.get('joint') and measured:
            joint = arm['joint']
            reason = '{} target {:g}° exceeds the command limit'.format(
                _JOINT_FROM_WIRE[joint], measured[joint] + arm['delta_deg'])
        if cause == ReasonCode.TARGET_OUTSIDE_TOLERANCE and target and measured:
            for joint, value in target.items():
                if abs(value - measured[joint]) > tolerance:
                    details.append('{} target {:g}°, measured {:g}°, tolerance {:g}°.'.format(
                        _JOINT_FROM_WIRE[joint], value, measured[joint], tolerance))
    if cause == ReasonCode.DOG_UNBALANCED:
        details.append('Dog lost balance.')
    elif cause == ReasonCode.FEEDBACK_UNAVAILABLE and status is not None and operation is None:
        feedback = status['dog']['feedback']
        if not reason:
            details.append('Dog feedback unavailable.')
        age = feedback.get('age_s')
        if age is not None:
            details.append('Sample age {:.2f} s.'.format(age))
    if not details or cause not in (None, ReasonCode.TARGET_OUTSIDE_TOLERANCE, ReasonCode.DOG_UNBALANCED):
        if reason and (cause is None or reason != cause.value):
            details.append(reason.rstrip('.') + '.')
        elif cause:
            details.append(cause.value.replace('_', ' ').capitalize() + '.')
    if decision in (Decision.EXECUTION_FAILED, Decision.VERIFICATION_FAILED):
        level = logging.ERROR
        details.append('Execution stopped.')
        if remaining:
            details.append('The next step was not sent.' if remaining == 1 else
                           'The next {} steps were not sent.'.format(remaining))
    elif decision == Decision.WARN or (decision == Decision.PROCEED and operation is not None and
                                       (operation.get('initial_feedback_unavailable') or
                                        operation.get('observed_moving'))):
        level = logging.WARNING
        details.append('Continuing with strict=False.' if decision == Decision.WARN else 'Continuing.')
    elif phase == 'commanded_unverified' or decision == Decision.CANCELLED:
        level = logging.DEBUG
    else:
        return
    safe_log(_LOGGER, level, '%s %s', label, ' '.join(details))


class DirectDiagnostics:
    """Report the outcome of a direct request once across repeated status reads."""

    def __init__(self) -> None:
        self._arm_id: Optional[str] = None
        self._dog_id: Optional[str] = None
        self._route = ''
        self._strict = True
        self._warned = False

    def arm_result(self, operation: ArmOperation) -> None:
        if (operation['phase'] in ('preflight', 'moving', 'stopping')
                or operation['operation_id'] == self._arm_id):
            return
        self._arm_id = operation['operation_id']
        phase = operation['phase']
        cause = reason_code(phase, cast(Optional[str], operation.get('reason_code')))
        decision = decide(phase, cause, operation.get('strict') is not False)
        label = ('SetAdaptiveElasticity' if operation.get('kind') == 'adaptive_elasticity'
                 else 'ArmJog' if operation.get('joint') else 'ArmAction')
        report_decision(label, decision, phase, cause, operation['reason'], operation)

    def dog_request(self, route: str, status: ControlStatus, strict: bool) -> None:
        self._route, self._strict = route, strict
        dog = status['dog']
        action = (dog['action'] if route == 'dog/action' else dog.get('crawl_action')
                  if route == 'dog/toggle-crawl' else dog.get('posture_action'))
        self._dog_id = action['id'] if action and route != 'dog/velocity' else None
        self._warned = not strict and feedback_missing(dog['feedback'])
        if self._warned:
            report_decision(route, Decision.WARN, 'completed', ReasonCode.FEEDBACK_UNAVAILABLE,
                            'Request accepted without fresh posture', status=status)

    def observe(self, status: ControlStatus) -> None:
        if not self._route:
            return
        dog = status['dog']
        if self._route == 'dog/velocity':
            if not status['lease_active']:
                cause = dog.get('stop_reason_code')
                if cause in ('dog_unbalanced', 'feedback_unavailable', 'incomplete_command', 'transport_error'):
                    report_decision(self._route, Decision.EXECUTION_FAILED, 'fault', ReasonCode(cause),
                                    'Velocity stopped', status=status)
                self._route = ''
            return
        action = (dog['action'] if self._route == 'dog/action' else dog.get('crawl_action')
                  if self._route == 'dog/toggle-crawl' else dog.get('posture_action'))
        if action is not None:
            self.dog_result(action, status)

    def dog_result(self, action: Union[DogActionStatus, DogPostureStatus, DogCrawlStatus],
                   status: Optional[ControlStatus] = None) -> None:
        if self._dog_id != action['id'] or action['phase'] == 'running':
            return
        self._dog_id = None
        phase = action['phase']
        cause = reason_code(phase, action.get('reason_code'))
        decision = decide(phase, cause, self._strict)
        if not self._warned or decision != Decision.WARN:
            report_decision(self._route, decision, phase, cause, action['reason'], status=status)
        self._route = ''


def _connection_failure(error: BaseException) -> bool:
    """Only diagnose failures that provide evidence of a network problem."""
    if isinstance(error, HTTPError):
        return False
    if isinstance(error, URLError):
        reason = error.reason
        return _connection_failure(reason) if isinstance(reason, BaseException) else False
    if isinstance(error, ssl.SSLError):
        return False
    if isinstance(error, (ConnectionError, TimeoutError, socket.gaierror, IncompleteRead)):
        return True
    return isinstance(error, OSError) and error.errno in _NETWORK_ERRNOS


def diagnose_http_error(origin: Optional[str], error: BaseException) -> None:
    """Log a conditional connection hint while leaving the original error intact."""
    if not _connection_failure(error):
        return
    target = ' to ' + origin if origin else ''
    safe_log(
        _LOGGER, logging.WARNING,
        'HTTP connection%s failed.\n\n'
        'Possible Solution: check the server address, network route, and server availability.\n\n'
        'If you are using a USB connection for Hotspot Wi-fi, use the following command '
        'to open a SSH tunnel:\n\n'
        '  lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
        '--existing-only --url-only --local-port 18080\n\n'
        'Use http://127.0.0.1:18080 as the client URL while the tunnel is running.',
        target,
    )
