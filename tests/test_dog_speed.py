"""Gear-selected movement exercises real guards and wire bytes without a robot."""
import struct
import unittest
from unittest.mock import patch

from src import control, dog_state
from tests.test_control import Clock, DatagramSink, prepare_dog
from tests.test_dog_state import state_packet


class DogSpeedTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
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

    def select(self, level, seq=2):
        return self.service.dispatch('dog/set-speed', {'lease': self.lease, 'seq': seq, 'level': level})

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


    def test_all_gears_prepare_and_drive_full_axis_with_nominal_result(self):
        for level, gait, command, nominal in (('low', 0, 0x21010300, .5),
                                               ('medium', 4, 0x21010307, 1.3),
                                               ('high', 5, 0x21010303, 2.5)):
            with self.subTest(level=level):
                self.ready()
                self.select(level)
                state = self.move()
                self.assertEqual(state['dog']['action']['speed'], nominal)
                self.assertEqual(state['dog']['action']['speed_level'], level)
                self.assertEqual(state['dog']['velocity']['vx'], 0)
                self.start_motion(gait)
                codes = [p[0] for p in self.sink.packets]
                self.assertIn(command, codes)
                self.assertIn(0x21010C02, codes)
                self.assertTrue(any(p[0:3] == (0x21010130, 32767, 0) for p in self.nonzero()))
                self.assertFalse(any(p[0] == 0x140 and p[1] for p in self.sink.packets))
                self.assertLessEqual(self.service.status()['dog']['action']['remaining_s'], 1.0)
                self.service.dispatch('dog/stop', {})
                for _ in range(10):
                    self.service._tick()
                    self.clock.advance(.051)
                self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']


    def test_backward_signed_axis_and_fault_clear_both_transports(self):
        self.ready()
        self.select('high')
        self.move('backward')
        self.start_motion(5)
        self.assertTrue(any(p[0:3] == (0x21010130, 0xffff8001, 0) for p in self.nonzero()))
        self.sink.packets.clear()
        self.sink.fail_codes.add(0x21010130)
        self.tick(.051, gait=0, motion=1)  # wrong gait aborts before next nonzero
        self.assertEqual(self.service.status()['dog']['action']['phase'], 'fault')
        self.assertEqual(self.nonzero(), [])
        for code in (0x21010130, 0x21010131, 0x21010135, 0x140, 0x145, 0x141):
            self.assertTrue(any(p[0] == code and p[1] == 0 for p in self.sink.packets), hex(code))

    def test_cancel_and_expiry_during_preparation_prevent_late_motion(self):
        for stop in ('dog/stop', 'expiry'):
            with self.subTest(stop=stop):
                clock = Clock()
                service = control.ControlService(clock=clock, environment='dev', simulate=True)
                self.addCleanup(service.close)
                lease = service.dispatch('control/acquire', {'owner': 'test'})['lease']
                prepare_dog(service, clock, lease)
                service.dispatch('dog/action', dict(lease=lease, seq=2, name='forward', duration=1))
                service._tick()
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
