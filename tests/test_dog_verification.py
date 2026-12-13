"""Dog feedback and dispatch evidence through the shared control writer."""
import unittest
from unittest.mock import patch

from lite3.sdk import _records, api
from lite3.server.control import service as control
from tests.dog_hardware_fixture import captured_startup
from tests.test_control import DatagramSink, TestClock, finish_stop, hardware_service, prepare_dog
from tests.test_dog_state import state_packet


class DogVerificationTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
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

    def test_velocity_uses_its_own_strict_flag_and_expires_without_feedback(self):
        self.ready()
        self.clock.advance(.51)
        velocity = dict(vx=.2, vy=0, yaw=0, ttl=.3)
        for bad in (None, 0, 'false'):
            with self.assertRaises(control.ControlError) as rejected:
                self.service.dispatch('dog/velocity', dict(
                    velocity, lease=self.lease, seq=2, strict=bad))
            self.assertEqual(rejected.exception.code, 'invalid_request')
        self.request('velocity', strict=False, **velocity)
        self.service._tick()
        self.assertIn((0x0140, .2), [packet[:2] for packet in self.sink.packets])
        with self.assertRaises(control.ControlError) as rejected:
            self.service.dispatch('dog/velocity', dict(velocity, lease=self.lease, seq=3))
        self.assertEqual(rejected.exception.code, 'conflict')
        self.clock.advance(.31)
        self.service._tick()
        self.assertFalse(self.service.status()['lease_active'])
        self.assertEqual(self.dog().velocity.vx, 0)
        self.assertIn(control.VOICE, [packet[0] for packet in self.sink.packets])

    def test_stale_balance_loss_blocks_velocity_until_fresh_recovery(self):
        self.ready()
        self.observe(state_packet(need_move=1))
        self.clock.advance(.51)
        velocity = dict(vx=.2, vy=0, yaw=0, ttl=.3, strict=False)
        with self.assertRaises(control.ControlError) as rejected:
            self.service.dispatch('dog/velocity', dict(velocity, lease=self.lease, seq=2))
        self.assertEqual(rejected.exception.code, 'dog_unbalanced')
        self.observe(state_packet())
        self.request('velocity', **velocity)
        self.service._tick()
        self.observe(state_packet(need_move=1))
        self.assertFalse(self.service.status()['lease_active'])
        self.assertEqual(self.dog().phase, 'stopping')
        self.observe(state_packet())
        self.service.dispatch('dog/stop', {})
        finish_stop(self.service, self.clock)
        self.assertEqual(self.service.status()['dog'].get('stop_reason_code'), 'dog_unbalanced')
        self.assertEqual(self.dog().stop_reason_code, 'dog_unbalanced')
        self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']
        self.ready()
        self.assertIsNone(self.dog().stop_reason_code)

    def test_timed_action_remembers_a_gap_even_if_feedback_returns_before_completion(self):
        self.ready()
        self.request('action', name='forward', duration=1, strict=False)
        self.service._tick()
        self.clock.advance(.51)
        self.service._tick()
        self.assertEqual(self.dog().action.phase, 'running')
        self.clock.advance(.5)
        self.observe(state_packet())
        self.service._tick()
        action = self.dog().action
        self.assertEqual((action.phase, action.reason_code), ('completed', 'feedback_unavailable'))
        self.assertFalse(self.service.status()['lease_active'])

    def test_relaxed_batch_zeros_both_families_and_records_only_affected_steps(self):
        self.ready()
        self.request('action/sequence', strict=False, actions=[
            dict(name='forward', duration=.1), dict(name='turn_left', duration=.6)])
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
            self.service.dispatch('dog/action', dict(lease=self.lease, seq=3, name='forward', duration=.1))
        self.assertEqual(rejected.exception.code, 'feedback_unavailable')

    def test_failed_zero_write_supersedes_missing_feedback(self):
        self.ready()
        self.request('action/sequence', strict=False, actions=[dict(name='forward', duration=.6)])
        self.service._tick()
        self.clock.advance(.61)
        self.sink.fail_codes.add(0x0145)
        self.service._tick()
        sequence = self.dog().sequence
        self.assertEqual(sequence.phase, 'fault')
        self.assertIsNone(sequence.zeroed_at)
        self.assertEqual(self.service.status()['dog']['action'].get('reason_code'), 'transport_error')
        self.assertFalse(self.service.status()['lease_active'])

    def test_balance_fault_survives_recovery_and_never_starts_the_next_step(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                self.ready()
                self.request('action/sequence', strict=strict, actions=[
                    dict(name='forward', duration=.2), dict(name='turn_left', duration=.5)])
                self.service._tick()
                self.clock.advance(.21)
                self.observe(state_packet(need_move=1))
                self.service._tick()
                self.assertFalse(self.service.status()['lease_active'])
                self.observe(state_packet())
                finish_stop(self.service, self.clock)
                first, queued = self.dog().sequence.actions
                self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']
                self.assertEqual((first.phase, queued.phase), ('fault', 'queued'))
                record = self.service.dispatch('dog/action/status', {'id': first.id})
                self.assertEqual(_records.dog_action_status(record).get('reason_code'), 'dog_unbalanced')
                self.assertEqual(first.reason_code, 'dog_unbalanced')
                self.assertFalse(any(code == 0x0141 and value for code, value, _, _ in self.sink.packets))

    def test_timed_motion_starts_with_missing_feedback_and_rejects_a_fresh_lying_sample(self):
        self.ready()
        self.clock.advance(.51)
        self.request('action', strict=False, name='backward', duration=.5)
        self.service._tick()
        self.assertIn((0x0140, -.1), [packet[:2] for packet in self.sink.packets])
        self.observe(state_packet(basic=1))
        action = self.dog().action
        self.assertEqual((action.phase, action.reason_code), ('fault', 'incomplete_command'))
        self.assertFalse(self.service.status()['lease_active'])

    def test_action_deadline_stops_a_relaxed_batch_without_feedback(self):
        self.ready()
        self.clock.advance(.51)
        self.request('action/sequence', strict=False, actions=[
            dict(name='forward', duration=.7, timeout=.1), dict(name='turn_right', duration=.5)])
        self.service._tick()
        self.clock.advance(.11)
        self.service._tick()
        first, second = self.dog().sequence.actions
        self.assertEqual((first.phase, second.phase), ('timed_out', 'queued'))
        self.assertEqual(first.reason_code, 'action_timeout')
        self.assertFalse(self.service.status()['lease_active'])

    def test_relaxed_mode_and_crawl_send_once_without_a_receiver(self):
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1')
        self.addCleanup(service.close)
        lease = service.dispatch('control/acquire', {'owner': 'no-receiver'})['lease']
        for seq, route, fields, key, code in (
                (1, 'set-autonomous', {'enabled': True}, 'autonomous_action', 0x21010C03),
                (2, 'toggle-crawl', {}, 'crawl_action', 0x21010406)):
            with self.subTest(route=route):
                with self.assertRaises(control.ControlError) as rejected:
                    service.dispatch('dog/' + route, dict(fields, lease=lease, seq=seq))
                self.assertEqual(rejected.exception.code, 'feedback_unavailable')
                service.dispatch('dog/' + route, dict(fields, lease=lease, seq=seq, strict=False))
                for _ in range(3):
                    service._tick()
                    self.clock.advance(.21)
                dog = _records.control_status(service.status())['dog']
                self.assertEqual(dog[key]['phase'], 'completed')
                self.assertEqual(dog[key].get('reason_code'), 'feedback_unavailable')
                self.assertEqual(sum(packet[0] == code for packet in self.sink.packets), 1)
                self.assertEqual(dog['phase'], 'disarmed')

    def test_relaxed_crawl_rechecks_telemetry_after_zero_writes(self):
        self.ready()
        self.clock.advance(.51)
        self.request('toggle-crawl', strict=False)

        def change_posture(code, value):
            if code == 0x0141:
                self.observe(state_packet(basic=1))

        self.sink.after_send = change_posture
        self.service._tick()
        toggle = self.dog().crawl_action
        self.assertEqual((toggle.phase, toggle.reason_code), ('fault', 'command_construction_failed'))
        self.assertNotIn(0x21010406, [packet[0] for packet in self.sink.packets])

    def test_relaxed_drive_prepares_autonomous_low_gait_when_manual_and_feedback_expires(self):
        self.ready()
        self.request('set-autonomous', strict=False, enabled=False)
        self.clock.advance(.51)
        self.service._tick()
        self.assertEqual(self.dog().autonomous_action.phase, 'completed')
        self.assertEqual(self.dog().autonomous_action.reason_code, 'feedback_unavailable')
        self.sink.packets.clear()
        self.request('action', seq=3, name='forward', strict=False, duration=1)
        for _ in range(4):
            self.service._tick()
            self.clock.advance(.21)
        motion = [(code, value) for code, value, _, _ in self.sink.packets
                  if code in (0x21010300, 0x21010C03) or value]
        self.assertEqual(motion, [(0x21010300, 0), (0x21010C03, 0), (0x0140, .1)])

    def test_velocity_readiness_depends_on_the_drive_mode_even_without_feedback(self):
        self.ready()
        self.clock.advance(.51)
        self.assertTrue(self.service.status()['dog'].get('relaxed_velocity_ready'))
        self.assertFalse(self.dog().raw_velocity_ready)
        self.request('set-autonomous', strict=False, enabled=False)
        self.service._tick()
        self.assertFalse(self.dog().relaxed_velocity_ready)
        with self.assertRaises(control.ControlError):
            self.service.dispatch('dog/velocity', dict(
                lease=self.lease, seq=3, vx=.2, vy=0, yaw=0, ttl=.3, strict=False))

    def tick(self, elapsed=.21):
        self.clock.advance(elapsed)
        self.service.dispatch('control/heartbeat', {'lease': self.lease})
        self.service._tick()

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

    def test_relaxed_preparation_without_feedback_sends_the_modes_and_skips_the_toggle(self):
        self.request('stand-up-if-not', seq=1, strict=False, prepare_for_motion=True)
        for _ in range(5):
            self.tick()
        dog = self.dog()
        self.assertEqual(dog.phase, 'ready')
        self.assertEqual((dog.posture_action.phase, dog.posture_action.reason_code),
                         ('commanded_unverified', 'feedback_unavailable'))
        codes = [code for code, _, _, _ in self.sink.packets
                 if code in (0x21010202, 0x21010D06, 0x21010300, 0x21010C02, 0x21010C03)]
        self.assertEqual(codes, [0x21010D06, 0x21010300, 0x21010C02, 0x21010C03])
        self.request('action/sequence', strict=False, actions=[dict(name='turn_right', duration=.1)])
        self.tick()
        self.assertIn((0x0141, .2), [packet[:2] for packet in self.sink.packets])
        self.tick()
        self.assertEqual(self.dog().sequence.phase, 'completed')

    def test_legacy_initial_stand_waits_ten_seconds_before_relaxed_preparation(self):
        self.observe(captured_startup())
        self.request('stand-up-if-not', seq=1, strict=False, prepare_for_motion=True)
        self.service._tick()
        for _ in range(9):
            self.tick(1)
        self.assertEqual(self.dog().phase, 'preparing')
        self.assertNotIn(0x21010D06, [packet[0] for packet in self.sink.packets])
        self.tick(1)
        for _ in range(4):
            self.tick()
        self.assertEqual(self.dog().phase, 'ready')
        self.assertEqual(self.dog().posture_action.phase, 'commanded_unverified')
        self.assertEqual(sum(packet[0] == 0x21010202 for packet in self.sink.packets), 1)

    def test_explicit_toggle_timeout_reports_the_send_and_strict_mode_stops(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                self.sink.packets.clear()
                self.observe(state_packet())
                self.request('lie-down', seq=1, strict=strict)
                self.service._tick()
                for _ in range(9):
                    self.tick(1)
                self.assertEqual(self.dog().posture_action.phase, 'running')
                self.tick(1)
                action = self.dog().posture_action
                status = self.service.status()
                if strict:
                    finish_stop(self.service, self.clock)
                    self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']
                self.assertEqual(action.phase, 'commanded_unverified')
                self.assertEqual(action.reason_code, 'feedback_unavailable')
                self.assertEqual(status['lease_active'], not strict)
                self.assertEqual(sum(packet[0] == 0x21010202 for packet in self.sink.packets), 1)
