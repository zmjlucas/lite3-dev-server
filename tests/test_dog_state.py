"""Check measured posture from the vendor datagram format."""
import struct
import unittest

from lite3.server.dog import state as dog_state
from tests.test_control import TestClock


def state_packet(basic=6, motion=0, need_move=0):
    # Offsets derived independently from the vendor C++ header's native struct.
    payload = bytearray(208)
    struct.pack_into('<iii', payload, 0, basic, 0, 0)
    struct.pack_into('<18d', payload, 16, *([0.0] * 18))
    struct.pack_into('<i', payload, 172, motion)
    struct.pack_into('<d', payload, 176, 0.75)
    payload[188] = need_move
    struct.pack_into('<2d', payload, 192, 1.0, 2.0)
    return struct.pack('<III', 0x0901, 208, 1) + payload


def legacy_state_packet(basic=6, motion=0, need_move=0):
    # Vendor installed on sz0udr: pack(4), no policy field, 200-byte body.
    payload = bytearray(200)
    struct.pack_into('<ii', payload, 0, basic, 0)
    struct.pack_into('<18d', payload, 8, *([1.25] * 18))
    struct.pack_into('<i', payload, 164, motion)
    struct.pack_into('<d', payload, 168, 64.0)
    payload[180] = need_move
    struct.pack_into('<2d', payload, 184, 2.5, 0.45)
    return struct.pack('<III', 0x0901, 200, 1) + payload


class DogStateTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.addCleanup(self.receiver.close)

    def accept(self, packet=None):
        self.receiver._accept_datagram(state_packet() if packet is None else packet,
                                       ('127.0.0.1', 50000))
        return self.receiver.snapshot()

    def test_measured_standing_and_freshness_boundary(self):
        state = self.accept()
        self.assertEqual((state['basic_state'], state['gait_state'], state['motion_state']), (6, 0, 0))
        self.assertTrue(state['observed'])
        self.assertFalse(state['simulated'])
        self.assertTrue(state['fresh'])
        self.assertTrue(state['standing'])
        self.assertTrue(state['motion_ready'])
        self.assertIsNone(state['reason'])
        self.clock.now += 0.5
        self.assertTrue(self.receiver.snapshot()['motion_ready'])
        self.clock.now += 0.001
        stale = self.receiver.snapshot()
        self.assertTrue(stale['observed'])
        self.assertFalse(stale['fresh'])
        self.assertFalse(stale['standing'])
        self.assertFalse(stale['motion_ready'])
        self.assertAlmostEqual(stale['age_s'], 0.501)
        self.assertIn('stale', stale['reason'].lower())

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


    def test_both_layouts_preserve_posture_and_freshness_gates(self):
        for make in (state_packet, legacy_state_packet):
            for basic, motion, need_move, ready, standing in (
                    (6, 0, 0, True, True), (6, 1, 0, True, False),
                    (6, 0, 1, False, False), (98, 0, 0, False, False),
                    (6, 3, 0, False, False)):
                with self.subTest(layout=make.__name__, basic=basic, motion=motion, balance=need_move):
                    state = self.accept(make(basic, motion, need_move))
                    self.assertTrue(state['observed'], state['reason'])
                    self.assertEqual((state['motion_ready'], state['standing']), (ready, standing))
                    self.clock.now += .501
                    self.assertFalse(self.receiver.snapshot()['motion_ready'])

    def test_measured_vectors_follow_vendor_layouts_and_share_freshness(self):
        values = (12.5, -3.25, 90.0, 0.1, -0.2, 0.3,
                  1.0, 2.0, 3.0, 4.0, 5.0, 6.0,
                  0.7, -0.3, 0.12, -0.5, 0.4, -0.11)
        for make, offset in ((state_packet, 16), (legacy_state_packet, 8)):
            with self.subTest(layout=make.__name__):
                packet = bytearray(make())
                struct.pack_into('<18d', packet, 12 + offset, *values)
                state = self.accept(bytes(packet))
                self.assertIn('orientation_deg', state)
                self.assertEqual(state['orientation_deg'], {'roll': 12.5, 'pitch': -3.25, 'yaw': 90.0})
                self.assertEqual(state['angular_velocity_rad_s'], {'roll': 0.1, 'pitch': -0.2, 'yaw': 0.3})
                self.assertEqual(state['velocity_world'], {'vx': 0.7, 'vy': -0.3, 'yaw': 0.12})
                self.assertEqual(state['velocity_body'], {'vx': -0.5, 'vy': 0.4, 'yaw': -0.11})
                self.assertTrue(state['fresh'])
                self.clock.now += .501
                self.assertFalse(self.receiver.snapshot()['fresh'])

    def test_readonly_service_receives_dog_state(self):
        from lite3.server.main import development_services, parse_args

        options = parse_args(['--source', 'none', '--control-mode', 'readonly',
                              '--dog-host', '127.0.0.1'])
        service, arm = development_services(options)
        self.addCleanup(service.close)
        self.addCleanup(arm.close)
        self.assertIsNotNone(service._dog_state)
        service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 12345))
        self.assertEqual(service.snapshot()['dog']['feedback']['posture'], 'standing')


if __name__ == '__main__':
    unittest.main()
