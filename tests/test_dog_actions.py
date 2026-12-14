"""Timed actions exercise the real writer with a clock and a datagram sink."""
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.server.control import service as control
from tests.fixtures.control import (
    DatagramSink,
    ManualClock,
    finish_stop,
    hardware_service,
    prepare_dog,
    state_packet,
)


class DogActionTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.sink = DatagramSink()
        patcher = patch.object(control.socket, 'socket', return_value=self.sink)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = hardware_service(self.clock)
        self.addCleanup(self.service.close)

    def ready(self):
        finish_stop(self.service, self.clock)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'actions'})['lease']
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def tick_after(self, seconds, motion=0):
        self.clock.advance(seconds)
        self.service._dog_state._accept_datagram(state_packet(motion=motion), ('127.0.0.1', 50000))
        self.service._tick()

    def test_direction_actions_map_to_native_axes_and_complete_with_stop(self):
        for name, vx, yaw in (('forward', .1, 0), ('backward', -.1, 0),
                              ('turn_left', 0, -.1), ('turn_right', 0, .1)):
            with self.subTest(name=name):
                self.ready()
                state = self.service.dispatch('dog/action', dict(
                    lease=self.lease, seq=2, name=name, duration=1., speed=.1))
                self.assertEqual(state['dog']['action']['phase'], 'running')
                self.assertFalse(state['dog']['actions_enabled'])
                self.service._tick()
                self.assertEqual(self.service.status()['dog']['velocity'], dict(vx=vx, vy=0, yaw=yaw))
                self.tick_after(.9, motion=1)
                self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
                self.tick_after(.1, motion=1)
                state = self.service.status()
                self.assertEqual(state['dog']['action']['phase'], 'completed')
                self.assertEqual(state['dog']['action']['remaining_s'], 0)
                self.assertEqual(state['dog']['velocity'], dict(vx=0, vy=0, yaw=0))
                self.assertFalse(state['lease_active'])

    def test_stale_feedback_stops_while_normal_walking_is_accepted(self):
        self.ready()
        self.service.dispatch('dog/action', dict(lease=self.lease, seq=2, name='forward', duration=5))
        self.service._tick()
        self.tick_after(.1, motion=1)
        self.assertIn((0x0140, .1, 1, ('127.0.0.1', 43893)), self.sink.packets)
        self.clock.advance(.51)
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['action']['phase'], 'fault')
        self.assertFalse(self.service.status()['lease_active'])
        self.assertIn((control.VOICE, 0, 0, ('127.0.0.1', 43893)), self.sink.packets)

    def batch(self, *actions):
        self.ready()
        return self.service.dispatch('dog/action/sequence', {
            'lease': self.lease, 'seq': 2, 'actions': list(actions),
        })['dog']['sequence']['actions']

    def test_each_entry_gets_its_own_budgets_and_duration_wins_a_tie(self):
        self.batch({'name': 'forward', 'duration': .25, 'timeout': .25},
                   {'name': 'turn_left', 'duration': .125, 'timeout': .125, 'preparation_timeout': .0625})
        self.tick_after(.5)
        self.tick_after(.25)
        self.tick_after(.125)
        state = self.service.status()
        self.assertEqual([a['phase'] for a in state['dog']['sequence']['actions']], ['completed', 'completed'])
        self.assertTrue(state['lease_active'])
        self.assertNotIn(control.VOICE, [code for code, _, _, _ in self.sink.packets])

    def test_preparation_expiry_preserves_active_id_and_sends_stop(self):
        active, queued = self.batch({'name': 'forward', 'duration': .5, 'preparation_timeout': .125},
                                    {'name': 'backward', 'duration': 1})
        self.tick_after(.125)
        state = self.service.status()
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'timed_out')
        action = self.service.dispatch('dog/action/status', {'id': active['id']})
        self.assertEqual((action['phase'], action['reason']), ('timed_out', 'preparation_timeout'))
        self.assertEqual(state['dog']['sequence']['actions'][1], queued)
        self.assertIn(control.VOICE, [code for code, _, _, _ in self.sink.packets])
        self.assertFalse(any(code == 0x0140 and value for code, value, _, _ in self.sink.packets))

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

    def test_translation_after_manual_switch_reenters_autonomous_mode(self):
        self.ready()
        self.service.dispatch('dog/set-autonomous', dict(lease=self.lease, seq=2, enabled=False))
        self.service._tick()
        self.sink.packets.clear()
        self.service.dispatch('dog/action', dict(lease=self.lease, seq=3, name='forward', duration=1.))
        self.service._tick()
        for _ in range(4):
            self.tick_after(.21)
        codes = [packet[0] for packet in self.sink.packets]
        self.assertIn(0x21010C03, codes)
        self.assertNotIn(0x21010C02, codes)
        first_motion = next(index for index, packet in enumerate(self.sink.packets)
                            if packet[0] == 0x0140 and packet[1])
        self.assertLess(codes.index(0x21010C03), first_motion)
        self.assertTrue(any(p[0:2] == (0x0140, .1) for p in self.nonzero()))


class DogSpeedValidationTests(unittest.TestCase):
    def test_sdk_accepts_numeric_translation_speeds_and_rejects_invalid_inputs(self):
        self.assertEqual(sdk.validate_dog_action('forward', speed=1.0).vx, 1.0)
        self.assertEqual(sdk.validate_dog_action('backward', speed=.75).vx, -.75)
        self.assertEqual(sdk.validate_dog_action('forward').vx, .1)
        self.assertEqual(sdk.validate_dog_action('forward', speed=0.0).vx, 0.0)
        for speed in (-.01, 1.01, float('nan'), float('inf'), True):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                sdk.DogAction('forward', speed=speed)
        sdk.validate_velocity(vx=-1.0)
        sdk.validate_velocity(vx=1.0)
        with self.assertRaises(ValueError):
            sdk.validate_velocity(vx=1.01)
