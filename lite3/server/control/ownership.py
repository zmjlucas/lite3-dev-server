"""Shared dog and arm ownership under the control service lock."""
import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Literal, Optional

    ControlErrorCode = Literal['invalid_request', 'not_found', 'conflict', 'locked', 'unavailable',
                              'dog_unbalanced', 'dog_not_standing', 'feedback_unavailable']


LEASE_SECONDS = 2.0
OWNERSHIP_REQUESTS = frozenset((
    'control/acquire', 'control/heartbeat', 'control/release', 'control/estop',
    'control/reset', 'dog/stop', 'arm/stop',
))


class ControlError(ValueError):
    def __init__(self, code: 'ControlErrorCode', message: str) -> None:
        super().__init__(message)
        self.code = code


class Ownership:
    """One ordered command stream and one safety revision for both devices.

    The control service owns the lock, watchdog and UDP writer. Device transitions
    can check ownership and schedule writes through this context.
    """

    error_type = ControlError

    def __init__(self, service, concurrent_dog_arm):
        self._service = service
        self.lease: 'Optional[str]' = None
        self.label: 'Optional[str]' = None
        self.deadline = 0.0
        self.sequence = 0
        self.estop = False
        self.error: 'Optional[str]' = None
        self.revision = secrets.token_urlsafe(32)
        self.observing = False
        self.concurrent_dog_arm = concurrent_dog_arm

    def require_idle(self, recovering=False):
        service = self._service
        if service._clock() < service._deployment_deadline:
            raise ControlError('conflict', 'Control is reserved for release activation')
        if self.observing:
            raise ControlError('conflict', 'An arm observation or reconnect is in progress')
        if self.lease is not None or self.stop_remaining:
            raise ControlError('conflict', 'Control is owned or stop recovery is in progress')
        if service._dog.phase != 'disarmed' and not (recovering and service._dog.phase == 'error'):
            raise ControlError('conflict', 'Wait for the dog to disarm')
        if service._arm_gateway is not None:
            active = service._arm_gateway.status()['active_operation']
            if active:
                raise ControlError('conflict', 'R5 {} is {}'.format(active['kind'], active['phase']))

    def require_device(self, action):
        """Allow only the validated pair of live velocity and arm target writes."""
        service = self._service
        if service._arm_gateway is None:
            return
        active = service._arm_gateway.status()['active_operation']
        if action.startswith('arm/'):
            if active:
                raise ControlError('conflict', 'An arm operation is in progress')
            if service._dog.phase in ('disarmed', 'ready'):
                return
            if self.concurrent_dog_arm and action == 'arm/action' and service._dog.driving:
                return
        elif not active or action == 'dog/end-drive':
            return
        elif (self.concurrent_dog_arm and action == 'dog/velocity'
              and active['kind'] == 'hardware_targets' and 'joint' not in active):
            return
        raise ControlError('conflict', 'This dog and arm operation pair cannot run together')

    def _require_owner(self, body):
        if (self.lease is None or not isinstance(body.get('lease'), str)
                or not secrets.compare_digest(body['lease'].encode('ascii', 'replace'),
                                              self.lease.encode('ascii'))):
            raise ControlError('conflict', 'A current control lease is required')

    def motion(self, body):
        self._require_owner(body)
        if type(body.get('strict', True)) is not bool:
            raise ControlError('invalid_request', 'strict must be a boolean')
        sequence = body.get('seq')
        if type(sequence) is not int or sequence < 1:
            raise ControlError('invalid_request', 'seq must be a positive integer')
        if sequence <= self.sequence:
            raise ControlError('conflict', 'Motion sequence has already been superseded')
        return sequence

    def request(self, action, body):
        service = self._service
        if action == 'control/acquire':
            self.fields(body, ('owner',), ('owner',))
            owner = body['owner']
            if (not isinstance(owner, str) or not owner.strip() or len(owner) > 80
                    or any(ord(char) < 32 for char in owner)):
                raise ControlError('invalid_request', 'owner must be a short nonempty label')
            if self.estop or self.error:
                raise ControlError('locked', 'Control is latched. Reset it explicitly.')
            self.require_idle()
            self.lease = secrets.token_urlsafe(32)
            self.label = owner
            self.deadline = service._clock() + LEASE_SECONDS
            self.sequence = 0
            self.wake()
            return {'lease': self.lease, 'status': service._status_locked()}
        if action == 'control/reset':
            self.fields(body, ('revision',), ('revision',))
            revision = body['revision']
            if (not isinstance(revision, str) or not 1 <= len(revision) <= 128
                    or not revision.isascii()):
                raise ControlError('invalid_request', 'revision must be an observed safety revision')
            if not secrets.compare_digest(revision, self.revision):
                raise ControlError('conflict', 'Safety state changed. Inspect status before reset.')
            if not self.estop and not self.error:
                raise ControlError('conflict', 'There is no safety latch to reset')
            self.require_idle(recovering=True)
            self.error = None
            self.estop = False
            self.revision = secrets.token_urlsafe(32)
            service._dog.stop_finished(False)
        elif action == 'control/estop':
            self.fields(body, ())
            self.estop = True
            self.revision = secrets.token_urlsafe(32)
            self.stop(action)
        else:
            self.fields(body, ('lease',), ('lease',))
            self._require_owner(body)
            if action == 'control/heartbeat':
                self.deadline = service._clock() + LEASE_SECONDS
                if service._arm_gateway is not None:
                    service._arm_gateway.renew(self.deadline)
            else:
                self.stop('release' if action == 'control/release' else action)
        self.wake()
        return service._status_locked()

    def revoke(self):
        self.lease = None
        self.label = None
        self.deadline = 0.0

    @property
    def lock(self):
        return self._service._lock

    @property
    def generation(self):
        return self._service._generation

    @property
    def stop_remaining(self):
        return self._service._stop_remaining

    @property
    def dog_enabled(self):
        return self._service._dog_enabled

    @property
    def dog_state(self):
        return self._service._dog_state

    def fields(self, body, allowed, required=()):
        return self._service._fields(body, allowed, required)

    def number(self, body, name, low, high):
        return self._service._number(body, name, low, high)

    def accept(self, sequence, invalidate=False):
        self.sequence = sequence
        if invalidate:
            self.bump_generation()

    def bump_generation(self):
        self._service._generation += 1

    def schedule(self, when):
        self._service._next_cycle = when

    def wake(self):
        self._service._wake.set()

    def expire(self):
        self._service._expire_locked()

    def stop(self, reason, action_phase='cancelled', reason_code=None):
        self._service._stop_locked(reason, action_phase, reason_code)

    def send(self, packet, generation=None, posture=None, *, mode=False, on_dispatch=None):
        return self._service._send(packet, generation, posture, mode=mode, on_dispatch=on_dispatch)
