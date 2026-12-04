"""Posture requests use a one-shot toggle guarded by measured state."""
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.dog import state as dog_state
from test_control import TestClock, DatagramSink
from test_dog_state import state_packet


class DogPostureTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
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
        for basic, route, hint, managed in [(6, 'stand-up', 'stand_up_if_not', 'standUpIfNot'),
                                             (6, 'stand', 'stand_up_if_not', 'standUpIfNot'),
                                             (1, 'lie-down', 'lie_down_if_not', 'lieDownIfNot')]:
            with self.subTest(route=route):
                self.observe(basic)
                with self.assertRaisesRegex(control.ControlError, hint) as caught:
                    self.request(route)
                self.assertEqual(caught.exception.code, 'conflict')
                self.assertIn("DogPosture('{}')".format(managed), str(caught.exception))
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
