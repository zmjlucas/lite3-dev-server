"""Timed actions exercise the real writer with a clock and a datagram sink."""
from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import _public_types as steps
from lite3.sdk._client import DevClient
from lite3.cli import main as cli
from lite3.server.control import service as control
from tests.fixtures.control import (
    DatagramSink,
    ManualClock,
    finish_stop,
    hardware_service,
    prepare_dog,
    state_packet,
)
from tests.fixtures.http_connection import ControlEndpoint


class DogActionTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.sink = DatagramSink()
        socket = control.socket.socket

        def socket_factory(*args, **kwargs):
            if args[:2] == (control.socket.AF_INET, control.socket.SOCK_DGRAM):
                return self.sink
            return socket(*args, **kwargs)

        patcher = patch.object(control.socket, 'socket', side_effect=socket_factory)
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

    def test_direction_actions_clear_axes_and_return_to_ready_under_one_owner(self):
        self.ready()
        seq = 1
        for name, vx, vy, yaw in (('move_forward', .1, 0, 0), ('move_backward', -.1, 0, 0),
                                  ('move_left', 0, .1, 0), ('move_right', 0, -.1, 0),
                                  ('turn_left', 0, 0, -.1), ('turn_right', 0, 0, .1)):
            with self.subTest(name=name):
                self.tick_after(0)
                self.service.dispatch('control/heartbeat', {'lease': self.lease})
                self.sink.packets.clear()
                seq += 1
                state = self.service.dispatch('dog/action', dict(
                    lease=self.lease, seq=seq, name=name, duration=1., speed=.1))
                self.assertEqual(state['dog']['action']['phase'], 'running')
                self.assertFalse(state['dog']['actions_enabled'])
                self.service._tick()
                self.assertEqual(self.service.status()['dog']['velocity'], dict(vx=vx, vy=vy, yaw=yaw))
                self.assertEqual({code: value for code, value, kind, _ in self.sink.packets if kind == 1},
                                 {0x0140: vx, 0x0145: vy, 0x0141: yaw})
                self.tick_after(.9, motion=1)
                self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
                self.tick_after(.1, motion=1)
                state = self.service.status()
                self.assertEqual(state['dog']['action']['phase'], 'completed')
                self.assertEqual(state['dog']['action']['remaining_s'], 0)
                self.assertEqual(state['dog']['velocity'], dict(vx=0, vy=0, yaw=0))
                self.assertTrue(state['lease_active'])
                self.assertEqual(state['dog']['phase'], 'ready')
                self.assertEqual({code: value for code, value, kind, _ in self.sink.packets if kind == 1},
                                 {0x0140: 0, 0x0145: 0, 0x0141: 0})

    def test_standing_owner_can_prepare_velocity_without_a_posture_command(self):
        lease = self.service.dispatch('control/acquire', {'owner': 'drive'})['lease']
        self.tick_after(0)
        self.service.dispatch('dog/prepare-drive', dict(lease=lease, seq=1))
        for _ in range(5):
            self.tick_after(.21)
        state = self.service.status()['dog']
        self.assertTrue(state['raw_velocity_ready'])
        self.assertIsNone(state['posture_action'])
        self.assertNotIn(0x21010202, [packet[0] for packet in self.sink.packets])
        self.service.dispatch('dog/velocity', dict(lease=lease, seq=2, vx=.1, vy=0, yaw=0, ttl=.3))
        self.tick_after(.05)
        self.assertEqual(self.nonzero()[-1][:2], (0x0140, .1))

    def test_transport_submits_timed_actions_and_read_their_results(self):
        endpoint = ControlEndpoint(self.service)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            for name, speed in (('move_forward', .1), ('move_backward', .1),
                                ('move_left', .1), ('move_right', .1), ('turn_left', .2), ('turn_right', .2)):
                with self.subTest(name=name), DevClient('http://127.0.0.1:8080') as client:
                    finish_stop(self.service, self.clock)
                    self.tick_after(0)
                    client.acquire()
                    client.stand_up_if_not()
                    for _ in range(6):
                        self.tick_after(.21)
                        if self.service.status()['dog']['actions_enabled']:
                            break
                        client.heartbeat()
                    state = client.dog_action(name, duration=.25)
                    action = state['dog']['action']
                    self.assertEqual((action['name'], action['speed']), (name, speed))
                    self.assertEqual(endpoint.bodies('dog/action')[-1]['duration'], .25)
                    self.service._tick()
                    self.tick_after(.25)
                    self.assertEqual(client.dog_action_status(action['id'])['phase'], 'completed')

    def test_lateral_cli_commands_reach_the_writer(self):
        endpoint = ControlEndpoint(self.service)
        request = endpoint.open

        def progress(message, timeout):
            if message.selector == '/api/status':
                finish_stop(self.service, self.clock)
            return request(message, timeout)

        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch.object(endpoint, 'open', side_effect=progress), \
                patch('lite3.sdk.managed._managed_execution._Execution.pause', side_effect=self.tick_after):
            for name, options, vy in (('move_left', [], .1), ('move_right', ['--speed', '.5'], -.5)):
                with self.subTest(name=name), redirect_stdout(io.StringIO()) as output:
                    finish_stop(self.service, self.clock)
                    self.tick_after(0)
                    self.sink.packets.clear()
                    code = cli.main(['--json', '--url', 'http://127.0.0.1:8080', 'dog', name, '--duration', '.2', '--execute'] + options)
                    self.assertEqual(code, 0, output.getvalue())
                    action = json.loads(output.getvalue())['result']['status']['dog']['action']
                    self.assertEqual((action['name'], action['phase']), (name, 'completed'))
                    self.assertEqual(self.nonzero()[-1][:2], (0x0145, vy))

    def test_lateral_limits_apply_before_dispatch(self):
        self.ready()
        for request in (dict(name='move_right', speed=.501, duration=1),
                        dict(name='move_left', speed=-.1, duration=1)):
            with self.assertRaises(control.ControlError) as error:
                self.service.dispatch('dog/action', dict(request, lease=self.lease, seq=2))
            self.assertEqual(error.exception.code, 'invalid_request')
        for vy in (-.501, .501):
            with self.assertRaises(control.ControlError) as error:
                self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=2, vx=0, vy=vy, yaw=0, ttl=.3))
            self.assertEqual(error.exception.code, 'invalid_request')
        self.assertFalse(self.nonzero())
        for seq, vy in enumerate((-.5, .5), 2):
            self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=seq, vx=0, vy=vy, yaw=0, ttl=.3))
            self.tick_after(.05)
            self.assertEqual(self.nonzero()[-1][:2], (0x0145, vy))

    def test_stale_feedback_stops_while_normal_walking_is_accepted(self):
        self.ready()
        self.service.dispatch('dog/action', dict(lease=self.lease, seq=2, name='move_forward', duration=5))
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
        self.batch({'name': 'move_forward', 'duration': .25, 'timeout': .25},
                   {'name': 'turn_left', 'duration': .125, 'timeout': .125, 'preparation_timeout': .0625})
        self.tick_after(.5)
        self.tick_after(.25)
        self.tick_after(.125)
        state = self.service.status()
        self.assertEqual([a['phase'] for a in state['dog']['sequence']['actions']], ['completed', 'completed'])
        self.assertTrue(state['lease_active'])
        self.assertNotIn(control.VOICE, [code for code, _, _, _ in self.sink.packets])

    def test_sequence_clears_the_previous_axis_before_each_change(self):
        self.batch(dict(name='turn_left', duration=.125),
                   dict(name='move_left', duration=.125),
                   dict(name='move_backward', duration=.125),
                   dict(name='move_right', speed=.5, duration=.125))
        for code, value in ((0x0141, -.2), (0x0145, .1), (0x0140, -.1), (0x0145, -.5)):
            self.sink.packets.clear()
            self.tick_after(.125)
            writes = [(cmd, v) for cmd, v, kind, _ in self.sink.packets if kind == 1]
            self.assertEqual(writes[-1], (code, value))
            self.assertEqual({cmd for cmd, v in writes[:-1] if v == 0}, {0x0140, 0x0141, 0x0145} - {code})
        self.tick_after(.125)
        self.assertEqual(self.service.status()['dog']['sequence']['phase'], 'completed')
        self.assertEqual(self.service.status()['dog']['velocity'], dict(vx=0, vy=0, yaw=0))

    def test_zero_speed_duration_starts_after_all_axes_are_cleared(self):
        self.batch(dict(name='move_left', duration=.125),
                   dict(name='move_left', speed=0, duration=.01),
                   dict(name='move_right', duration=.125))
        self.tick_after(.125)
        self.sink.packets.clear()
        with patch.object(self.sink, 'after_send', lambda code, value: self.clock.advance(.015)):
            self.tick_after(.125)
        writes = {code: value for code, value, kind, _ in self.sink.packets if kind == 1}
        self.assertEqual(writes, {0x0140: 0, 0x0145: 0, 0x0141: 0})
        hold = self.service.status()['dog']['sequence']['actions'][1]
        self.assertEqual(hold['phase'], 'running')
        self.assertAlmostEqual(hold['remaining_s'], .01)
        self.tick_after(.05)
        self.assertEqual(self.nonzero()[-1][:2], (0x0145, -.1))

    def test_preparation_expiry_preserves_active_id_and_sends_stop(self):
        active, queued = self.batch({'name': 'move_forward', 'duration': .5, 'preparation_timeout': .125},
                                    {'name': 'move_backward', 'duration': 1})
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
        self.service.dispatch('dog/action', dict(lease=self.lease, seq=3, name='move_forward', duration=1.))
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
        self.assertEqual(sdk.validate_dog_action('move_forward', speed=1.0).vx, 1.0)
        self.assertEqual(sdk.validate_dog_action('move_backward', speed=.75).vx, -.75)
        self.assertEqual(sdk.validate_dog_action('move_forward').vx, .1)
        self.assertEqual(sdk.validate_dog_action('move_forward', speed=0.0).vx, 0.0)
        self.assertEqual(sdk.validate_dog_action('move_left'), sdk.Velocity(0, .1, 0))
        self.assertEqual(sdk.validate_dog_action('move_right', .5), sdk.Velocity(0, -.5, 0))
        self.assertEqual(sdk.validate_dog_action('move_left', 0), sdk.Velocity(0, 0, 0))
        for speed in (-.01, .501, float('nan'), float('inf'), True):
            with self.subTest(lateral=speed), self.assertRaises(ValueError):
                steps.DogAction('move_left', speed=speed)
        for speed in (-.01, 1.01, float('nan'), float('inf'), True):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                steps.DogAction('move_forward', speed=speed)
        sdk.validate_velocity(vx=-1.0, vy=.5, yaw=-.3)
        sdk.VelocityParameters(vx=1.0, vy=-.5, yaw=.3)
        for axis, value in [('vx', 1.01), ('vy', .501), ('yaw', .301)]:
            for invalid in (value, -value, True):
                with self.subTest(axis=axis, value=invalid), self.assertRaises(ValueError):
                    sdk.validate_velocity(**{axis: invalid})
        with self.assertRaises(ValueError):
            sdk.validate_dog_action('move_left', .4, limits=sdk.VelocityLimits(1, .35, .3, .5))
