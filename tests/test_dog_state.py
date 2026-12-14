"""Check measured posture from the vendor datagram format."""
import struct
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.dog import state as dog_state
from tests.fixtures.control import (
    DatagramSink,
    ManualClock,
    captured_startup,
    legacy_state_packet,
    state_packet,
)


class DogStateTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.addCleanup(self.receiver.close)

    def accept(self, packet=None):
        self.receiver._accept_datagram(state_packet() if packet is None else packet,
                                       ('127.0.0.1', 50000))
        return self.receiver.snapshot()

    def test_malformed_state_invalidates_previous_sample_and_can_recover(self):
        valid = state_packet()
        malformed = [b'', valid[:3], valid[:11], valid[:-1], valid + b'\0',
                     struct.pack('<III', 0x0901, 200, 1) + valid[12:],
                     struct.pack('<III', 0x0901, 208, 0) + valid[12:],
                     state_packet(need_move=2), state_packet(basic=-1)]
        for packet in malformed:
            with self.subTest(length=len(packet), prefix=packet[:12]):
                self.assertTrue(self.accept()['standing'])
                state = self.accept(packet)
                self.assertFalse(state['observed'])
                self.assertFalse(state['motion_ready'])
                self.assertIsNone(state['age_s'])
                self.assertTrue(state['reason'])
        self.assertTrue(self.accept()['motion_ready'])

    def test_measured_vectors_follow_vendor_layouts_and_share_freshness(self):
        values = (12.5, -3.25, 90.0, 0.1, -0.2, 0.3,
                  1.0, 2.0, 3.0, 4.0, 5.0, 6.0,
                  0.7, -0.3, 0.12, -0.5, 0.4, -0.11)
        for make, offset in ((state_packet, 16), (legacy_state_packet, 8)):
            with self.subTest(layout=make.__name__):
                packet = bytearray(make())
                struct.pack_into('<18d', packet, 12 + offset, *values)
                state = self.accept(bytes(packet))
                self.assertEqual(state['orientation_deg'], {'roll': 12.5, 'pitch': -3.25, 'yaw': 90.0})
                self.assertEqual(state['angular_velocity_rad_s'], {'roll': 0.1, 'pitch': -0.2, 'yaw': 0.3})
                self.assertEqual(state['velocity_world'], {'vx': 0.7, 'vy': -0.3, 'yaw': 0.12})
                self.assertEqual(state['velocity_body'], {'vx': -0.5, 'vy': 0.4, 'yaw': -0.11})
                self.assertTrue(state['fresh'])
                self.clock.now += .501
                self.assertFalse(self.receiver.snapshot()['fresh'])


class StartupPostureTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.sink = DatagramSink()
        transport = patch.object(control.socket, 'socket', return_value=self.sink)
        transport.start()
        self.addCleanup(transport.stop)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'startup-test'})['lease']
        self.observe(captured_startup())

    def observe(self, packet):
        self.receiver._accept_datagram(packet, ('127.0.0.1', 43893))

    def toggles(self):
        return [p for p in self.sink.packets if p[0] == 0x21010202]

    def test_captured_startup_stands_once_and_requires_new_standing_feedback(self):
        feedback = self.receiver.snapshot()
        self.assertEqual(feedback.get('initialization'), 'awaiting_first_stand')
        self.assertEqual(feedback['posture'], 'unknown')
        self.assertFalse(feedback['motion_ready'])
        self.service.dispatch('dog/stand-up-if-not', dict(lease=self.lease, seq=1))
        self.service._tick()
        self.assertEqual(len(self.toggles()), 1)
        # The firmware clears its first-stand marker before physical completion.
        self.clock.advance(.21)
        self.observe(legacy_state_packet(basic=1))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'preparing')
        for _ in range(6):
            self.clock.advance(.21)
            self.service.dispatch('control/heartbeat', {'lease': self.lease})
            self.observe(legacy_state_packet(basic=6))
            self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'ready')
        self.assertEqual(len(self.toggles()), 1)
