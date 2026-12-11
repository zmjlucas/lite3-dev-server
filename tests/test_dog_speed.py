"""Dog speed tests exercise real guards and wire bytes without a robot."""
import struct
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.dog import state as dog_state
from lite3.server.dog import transitions
from tests.test_control import TestClock, DatagramSink, prepare_dog, hardware_service
from tests.test_dog_state import state_packet


class DogSpeedTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.sink = DatagramSink()
        patcher = patch.object(control.socket, 'socket', return_value=self.sink)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1',
                                              dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'speed-test'})['lease']

    def feedback(self, gait=0, motion=0, need_move=0):
        packet = bytearray(state_packet(motion=motion, need_move=need_move))
        struct.pack_into('<i', packet, 16, gait)
        self.receiver._accept_datagram(packet, ('127.0.0.1', 50000))

    def ready(self):
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def move(self, name='forward', **extra):
        body = dict(lease=self.lease, seq=3, name=name, duration=1.0)
        body.update(extra)
        return self.service.dispatch('dog/action', body)

    def tick(self, elapsed=.21, gait=0, motion=0):
        self.clock.advance(elapsed)
        self.feedback(gait, motion)
        if self.service.status()['lease_active']:
            self.service.dispatch('control/heartbeat', {'lease': self.lease})
        self.service._tick()

    def start_motion(self, gait):
        self.service._tick()
        for _ in range(4):
            self.tick(gait=gait)

    def nonzero(self):
        return [p for p in self.sink.packets
                if p[0] in (0x21010130, 0x21010131, 0x21010135, 0x140, 0x145, 0x141) and p[1]]

    def test_autonomous_switch_writes_the_requested_mode_with_zero_outputs(self):
        self.ready()
        for seq, enabled, code in ((2, False, 0x21010C02), (3, True, 0x21010C03)):
            with self.subTest(enabled=enabled):
                self.sink.packets.clear()
                accepted = self.service.dispatch('dog/set-autonomous',
                                                 dict(lease=self.lease, seq=seq, enabled=enabled))
                self.assertEqual(accepted['dog']['autonomous_action']['phase'], 'running')
                self.service._tick()
                dog = self.service.status()['dog']
                self.assertEqual(dog['autonomous_action']['phase'], 'completed')
                self.assertIs(dog['autonomous_action']['enabled'], enabled)
                self.assertIn((code, 0, 0, ('127.0.0.1', 43893)), self.sink.packets)
                self.assertEqual(self.nonzero(), [])
                self.assertEqual(dog['raw_velocity_ready'], enabled)
                if not enabled:
                    with self.assertRaises(control.ControlError) as caught:
                        self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=3,
                                               vx=.1, vy=0, yaw=0, ttl=.2))
                    self.assertEqual(caught.exception.code, 'conflict')

    def test_autonomous_switch_rejects_invalid_or_moving_requests(self):
        self.ready()
        for value in (0, 1, None, 'true'):
            with self.subTest(value=value):
                with self.assertRaises(control.ControlError) as caught:
                    self.service.dispatch('dog/set-autonomous',
                                          dict(lease=self.lease, seq=2, enabled=value))
                self.assertEqual(caught.exception.code, 'invalid_request')
        self.move(seq=2)
        with self.assertRaises(control.ControlError) as caught:
            self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=3, enabled=True))
        self.assertEqual(caught.exception.code, 'conflict')

    def test_autonomous_switch_is_cancelled_if_feedback_or_lease_is_lost(self):
        for interruption in ('feedback', 'stop', 'expiry'):
            with self.subTest(interruption=interruption):
                self.ready()
                self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=False))
                self.sink.packets.clear()
                if interruption == 'feedback':
                    self.feedback(motion=1)
                elif interruption == 'stop':
                    self.service.dispatch('dog/stop', {})
                else:
                    self.clock.advance(2.01)
                self.service._tick()
                operation = self.service.status()['dog']['autonomous_action']
                self.assertIn(operation['phase'], ('fault', 'cancelled'))
                self.assertNotIn(0x21010C02, [packet[0] for packet in self.sink.packets])
                for _ in range(10):
                    self.clock.advance(.051)
                    self.service._tick()
                self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']

    def test_autonomous_switch_reports_udp_failure(self):
        self.ready()
        self.sink.fail_codes.add(0x21010C03)
        self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=True))
        self.service._tick()
        dog = self.service.status()['dog']
        self.assertEqual(dog['autonomous_action']['phase'], 'fault')
        self.assertIsNotNone(dog['error'])

    def test_switch_after_dog_lies_down_cannot_rearm_raw_velocity(self):
        self.ready()
        self.receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=True))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'disarmed')
        with self.assertRaises(control.ControlError) as caught:
            self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=3,
                                   vx=.1, vy=0, yaw=0, ttl=.2))
        self.assertEqual(caught.exception.code, 'conflict')

    def test_raw_velocity_requires_current_feedback_after_a_mode_switch(self):
        self.ready()
        self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=True))
        self.service._tick()
        for kind in ('lying', 'stale'):
            with self.subTest(kind=kind):
                if kind == 'lying':
                    self.receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
                else:
                    self.feedback()
                    self.clock.advance(.51)
                self.assertFalse(self.service.status()['dog']['raw_velocity_ready'])
                with self.assertRaises(control.ControlError) as caught:
                    self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=3,
                                           vx=.1, vy=0, yaw=0, ttl=.2))
                self.assertEqual(caught.exception.code, 'conflict')


    def test_requested_speeds_use_the_advertised_autonomous_limit(self):
        for speed in (.1, .15, 1.):
            with self.subTest(speed=speed):
                self.ready()
                state = self.move(speed=speed)
                self.assertEqual(state['dog']['action']['speed'], speed)
                self.assertEqual(state['dog']['capabilities']['actions']['forward']['max_speed'], 1.)
                self.service._tick()
                self.assertEqual([(p[0], p[1]) for p in self.nonzero()], [(0x0140, speed)])
                self.assertLessEqual(self.service.status()['dog']['action']['remaining_s'], 1.0)
                self.service.dispatch('dog/stop', {})
                for _ in range(10):
                    self.service._tick()
                    self.clock.advance(.051)
                self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']

    def test_translation_rejects_a_tighter_autonomous_velocity_limit(self):
        self.ready()
        with patch.dict(transitions.LIMITS, {'vx': .05}):
            with self.assertRaises(control.ControlError) as caught:
                self.move()
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.nonzero(), [])
        self.assertTrue(self.service.status()['lease_active'])


    def test_backward_signed_axis_and_fault_clear_both_transports(self):
        self.ready()
        self.move('backward', speed=1.)
        self.service._tick()
        self.assertTrue(any(p[0:2] == (0x0140, -1.) for p in self.nonzero()))
        self.sink.packets.clear()
        self.sink.fail_codes.add(0x21010130)
        self.tick(.051, gait=4, motion=1)  # wrong gait aborts before next nonzero
        self.assertEqual(self.service.status()['dog']['action']['phase'], 'fault')
        self.assertEqual(self.nonzero(), [])
        for code in (0x21010130, 0x21010131, 0x21010135, 0x140, 0x145, 0x141):
            self.assertTrue(any(p[0] == code and p[1] == 0 for p in self.sink.packets), hex(code))

    def test_translation_after_manual_switch_reenters_autonomous_mode(self):
        self.ready()
        self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=False))
        self.service._tick()
        self.sink.packets.clear()
        self.move(seq=3)
        self.start_motion(0)
        codes = [packet[0] for packet in self.sink.packets]
        self.assertIn(0x21010C03, codes)
        self.assertNotIn(0x21010C02, codes)
        first_motion = next(index for index, packet in enumerate(self.sink.packets)
                            if packet[0] == 0x0140 and packet[1])
        self.assertLess(codes.index(0x21010C03), first_motion)
        self.assertTrue(any(p[0:2] == (0x0140, .1) for p in self.nonzero()))

    def test_drive_readiness_guard_stops_before_late_gait_feedback(self):
        self.ready()
        self.feedback(gait=4)
        self.move(preparation_timeout=30)
        self.service._tick()
        for _ in range(3):
            self.tick(elapsed=1, gait=4)
        self.tick(elapsed=.25, gait=0)
        state = self.service.status()
        self.assertEqual(state['dog']['action']['phase'], 'fault')
        self.assertIn('preparation', state['dog']['action']['reason'])
        self.assertFalse(state['lease_active'])
        self.assertEqual(self.nonzero(), [])

    def test_shorter_preparation_budget_expires_before_drive_readiness_guard(self):
        self.ready()
        self.feedback(gait=4)
        self.move(preparation_timeout=.125)
        self.service._tick()
        self.tick(elapsed=.125, gait=4)
        state = self.service.status()
        self.assertEqual(state['dog']['action']['phase'], 'timed_out')
        self.assertEqual(state['dog']['action']['reason'], 'preparation_timeout')
        self.assertFalse(state['lease_active'])
        self.assertEqual(self.nonzero(), [])

    def test_cancel_and_expiry_during_preparation_prevent_late_motion(self):
        for stop in ('dog/stop', 'expiry'):
            with self.subTest(stop=stop):
                clock = TestClock()
                service = hardware_service(clock)
                self.addCleanup(service.close)
                lease = service.dispatch('control/acquire', {'owner': 'test'})['lease']
                prepare_dog(service, clock, lease)
                service.dispatch('dog/set-autonomous', dict(lease=lease, seq=2, enabled=False))
                service._tick()
                service.dispatch('dog/action', dict(lease=lease, seq=3, name='forward', duration=1))
                service._tick()
                self.assertEqual(service.status()['dog']['velocity']['vx'], 0)
                if stop == 'expiry':
                    clock.advance(2.01)
                else:
                    service.dispatch(stop, {})
                for _ in range(5):
                    clock.advance(.21)
                    service._tick()
                status = service.status()
                self.assertEqual(status['dog']['action']['phase'], 'cancelled')
                self.assertEqual(status['dog']['velocity']['vx'], 0)
                self.assertFalse(status['lease_active'])


if __name__ == '__main__':
    unittest.main()
