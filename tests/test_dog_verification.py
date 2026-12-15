"""Dog feedback and dispatch evidence through the shared control writer."""
import unittest
from unittest.mock import patch

from lite3.sdk import _records, api
from lite3.server.control import service as control
from tests.fixtures.control import DatagramSink, ManualClock, hardware_service, prepare_dog, state_packet


class DogVerificationTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.sink = DatagramSink()
        sockets = patch.object(control.socket, 'socket', return_value=self.sink)
        sockets.start()
        self.addCleanup(sockets.stop)
        self.service = hardware_service(self.clock)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'verification'})['lease']

    def observe(self, packet, age=0):
        self.service._dog_state._accept_datagram(
            packet, ('127.0.0.1', 50000), received_at=self.clock() - age)

    def dog(self):
        status = _records.control_status(self.service.status())
        return _records.from_wire(api.DogStatus, status['dog'])

    def ready(self):
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def request(self, route, seq=2, **parameters):
        body = dict(parameters, lease=self.lease, seq=seq)
        self.service.dispatch('dog/' + route, body)

    def test_only_fresh_balanced_feedback_clears_a_confirmed_loss(self):
        self.observe(state_packet(need_move=1))
        self.clock.advance(.51)
        self.assertTrue(self.service.status()['dog']['feedback'].get('balance_lost'))
        self.observe(b'')
        self.assertTrue(self.dog().feedback.balance_lost)
        self.observe(state_packet(), age=1)
        self.assertTrue(self.dog().feedback.balance_lost)
        with self.assertRaises(control.ControlError) as rejected:
            self.service.dispatch('dog/velocity', dict(
                lease=self.lease, seq=1, vx=.2, vy=0, yaw=0, ttl=.3, strict=False))
        self.assertEqual(rejected.exception.code, 'dog_unbalanced')
        self.observe(state_packet())
        self.assertFalse(self.dog().feedback.balance_lost)

    def test_relaxed_batch_zeros_both_families_and_records_only_affected_steps(self):
        self.ready()
        self.request('action/sequence', strict=False, actions=[
            dict(name='move_left', duration=.1), dict(name='turn_left', duration=.6)])
        self.service._tick()
        self.clock.advance(.11)
        self.service._tick()
        self.assertIn((0x0141, -.2), [packet[:2] for packet in self.sink.packets])
        self.sink.packets.clear()
        self.clock.advance(.61)
        self.service._tick()
        sequence = self.dog().sequence
        self.assertEqual(sequence.phase, 'completed')
        self.assertIsNotNone(sequence.zeroed_at)
        self.assertEqual([item.reason_code for item in sequence.actions], [None, 'feedback_unavailable'])
        zeros = {code for code, value, _, _ in self.sink.packets if not value}
        self.assertTrue({0x21010130, 0x21010131, 0x21010135, 0x0140, 0x0145, 0x0141} <= zeros)
        self.assertTrue(self.service.status()['lease_active'])
        with self.assertRaises(control.ControlError) as rejected:
            self.service.dispatch('dog/action', dict(lease=self.lease, seq=3, name='move_forward', duration=.1))
        self.assertEqual(rejected.exception.code, 'feedback_unavailable')

    def test_failed_zero_write_supersedes_missing_feedback(self):
        self.ready()
        self.request('action/sequence', strict=False, actions=[dict(name='move_right', duration=.6)])
        self.service._tick()
        self.clock.advance(.61)
        self.sink.fail_codes.add(0x0145)
        self.service._tick()
        sequence = self.dog().sequence
        self.assertEqual(sequence.phase, 'fault')
        self.assertIsNone(sequence.zeroed_at)
        self.assertEqual(self.service.status()['dog']['action'].get('reason_code'), 'transport_error')
        self.assertFalse(self.service.status()['lease_active'])

    def test_relaxed_posture_requests_require_a_direction_unless_preparing_for_motion(self):
        for route in ('stand-up', 'stand-up-if-not', 'lie-down', 'lie-down-if-not'):
            with self.assertRaises(control.ControlError) as rejected:
                self.service.dispatch('dog/' + route, dict(lease=self.lease, seq=1, strict=False))
            self.assertEqual(rejected.exception.code, 'feedback_unavailable')
        for route, strict, prepare in (('stand-up', False, True), ('stand-up-if-not', True, True),
                                       ('stand-up-if-not', False, 1)):
            with self.assertRaises(control.ControlError) as rejected:
                self.service.dispatch('dog/' + route, dict(
                    lease=self.lease, seq=1, strict=strict, prepare_for_motion=prepare))
            self.assertEqual(rejected.exception.code, 'invalid_request')
        self.assertEqual(self.sink.packets, [])
