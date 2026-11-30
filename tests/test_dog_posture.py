"""Posture requests use a one-shot toggle guarded by measured state."""
import unittest
from unittest.mock import patch

from src import control, dog_state
from test_control import Clock, DatagramSink
from test_dog_state import state_packet


class DogPostureTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.sink = DatagramSink()
        transport = patch.object(control.socket, 'socket', return_value=self.sink)
        transport.start()
        self.addCleanup(transport.stop)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1',
                                              dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'posture-test'})['lease']
        self.seq = 0
        self.observe(1)

    def observe(self, basic, motion=0, balance=0):
        self.receiver._accept_datagram(state_packet(basic, motion, balance), ('127.0.0.1', 50000))

    def request(self, name):
        self.seq += 1
        return self.service.dispatch('dog/' + name, {'lease': self.lease, 'seq': self.seq})

    def advance(self, seconds=.21, basic=None):
        self.clock.advance(seconds)
        self.service.dispatch('control/heartbeat', {'lease': self.lease})
        if basic is not None:
            self.observe(basic)
        self.service._tick()

    def toggles(self):
        return [p for p in self.sink.packets if p[0] == 0x21010202]

    def finish(self, basic):
        for _ in range(6):
            self.advance(basic=basic)
        return self.service.status()['dog']['posture_action']

    def test_legacy_stand_uses_one_posture_toggle_and_observed_completion(self):
        self.request('stand')
        self.service._tick()
        self.assertEqual(self.toggles(), [(0x21010202, 0, 0, ('127.0.0.1', 43893))])
        self.assertNotIn((0x21010C0A, 1, 0, ('127.0.0.1', 43893)), self.sink.packets)
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'running')
        self.assertEqual(self.finish(6)['phase'], 'completed')
        self.assertEqual(len(self.toggles()), 1)
        self.assertEqual(self.service.status()['dog']['phase'], 'ready')

    def test_strict_target_conflicts_name_explicit_conditional_function(self):
        for basic, route, hint in [(6, 'stand-up', 'standUpIfNot'), (6, 'stand', 'standUpIfNot'),
                                    (1, 'lie-down', 'lieDownIfNot')]:
            with self.subTest(route=route):
                self.observe(basic)
                with self.assertRaisesRegex(control.ControlError, hint) as caught:
                    self.request(route)
                self.assertEqual(caught.exception.code, 'conflict')
        self.assertEqual(self.toggles(), [])

    def test_conditional_at_target_never_toggles(self):
        self.request('lie-down-if-not')
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'completed')
        self.observe(6)
        self.request('stand-up-if-not')
        self.assertEqual(self.finish(6)['phase'], 'completed')
        self.request('stand-up-if-not')
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'completed')
        self.assertEqual(self.toggles(), [])

    def test_lie_down_sends_same_toggle_and_waits_for_lying_feedback(self):
        self.observe(6)
        self.request('lie-down')
        self.service._tick()
        self.advance(basic=7)
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'running')
        self.assertEqual(self.finish(1)['phase'], 'completed')
        self.assertEqual(len(self.toggles()), 1)
        self.assertEqual(self.service.status()['dog']['phase'], 'disarmed')

    def test_conditional_lying_invalidates_prior_movement_readiness(self):
        self.request('stand-up')
        self.service._tick()
        self.finish(6)
        self.observe(1)
        result = self.request('lie-down-if-not')
        self.assertEqual(result['dog']['phase'], 'disarmed')
        self.assertEqual(result['dog']['posture_action']['phase'], 'completed')
        with self.assertRaises(control.ControlError):
            self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=self.seq + 1,
                                                      vx=.1, vy=0, yaw=0, ttl=.2))

    def test_invalid_source_feedback_never_authorizes_a_toggle(self):
        for basic, motion, balance in [(98, 0, 0), (4, 0, 0), (5, 0, 0), (7, 0, 0),
                                       (6, 1, 0), (6, 0, 1)]:
            self.observe(basic, motion, balance)
            for route in ('stand-up', 'stand-up-if-not', 'lie-down', 'lie-down-if-not'):
                with self.subTest(basic=basic, route=route):
                    with self.assertRaises(control.ControlError) as caught:
                        self.request(route)
                    self.assertEqual(caught.exception.code, 'conflict')
        self.observe(1)
        self.clock.advance(.501)
        with self.assertRaises(control.ControlError):
            self.request('stand-up')
        self.receiver._invalidate('missing')
        with self.assertRaises(control.ControlError):
            self.request('stand-up-if-not')
        self.assertEqual(self.toggles(), [])

    def test_writer_rechecks_after_stationary_packet(self):
        self.request('stand-up')
        self.sink.after_send = lambda code, value: self.observe(6) if code == control.STATIONARY else None
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')

    def test_feedback_published_at_send_entry_prevents_toggle(self):
        original = self.service._send
        def send(packet, generation=None, **kwargs):
            if packet[:4] == b'\x02\x02\x01\x21':
                self.observe(6)
            return original(packet, generation, **kwargs)
        self.service._send = send
        self.request('stand-up')
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')

    def test_stale_feedback_before_writer_prevents_toggle(self):
        self.request('stand-up')
        self.clock.advance(.501)
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')

    def test_pending_duplicate_is_rejected(self):
        self.request('stand-up')
        with self.assertRaisesRegex(control.ControlError, 'progress'):
            self.request('stand-up-if-not')
        self.service._tick()
        self.assertEqual(len(self.toggles()), 1)

    def test_stop_before_send_cancels_toggle(self):
        self.request('stand-up')
        self.service.dispatch('dog/stop', {'lease': self.lease})
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'cancelled')

    def test_uncertain_send_is_never_retried(self):
        self.request('stand-up')
        self.sink.fail_codes.add(0x21010202)
        self.service._tick()
        for _ in range(12):
            self.clock.advance(.1)
            self.service._tick()
        self.assertEqual(len(self.toggles()), 1)
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')

    def test_timeout_without_target_feedback_does_not_retry(self):
        self.request('stand-up')
        self.service._tick()
        for _ in range(12):
            self.clock.advance(1)
            if self.service.status()['lease_active']:
                self.service.dispatch('control/heartbeat', {'lease': self.lease})
            self.observe(5)
            self.service._tick()
        self.assertEqual(len(self.toggles()), 1)
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')
        self.assertIn('timed out', self.service.status()['dog']['posture_action']['reason'])

    def test_completion_requires_feedback_received_after_dispatch(self):
        self.request('stand-up')
        self.service._tick()
        self.observe(6)  # Same receive timestamp as dispatch cannot confirm completion.
        self.advance(.1)
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'running')
        self.assertEqual(self.finish(6)['phase'], 'completed')


class SimulatedPostureTests(unittest.TestCase):
    def test_stop_preserves_posture_and_strict_repeated_call_conflicts(self):
        clock = Clock()
        service = control.ControlService(clock=clock, environment='dev', simulate=True)
        self.addCleanup(service.close)
        lease = service.dispatch('control/acquire', {'owner': 'sim'})['lease']
        service.dispatch('dog/stand-up', {'lease': lease, 'seq': 1})
        for _ in range(35):
            clock.advance(.2)
            service.dispatch('control/heartbeat', {'lease': lease})
            service._tick()
        service.dispatch('control/release', {'lease': lease})
        self.assertEqual(service.status()['dog']['feedback']['posture'], 'standing')
        lease = service.dispatch('control/acquire', {'owner': 'sim'})['lease']
        with self.assertRaisesRegex(control.ControlError, 'standUpIfNot'):
            service.dispatch('dog/stand-up', {'lease': lease, 'seq': 1})
        service.dispatch('dog/stand-up-if-not', {'lease': lease, 'seq': 2})
        for _ in range(5):
            clock.advance(.21)
            service._tick()
        self.assertEqual(service.status()['dog']['phase'], 'ready')
