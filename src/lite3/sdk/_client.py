"""Small synchronous Lite3 Dev Server SDK (Python 3.8+, standard library only).

Control reads retry transport failures. Commands do not retry or acquire ownership
automatically. Explicit operation waits can renew an existing lease. Velocity TTL
is independent of that lease heartbeat.
"""
from http.client import HTTPException, HTTPMessage, IncompleteRead
import json
import logging
import math
import threading
import time
from types import TracebackType
from typing import IO, Callable, Dict, List, Literal, Mapping, Optional, Sequence, Tuple, Type, TypeVar, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from lite3._compatibility import check_compatibility
from . import _records
from ._diagnostics import DirectDiagnostics, diagnose_http_error, report_decision
from lite3.protocol.verification import Decision, reason_code
from ._logging import safe_log
from ._transport import DeadlineHttpHandler, DeadlineHttpsHandler
from .angles import Angle
from ._defaults import get_default_completion_frequency, get_default_strict, get_default_tolerance
from lite3.protocol.wire import (
    AcquireRequest, AcquireResponse, ArmJoint, ArmReconnectResponse, ArmState,
    ArmOperation, ArmOperationRequest,
    ControlStatus, DogActionName, DogActionStatus, DogActionStatusRequest, LeaseRequest,
    MotionOperation, PreflightResult, PROTOCOL_HEADER, PROTOCOL_VERSION, ResetRequest,
    SpeakerStatus, StopRequest, TargetTransport,
)
from ._preflight import check_preflight
from ._validation import _validate_parameters, validate_dog_action


_Response = TypeVar('_Response')
_LOGGER = logging.getLogger('lite3.sdk.http')
_CONTROL_READS = frozenset(('status', 'speaker/status', 'dog/action/status', 'arm/operation', 'arm/state'))


class _WaitDeadlineExpired(TimeoutError):
    """Internal transport deadline; the waiter attaches its trusted snapshot."""


class DevClientError(RuntimeError):
    """The server rejected a request, or its response could not be trusted."""

    status: Optional[int]
    code: Optional[str]

    def __init__(self, message: str, status: Optional[int] = None,
                 code: Optional[str] = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class PreflightError(DevClientError):
    """Local blockers prevented a guarded request; inspect ``result['reasons']``."""

    def __init__(self, result: PreflightResult) -> None:
        super().__init__('Preflight blocked: ' + '; '.join(reason['message'] for reason in result['reasons']))
        self.result = result


class DevClientTimeout(DevClientError, TimeoutError):
    """An explicit wait expired; operation holds its last received snapshot."""

    def __init__(self, operation_id: str, operation: Optional[ArmOperation]) -> None:
        super().__init__('Timed out waiting for arm operation ' + operation_id)
        self.operation_id = operation_id
        self.operation = operation


def _positive_seconds(name: str, value: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value) and value > 0:
                return float(value)
        except OverflowError:
            pass
    raise ValueError(name + ' must be finite and greater than zero')


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: IO[bytes], code: int, msg: str,
                         headers: HTTPMessage, newurl: str) -> None:
        # Send robot commands only to the configured service.
        return None


def _check_protocol(versions: Optional[Sequence[str]]) -> None:
    if versions is None or len(versions) != 1 or versions[0].strip(' \t') != PROTOCOL_VERSION:
        raise DevClientError('Missing, unsupported or ambiguous Lite3 Dev protocol version', code='incompatible_version')


def _parse_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Non-finite JSON number')
    return number


def _unique_json_object(pairs: List[Tuple[str, object]]) -> Dict[str, object]:
    fields: Dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError('Duplicate JSON field')
        fields[key] = value
    return fields


class DevClient:
    """Explicit API calls; context exit releases an acquired lease.

    Stops, resets, observed terminal dog actions and failed control requests forget
    ownership for their own session. Action-ID lookups leave ownership unchanged.
    Reacquire and explicitly prepare the dog again before further motion. A
    successful response is software state, never proof of physical robot state.
    Motion calls are serialized; reads, heartbeats and stops can run concurrently.
    Replies from an earlier ownership session cannot change the current session.
    """

    MAX_RESPONSE = 65536

    def __init__(self, url: str, timeout: float = 2.0, *,
                 target: Optional[TargetTransport] = None, read_retries: int = 1) -> None:
        parsed = urlsplit(url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                parsed.query or parsed.fragment or parsed.path not in ('', '/')):
            raise ValueError('url must be an HTTP(S) server origin without credentials, query or path')
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or
                not math.isfinite(timeout) or not 0 < timeout <= 10):
            raise ValueError('timeout must be finite, positive and at most 10 seconds')
        if target is not None and target != 'hardware':
            raise ValueError('target must be hardware')
        if type(read_retries) is not int or read_retries < 0:
            raise ValueError('read_retries must be a non-negative integer')
        self.url = url.rstrip('/')
        self.timeout = float(timeout)
        self.read_retries = read_retries
        self._target = target
        self._lease: Optional[str] = None
        self._dog_action_id: Optional[str] = None
        self._arm_operation_id: Optional[str] = None
        self._diagnostics = DirectDiagnostics()
        self._sequence = 0
        self._epoch = 0
        self._acquiring = False
        self._lock = threading.RLock()
        self._motion_lock = threading.Lock()
        # Connect directly to the configured LAN service.
        self._opener = build_opener(ProxyHandler({}), _NoRedirect(),
                                   DeadlineHttpHandler(), DeadlineHttpsHandler())

    @property
    def target(self) -> Optional[TargetTransport]:
        """Explicit motion transport, or None for the original request lifecycle."""
        return self._target

    @property
    def lease(self) -> Optional[str]:
        """Current private lease capability, or None; do not log this value."""
        with self._lock:
            return self._lease

    def _forget_locked(self) -> int:
        self._lease = None
        self._dog_action_id = None
        self._arm_operation_id = None
        self._acquiring = False
        self._epoch += 1
        return self._epoch

    def _forget(self, epoch: int) -> None:
        with self._lock:
            if epoch == self._epoch:
                self._forget_locked()

    def _observe_status(self, result: ControlStatus, epoch: int,
                        lease: Optional[str]) -> None:
        action = result['dog']['action']
        terminal = action is not None and action['phase'] in ('completed', 'cancelled', 'fault', 'timed_out')
        if lease is not None:
            with self._lock:
                if epoch == self._epoch:
                    self._diagnostics.observe(result)
                    if self._arm_operation_id is not None:
                        arm = result['arm']
                        for item in (arm.get('hardware_operation'), arm.get('elasticity_operation')):
                            if item and item['operation_id'] == self._arm_operation_id:
                                self._diagnostics.arm_result(item)
                owns_action = (action is not None and self._dog_action_id is not None
                               and action['id'] == self._dog_action_id)
                ended = terminal and (not result['lease_active'] or owns_action)
                inactive = self._target is not None and not result['lease_active']
                if epoch == self._epoch and self._lease == lease and (ended or inactive):
                    self._forget_locked()

    def _request(self, action: str, validate: Callable[[object], _Response],
                 body: Optional[Mapping[str, object]] = None, epoch: Optional[int] = None,
                 timeout: Optional[float] = None, deadline: Optional[float] = None,
                 *, forget_on_error: bool = True, check_version: bool = False,
                 bounded: bool = False, retry_budget: Optional[Callable[[], float]] = None) -> _Response:
        with self._lock:
            if epoch is None:
                epoch = self._epoch
        retries = self.read_retries if action in _CONTROL_READS else 0
        for attempt in range(retries + 1):
            attempt_timeout = self.timeout if timeout is None else timeout
            if attempt and retry_budget is not None:
                attempt_timeout = min(attempt_timeout, retry_budget())
            attempt_deadline = deadline
            if bounded:
                attempt_deadline = time.monotonic() + attempt_timeout
                if deadline is not None:
                    attempt_deadline = min(attempt_deadline, deadline)
            try:
                return self._request_once(action, validate, body, attempt_timeout, attempt_deadline,
                                          check_version=check_version, report_error=attempt == retries)
            except _WaitDeadlineExpired:
                if attempt == retries or (deadline is not None and time.monotonic() >= deadline):
                    raise
            except DevClientError as error:
                if error.status is None and error.code == 'transport_error' and attempt < retries:
                    continue
                if forget_on_error:
                    self._forget(epoch)
                raise
        raise AssertionError('Request retry loop ended without a result')

    def _request_once(self, action: str, validate: Callable[[object], _Response],
                      body: Optional[Mapping[str, object]], timeout: float, deadline: Optional[float], *,
                      check_version: bool, report_error: bool) -> _Response:
        # Never hold the ownership mutex during network I/O: even an arm read
        # within its timeout can outlast the server's control lease.
        try:
            body = _records.request_body(action, body)
            safe_log(_LOGGER, logging.DEBUG, 'Control request %s /api/%s', 'POST' if body is not None else 'GET', action)
            headers = {'Accept': 'application/json'}
            data = None
            if body is not None:
                data = json.dumps(body, allow_nan=False).encode('utf-8')
                headers['Content-Type'] = 'application/json'
            request = Request(self.url + '/api/' + action, data=data, headers=headers)
            request_timeout = timeout
            if deadline is not None:
                remaining_s = deadline - time.monotonic()
                if remaining_s <= 0:
                    raise _WaitDeadlineExpired()
                request_timeout = min(request_timeout, remaining_s)
                setattr(request, '_lite3_deadline', deadline)
            with self._opener.open(request, timeout=request_timeout) as response:
                if check_version:
                    try:
                        warning = check_compatibility(response.headers)
                    except ValueError as error:
                        raise DevClientError(str(error), code='incompatible_version') from error
                    if warning:
                        safe_log(_LOGGER, logging.WARNING, '%s', warning)
                else:
                    _check_protocol(response.headers.get_all(PROTOCOL_HEADER))
                raw = response.read(self.MAX_RESPONSE + 1)
                remaining = getattr(response, 'length', None)
                if isinstance(remaining, int) and remaining > 0 and len(raw) <= self.MAX_RESPONSE:
                    raise IncompleteRead(raw, remaining)
            result = validate(self._decode_response(raw))
            safe_log(_LOGGER, logging.DEBUG, 'Control request /api/%s completed', action)
            return result
        except HTTPError as error:
            safe_log(_LOGGER, logging.DEBUG, 'Control request /api/%s rejected with HTTP %s', action, error.code)
            message = 'Control request rejected (HTTP {})'.format(error.code)
            code = None
            try:
                if check_version:
                    try:
                        warning = check_compatibility(error.headers if error.headers is not None else HTTPMessage())
                    except ValueError as version_error:
                        raise DevClientError(str(version_error), code='incompatible_version') from version_error
                    if warning:
                        safe_log(_LOGGER, logging.WARNING, '%s', warning)
                else:
                    _check_protocol(error.headers.get_all(PROTOCOL_HEADER) if error.headers is not None else None)
                raw = error.read(self.MAX_RESPONSE + 1)
                envelope = _records.error_response(self._decode_response(raw))
                message = envelope['error']
                code = envelope.get('code') or None
            except DevClientError as protocol_error:
                message = str(protocol_error)
                code = protocol_error.code
            except (ValueError, OSError, HTTPException, RecursionError):
                pass
            finally:
                error.close()
            raise DevClientError(message, error.code, code) from None
        except (URLError, OSError, HTTPException, ValueError, RecursionError, DevClientError) as error:
            if deadline is not None and isinstance(error, OSError) and time.monotonic() >= deadline:
                if report_error:
                    diagnose_http_error(self.url, error)
                raise _WaitDeadlineExpired() from None
            if isinstance(error, DevClientError):
                raise
            if report_error:
                diagnose_http_error(self.url, error)
            code = 'transport_error' if isinstance(error, (URLError, OSError, HTTPException)) else None
            raise DevClientError('Control request failed: ' + str(error), code=code) from None

    def _decode_response(self, raw: bytes) -> object:
        if len(raw) > self.MAX_RESPONSE:
            raise ValueError('Server response is too large')
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_json_object,
                          parse_constant=_parse_json_float,
                          parse_float=_parse_json_float)

    def _owned(self, action: str, values: Optional[Mapping[str, object]] = None,
               motion: bool = False, *, deadline: Optional[float] = None) -> ControlStatus:
        with self._lock:
            if self._lease is None:
                raise DevClientError('Acquire control explicitly before this operation')
            epoch = self._epoch
        if motion:
            try:
                _validate_parameters(cast(MotionOperation, action), values or {})
            except ValueError as error:
                raise DevClientError(str(error)) from None
            with self._motion_lock:
                return self._owned_request(action, values, epoch, motion=True, deadline=deadline)
        return self._owned_request(action, values, epoch, deadline=deadline)

    def _owned_request(self, action: str, values: Optional[Mapping[str, object]],
                       epoch: int, motion: bool = False, *, deadline: Optional[float] = None) -> ControlStatus:
        with self._lock:
            if epoch != self._epoch or self._lease is None:
                raise DevClientError('Control operation was superseded by a session change')
            lease = self._lease
        strict = get_default_strict()
        if motion and (self._target is not None or action in ('dog/action', 'dog/toggle-crawl')):
            status = self._request('status', _records.control_status, epoch=epoch, deadline=deadline)
            if self._target is None:
                try:
                    _validate_parameters(cast(MotionOperation, action), values or {}, status)
                except ValueError as error:
                    raise DevClientError(str(error)) from None
                decision = None
            else:
                decision = check_preflight(status, cast(MotionOperation, action), self._target,
                                           owns_lease=True, strict=strict, parameters=values or {})
            with self._lock:
                if epoch != self._epoch or self._lease != lease:
                    raise DevClientError('Control operation was superseded by a session change')
                self._observe_status(status, epoch, lease)
            if decision is not None and not decision['ok']:
                blocked = PreflightError(decision)
                report_decision(action, Decision.EXECUTION_FAILED, 'fault',
                                reason_code('fault', decision['reasons'][0]['code']), str(blocked), status=status)
                raise blocked
        with self._lock:
            if epoch != self._epoch or self._lease != lease:
                raise DevClientError('Control operation was superseded by a session change')
            sequence = self._sequence + 1 if motion else None
            try:
                body = _records.owned_request_body(action, values or {}, lease, sequence, strict=strict)
            except (TypeError, ValueError) as error:
                raise DevClientError(str(error)) from None
            if sequence is not None:
                self._sequence = sequence
        try:
            result = self._request(action, _records.control_status, body, epoch, deadline=deadline)
        except DevClientError as error:
            if motion:
                report_decision(action, Decision.EXECUTION_FAILED, 'fault', reason_code('fault', error.code), str(error))
            raise
        with self._lock:
            if epoch != self._epoch:
                raise DevClientError('Control operation was superseded by a session change')
            if motion and action.startswith('dog/'):
                self._diagnostics.dog_request(action, result, strict)
            if action == 'dog/action':
                dog_action = result['dog']['action']
                if dog_action is not None:
                    self._dog_action_id = dog_action['id']
            if action in ('arm/action', 'arm/jog', 'arm/adaptive-elasticity'):
                operation: Optional[ArmOperation] = (result['arm'].get('elasticity_operation')
                    if action == 'arm/adaptive-elasticity' else result['arm'].get('hardware_operation'))
                if operation is not None:
                    self._arm_operation_id = operation['operation_id']
            self._observe_status(result, epoch, lease)
        return result

    def status(self, *, deadline: Optional[float] = None) -> ControlStatus:
        with self._lock:
            epoch = self._epoch
            lease = self._lease
        result = self._request('status', _records.control_status, epoch=epoch, deadline=deadline)
        self._observe_status(result, epoch, lease)
        return result

    def set_speaker(self, enabled: bool) -> None:
        """Send an on/off command; physical state remains unverified."""
        if type(enabled) is not bool:
            raise ValueError('enabled must be a boolean')
        self._request('speaker/set', _records.speaker_sent, {'enabled': enabled}, forget_on_error=False)

    def query_speaker(self) -> None:
        """Request a state upload; read it later with speaker_status()."""
        self._request('speaker/query', _records.speaker_sent, {}, forget_on_error=False)

    def speaker_status(self) -> SpeakerStatus:
        """Read the last observed speaker reply and its age."""
        return self._request('speaker/status', _records.speaker_status, forget_on_error=False)

    def preflight(self, operation: MotionOperation, *, status: Optional[ControlStatus] = None,
                  parameters: Optional[Mapping[str, object]] = None) -> PreflightResult:
        """Inspect readiness without POSTs; supplied snapshots avoid network I/O.

        An explicit constructor target is required. Automatic motion checks always
        fetch a fresh status even after a successful manual preflight.
        """
        if self._target is None:
            raise ValueError('Select a target when constructing DevClient to use preflight')
        strict = get_default_strict()
        with self._lock:
            epoch, lease = self._epoch, self._lease
        if status is None:
            status = self._request('status', _records.control_status, epoch=epoch)
            self._observe_status(status, epoch, lease)
        with self._lock:
            owns_lease = lease is not None and self._lease == lease and self._epoch == epoch
            acquisition_busy = self._lease is not None or self._acquiring
        decision = check_preflight(status, operation, self._target,
                                   owns_lease=owns_lease if operation != 'acquire' else False, strict=strict,
                                   parameters=parameters)
        if operation == 'acquire' and acquisition_busy:
            if not any(reason['code'] == 'lease_busy' for reason in decision['reasons']):
                decision['reasons'].append({'code': 'lease_busy',
                                           'message': 'Release the current or pending acquisition before acquiring again'})
            decision['ok'] = False
        return decision

    def acquire(self, owner: str = 'python-sdk', *, deadline: Optional[float] = None) -> AcquireResponse:
        with self._lock:
            if self._lease is not None or self._acquiring:
                raise DevClientError('Release the current lease before acquiring again')
            self._epoch += 1
            epoch = self._epoch
            self._acquiring = True
        body: AcquireRequest = {'owner': owner}
        try:
            status = self._request('status', _records.control_status, epoch=epoch, deadline=deadline)
            if self._target is None and (status['dog']['simulated'] or status['arm']['simulated']
                                         or status['dog']['feedback']['simulated']):
                raise DevClientError('Target must use hardware transport')
            if self._target is not None:
                decision = check_preflight(status, 'acquire', self._target)
                if not decision['ok']:
                    raise PreflightError(decision)
            with self._lock:
                if epoch != self._epoch:
                    raise DevClientError('Control acquisition was superseded by a session change')
            result = self._request('control/acquire', _records.acquire, body, epoch, deadline=deadline)
            response_decision = None
            if self._target is not None:
                response_decision = check_preflight(result['status'], 'acquire', self._target, owns_lease=True)
            with self._lock:
                rejection: DevClientError
                if epoch != self._epoch:
                    rejection = DevClientError('Control acquisition was superseded by a session change')
                elif response_decision is not None and not response_decision['ok']:
                    rejection = PreflightError(response_decision)
                else:
                    # Reads started during acquisition belong to the pending attempt.
                    self._epoch += 1
                    self._lease = result['lease']
                    self._sequence = 0
                    self._acquiring = False
                    return result
            if self._target is not None:
                # Release only the returned capability, outside the ownership
                # mutex, also when close/stop superseded this acquisition.
                try:
                    self._request('control/release', _records.control_status,
                                  {'lease': result['lease']}, epoch)
                except DevClientError as cleanup_error:
                    raise rejection from cleanup_error
            raise rejection
        except (DevClientError, _WaitDeadlineExpired):
            self._forget(epoch)
            raise

    def heartbeat(self, *, deadline: Optional[float] = None) -> ControlStatus:
        return self._owned('control/heartbeat', deadline=deadline)

    def stand(self) -> ControlStatus:
        """Compatibility alias for strict stand_up; already standing is a conflict."""
        return self.stand_up()

    def stand_up(self) -> ControlStatus:
        """Start standing from confirmed lying; already standing raises an error."""
        return self._owned('dog/stand-up', motion=True)

    def stand_up_if_not(self, *, deadline: Optional[float] = None) -> ControlStatus:
        """Prepare standing, preserving an already standing posture."""
        return self._owned('dog/stand-up-if-not', motion=True, deadline=deadline)

    def lie_down(self) -> ControlStatus:
        """Start lying down from confirmed standing; already lying raises an error."""
        return self._owned('dog/lie-down', motion=True)

    def lie_down_if_not(self) -> ControlStatus:
        """Request lying down only when fresh feedback confirms standing."""
        return self._owned('dog/lie-down-if-not', motion=True)

    def toggle_crawl(self) -> ControlStatus:
        """Send one crawl/normal toggle; inspect crawl_action for dispatch evidence."""
        return self._owned('dog/toggle-crawl', motion=True)

    def toggle_adaptive_elasticity(self, enabled: bool, *, preparation_timeout: Optional[float] = None) -> ControlStatus:
        """Request a vendor elasticity mode under the current lease."""
        values: Dict[str, object] = {'enabled': enabled}
        if preparation_timeout is not None:
            values['preparation_timeout'] = preparation_timeout
        return self._owned('arm/adaptive-elasticity', values, motion=True)

    def velocity(self, vx: float = 0.0, vy: float = 0.0, yaw: float = 0.0,
                 ttl: float = 0.3) -> ControlStatus:
        """Submit m/s, m/s, rad/s for at most ttl seconds; no automatic renewal."""
        return self._owned('dog/velocity', {'vx': vx, 'vy': vy, 'yaw': yaw, 'ttl': ttl}, motion=True)

    def dog_action(self, name: DogActionName, speed: Optional[float] = None,
                   duration: float = 1.0, *, timeout: Optional[float] = None,
                   preparation_timeout: Optional[float] = None, deadline: Optional[float] = None) -> ControlStatus:
        """Start a translation or turn with its requested speed."""
        try:
            validate_dog_action(name, speed, duration)
        except ValueError as error:
            raise DevClientError(str(error)) from None
        values = _records.dog_action_parameters(name, speed, duration, timeout=timeout,
                                                preparation_timeout=preparation_timeout)
        return self._owned('dog/action', values, motion=True, deadline=deadline)

    def dog_action_status(self, action_id: str) -> DogActionStatus:
        """Read an active or retained action without changing this client's lease.

        Terminal results are retained for up to 300 seconds and 128 records.
        Unknown or evicted IDs raise DevClientError with status 404.
        """
        def validate(value: object) -> DogActionStatus:
            result = _records.dog_action_status(value)
            if result['id'] != action_id:
                raise ValueError('Response dog action ID does not match the requested ID')
            return result

        body: DogActionStatusRequest = {'id': action_id}
        action = self._request('dog/action/status', validate, body, forget_on_error=False)
        with self._lock:
            self._diagnostics.dog_result(action)
        return action

    def forward(self, duration: float = 1.0, *, speed: float = 0.1) -> ControlStatus:
        """Start forward motion at 0 to 1 m/s."""
        return self.dog_action('forward', speed=speed, duration=duration)

    def backward(self, duration: float = 1.0, *, speed: float = 0.1) -> ControlStatus:
        """Start backward motion at 0 to 1 m/s."""
        return self.dog_action('backward', speed=speed, duration=duration)

    def turn_left(self, speed: float = 0.2, duration: float = 1.0) -> ControlStatus:
        """Start a left turn at positive speed (rad/s), at most 0.3 rad/s."""
        return self.dog_action('turn_left', speed, duration)

    def turn_right(self, speed: float = 0.2, duration: float = 1.0) -> ControlStatus:
        """Start a right turn at positive speed (rad/s), at most 0.3 rad/s."""
        return self.dog_action('turn_right', speed, duration)

    def stop(self) -> ControlStatus:
        """Stop the dog, revoke ownership, and cancel preparation (observer allowed)."""
        with self._lock:
            body: StopRequest = {'lease': self._lease} if self._lease else {}
            epoch = self._forget_locked()
        return self._request('dog/stop', _records.control_status, body, epoch)

    def release(self) -> Optional[ControlStatus]:
        return self._release()

    def _release(self, allow_completed_action: bool = False) -> Optional[ControlStatus]:
        with self._lock:
            lease = self._lease
            action_id = self._dog_action_id
            epoch = self._forget_locked()
            if lease is None:
                return None
        body: LeaseRequest = {'lease': lease}
        try:
            return self._request('control/release', _records.control_status, body, epoch)
        except DevClientError as error:
            if not allow_completed_action or error.status != 409 or action_id is None:
                raise
            # Completion revokes this lease. A newer controller may already own
            # the service; only read back our acknowledged action to confirm it.
            result = self._request('status', _records.control_status, epoch=epoch)
            action = result['dog']['action']
            if action is not None and action['id'] == action_id and action['phase'] == 'completed':
                return result
            raise

    def estop(self) -> ControlStatus:
        with self._lock:
            epoch = self._forget_locked()
        return self._request('control/estop', _records.control_status, {}, epoch)

    def reset(self, revision: str) -> ControlStatus:
        """Clear only the explicitly observed status['safety_revision'] latch."""
        with self._lock:
            epoch = self._forget_locked()
        body: ResetRequest = {'revision': revision}
        return self._request('control/reset', _records.control_status, body, epoch)

    def arm_jog(self, joint: ArmJoint, delta: Angle, speed: Optional[Angle] = None, *,
                acceleration: Optional[Angle] = None, tolerance: Optional[Angle] = None,
                completion_frequency: Optional[float] = None, timeout: float = 30.0,
                preparation_timeout: Optional[float] = None, deadline: Optional[float] = None) -> ControlStatus:
        """Move a joint with explicit, consistent angular units."""
        tolerance = get_default_tolerance() if tolerance is None else tolerance
        values = _records.arm_jog_parameters(joint, delta, speed, acceleration, tolerance, timeout)
        if preparation_timeout is not None:
            values['preparation_timeout'] = preparation_timeout
        values['completion_frequency'] = (get_default_completion_frequency() if completion_frequency is None
                                          else _positive_seconds('completion_frequency', completion_frequency))
        return self._owned('arm/jog', values, motion=True, deadline=deadline)

    def arm_operation(self, operation_id: str, *, deadline: Optional[float] = None) -> ArmOperation:
        """Read an active/last operation; this never resubmits its target."""
        def validate(value: object) -> ArmOperation:
            operation = _records.arm_operation(value)
            if operation['operation_id'] != operation_id:
                raise ValueError('Arm operation response identified a different operation')
            return operation

        body: ArmOperationRequest = {'id': operation_id}
        result = self._request('arm/operation', validate, body, deadline=deadline)
        with self._lock:
            self._diagnostics.arm_result(result)
        return result

    def arm_action(self, targets: Mapping[ArmJoint, Angle], *,
                   speed: Optional[Angle] = None, acceleration: Optional[Angle] = None,
                   tolerance: Optional[Angle] = None,
                   interpolation: Optional[Literal['quintic']] = None,
                   completion_frequency: Optional[float] = None, timeout: float = 30.0,
                   preparation_timeout: Optional[float] = None, deadline: Optional[float] = None) -> ControlStatus:
        """Submit absolute targets with an acquired lease.

        Omitted joints use fresh feedback from the start of this action.
        The server checks all five measured positions against the final goal.
        """
        if not isinstance(targets, Mapping):
            raise ValueError('Arm action targets must be a mapping')
        tolerance = get_default_tolerance() if tolerance is None else tolerance
        values = _records.arm_action_parameters(targets, speed, acceleration, tolerance, interpolation, timeout)
        if preparation_timeout is not None:
            values['preparation_timeout'] = preparation_timeout
        values['completion_frequency'] = (get_default_completion_frequency() if completion_frequency is None
                                          else _positive_seconds('completion_frequency', completion_frequency))
        return self._owned('arm/action', values, motion=True, deadline=deadline)

    def wait_arm_operation(self, operation_id: str, timeout: Optional[float] = None,
                           poll_interval: Optional[float] = None, renew_lease: bool = True,
                           heartbeat_interval: float = .5) -> ArmOperation:
        """Poll one ID, optionally renewing the lease held at entry.

        Returns terminal operation phases unchanged.
        Observers can wait without a lease. A session change ends this wait's
        renewal; it continues observing the same ID. DevClientTimeout includes
        the last snapshot. No renewal continues after this method exits. A
        timeout leaves an existing local lease available for explicit cleanup.
        Network failures follow the usual DevClientError ownership rules.
        """
        if not isinstance(operation_id, str) or not 1 <= len(operation_id) <= 128:
            raise ValueError('operation_id must identify an arm operation')
        if timeout is not None:
            timeout = _positive_seconds('timeout', timeout)
        poll_interval = (1.0 / get_default_completion_frequency() if poll_interval is None
                         else _positive_seconds('poll_interval', poll_interval))
        heartbeat_interval = _positive_seconds('heartbeat_interval', heartbeat_interval)
        if not isinstance(renew_lease, bool):
            raise ValueError('renew_lease must be boolean')
        if renew_lease and heartbeat_interval > 1.0:
            raise ValueError('heartbeat_interval must be at most 1 second when renewing')
        with self._lock:
            epoch = self._epoch
            lease = self._lease if renew_lease else None
        now = time.monotonic()
        deadline = now + (30.0 if timeout is None else timeout)
        next_poll = next_heartbeat = now
        operation: Optional[ArmOperation] = None

        def remaining() -> float:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise DevClientTimeout(operation_id, operation)
            return min(self.timeout, seconds)

        def renew(force: bool = False) -> None:
            nonlocal lease, next_poll, next_heartbeat
            with self._lock:
                if epoch != self._epoch or lease != self._lease:
                    lease = None
            if lease is None or (not force and time.monotonic() < next_heartbeat):
                return
            heartbeat: LeaseRequest = {'lease': lease}
            try:
                result = self._request('control/heartbeat', _records.control_status,
                                       heartbeat, epoch, timeout=remaining(), deadline=deadline)
            except DevClientError as error:
                if error.status != 409:
                    raise
                lease = None
                next_poll = time.monotonic()
                return
            self._observe_status(result, epoch, lease)
            remaining()
            next_heartbeat = time.monotonic() + heartbeat_interval

        def retry_budget() -> float:
            renew(force=True)
            return min(remaining(), heartbeat_interval) if lease is not None else remaining()

        try:
            while True:
                remaining()
                if time.monotonic() >= next_poll:
                    started = time.monotonic()
                    body: ArmOperationRequest = {'id': operation_id}
                    poll_timeout = min(remaining(), heartbeat_interval) if lease is not None else remaining()
                    candidate = self._request('arm/operation', _records.arm_operation, body,
                                              epoch, timeout=poll_timeout, deadline=deadline,
                                              retry_budget=retry_budget)
                    if candidate['operation_id'] != operation_id:
                        self._forget(epoch)
                        raise DevClientError('Arm operation response identified a different operation')
                    operation = candidate
                    if timeout is None and operation.get('kind') in ('hardware_targets', 'adaptive_elasticity'):
                        # The gateway owns preparation, action timing, and the final feedback read.
                        deadline = float('inf')
                    remaining()
                    if operation['phase'] in ('completed', 'cancelled', 'fault', 'commanded_unverified',
                                              'failed', 'timed_out'):
                        with self._lock:
                            if (operation['phase'] == 'cancelled' and epoch == self._epoch
                                    and operation_id == self._arm_operation_id):
                                self._forget_locked()
                            self._diagnostics.arm_result(operation)
                        return operation
                    next_poll = started + poll_interval
                renew()
                wake = min(deadline, next_poll, next_heartbeat if lease is not None else deadline)
                time.sleep(max(0.0, wake - time.monotonic()))
        except _WaitDeadlineExpired:
            raise DevClientTimeout(operation_id, operation) from None

    def arm_stop(self) -> ControlStatus:
        """Cancel arm work and revoke ownership; physical stopping stays unverified."""
        with self._lock:
            body: StopRequest = {'lease': self._lease} if self._lease else {}
            epoch = self._forget_locked()
        return self._request('arm/stop', _records.control_status, body, epoch)

    def arm_state(self) -> ArmState:
        """Sample hardware explicitly; status contains the last cached feedback."""
        return self._request('arm/state', _records.arm_state, {})

    def arm_reconnect(self) -> ArmReconnectResponse:
        """Clear a transport failure. The next hardware action reads fresh feedback."""
        return self._request('arm/reconnect', _records.arm_reconnect, {})

    def close(self) -> None:
        """Release ownership, accepting confirmed completion of this session's action."""
        self._release(allow_completed_action=True)

    def __enter__(self) -> 'DevClient':
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        try:
            self.close()
        except DevClientError:
            if exception_type is None:
                raise
        return False
