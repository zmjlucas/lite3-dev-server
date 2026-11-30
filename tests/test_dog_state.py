"""Check measured posture from the vendor datagram format."""
import struct
import unittest
from pathlib import Path

from src import dog_state
from tests.test_control import Clock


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
        self.clock = Clock()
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

    def test_captured_legacy_state_is_observed_without_enabling_unready_robot(self):
        # Captured passively on sz0udr on 2026-11-30, while ROS2 owned UDP 43897.
        packet = bytes.fromhex((Path(__file__).parent / 'fixtures' /
                                'dog-state-sz0udr-ipv4.hex').read_text())[28:]
        state = self.accept(packet)
        self.assertTrue(state['observed'], state['reason'])
        self.assertTrue(state['fresh'])
        self.assertEqual((state['basic_state'], state['gait_state'], state['motion_state']),
                         (98, 0, 0))
        self.assertFalse(state['motion_ready'])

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

    def test_legacy_size_mismatch_and_nonfinite_fields_are_rejected(self):
        valid = legacy_state_packet()
        malformed = [valid[:-1], valid + b'\0', legacy_state_packet(need_move=2),
                     struct.pack('<III', 0x0901, 208, 1) + valid[12:]]
        for offset in (8, 168, 184, 192):
            packet = bytearray(valid)
            struct.pack_into('<d', packet, 12 + offset, float('nan'))
            malformed.append(packet)
        for packet in malformed:
            self.assertTrue(self.accept(valid)['motion_ready'])
            self.assertFalse(self.accept(packet)['observed'])


if __name__ == '__main__':
    unittest.main()
