"""One-shot Lite3 crawl-height toggle owned by the dog control writer."""
import secrets

from lite3.protocol.verification import balance_lost, feedback_missing
from lite3.server.dog.state import ModeGuard


class CrawlToggle:
    def __init__(self, context, clock):
        self._context = context
        self._clock = clock
        self.action = None
        self._guard = None
        self.previous_phase = 'disarmed'
        self._move_needed = False
        self._move_ready_at = None

    @property
    def running(self):
        return self.action is not None and self.action['phase'] == 'running'

    def request(self, body, phase, feedback, strict):
        self._context.fields(body, ('lease', 'seq'), ('lease', 'seq'))
        sequence = self._context.motion(body)
        guard = ModeGuard('standing', strict)
        if balance_lost(feedback):
            raise self._context.error_type('dog_unbalanced', 'Dog lost balance')
        if phase not in ('disarmed', 'ready') or self._context.stop_remaining:
            raise self._context.error_type('conflict', 'Stop current motion before changing crawl mode')
        if not guard.accepts(feedback):
            code = 'feedback_unavailable' if feedback_missing(feedback) else 'conflict'
            raise self._context.error_type(code, 'Stationary standing feedback is required to toggle crawl')
        self._context.accept(sequence, invalidate=True)
        self._guard = guard
        self.previous_phase = phase
        self._move_needed = phase == 'disarmed'
        self._move_ready_at = None
        self.action = dict(id=secrets.token_urlsafe(12), phase='running', reason=None, verified=False)

    def dispatch(self, generation, feedback, zero_packets, move, packet):
        if not self._guard.accepts(feedback):
            self._context.stop('Fresh stationary standing feedback is required for crawl', 'fault',
                               'dog_unbalanced' if balance_lost(feedback) else 'command_construction_failed')
            return False
        if self._move_ready_at is not None and self._clock() < self._move_ready_at:
            return False
        for zero in zero_packets:
            if not self._context.send(zero, generation):
                return False
        guard = self._guard if self._context.dog_state is not None else None
        if self._move_needed:
            if not self._context.send(move, generation, posture=guard, mode=True):
                return False
            self._move_needed = False
            self._move_ready_at = self._clock() + .2
            return False
        if not self._context.send(packet, generation, posture=guard, mode=True):
            return False
        self.action.update(phase='completed',
                           reason='Crawl toggle sent; body height is not observable')
        if self._guard.missing:
            self.action['reason_code'] = 'feedback_unavailable'
        return True

    def stop(self, phase, reason, reason_code):
        if self.running:
            self.action.update(phase=phase, reason=reason)
            if reason_code is not None:
                self.action['reason_code'] = reason_code
