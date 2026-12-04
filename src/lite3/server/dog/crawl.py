"""One-shot Lite3 crawl-height toggle owned by the dog control writer."""
import secrets


class CrawlToggle:
    def __init__(self, context, clock):
        self._context = context
        self._clock = clock
        self.action = None
        self.previous_phase = 'disarmed'
        self._move_needed = False
        self._move_ready_at = None

    @property
    def running(self):
        return self.action is not None and self.action['phase'] == 'running'

    def request(self, body, phase, feedback):
        self._context.fields(body, ('lease', 'seq'), ('lease', 'seq'))
        sequence = self._context.motion(body)
        if (phase not in ('disarmed', 'ready') or self._context.stop_remaining
                or feedback.get('posture') != 'standing'):
            raise self._context.error_type('conflict', 'Stationary standing feedback is required to toggle crawl')
        self._context.accept(sequence, invalidate=True)
        self.previous_phase = phase
        self._move_needed = phase == 'disarmed'
        self._move_ready_at = None
        self.action = dict(id=secrets.token_urlsafe(12), phase='running', reason=None, verified=False)

    def dispatch(self, generation, feedback, zero_packets, move, packet):
        if feedback.get('posture') != 'standing':
            self._context.stop('Fresh stationary standing feedback is required for crawl', 'fault')
            return False
        if self._move_ready_at is not None and self._clock() < self._move_ready_at:
            return False
        for zero in zero_packets:
            if not self._context.send(zero, generation):
                return False
        if self._move_needed:
            if not self._context.send(move, generation, posture='standing', mode=True):
                return False
            self._move_needed = False
            self._move_ready_at = self._clock() + .2
            return False
        if not self._context.send(packet, generation, posture='standing', mode=True):
            return False
        self.action.update(phase='completed',
                           reason='Crawl toggle sent; body height is not observable')
        return True

    def stop(self, phase, reason):
        if self.running:
            self.action.update(phase=phase, reason=reason)
