"""Timed actions exercise the real writer with a clock and a datagram sink."""
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.dog import state as dog_state
from tests.test_control import TestClock, DatagramSink, prepare_dog, hardware_service, finish_stop
from tests.test_dog_state import state_packet


class DogActionTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.sink = DatagramSink()
        patcher = patch.object(control.socket, 'socket', return_value=self.sink)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = hardware_service(self.clock)
        self.addCleanup(self.service.close)

    def ready(self, service=None):
        service = service or self.service
        finish_stop(service, self.clock)
        lease = service.dispatch('control/acquire', {'owner': 'actions'})['lease']
        prepare_dog(service, self.clock, lease)
        return lease

    def action(self, lease, service=None, **values):
        body = dict(lease=lease, seq=2, name='forward', duration=1.0)
        body.update(values)
        if body['name'] in ('turn_left', 'turn_right'):
            body.setdefault('speed', .1)
        return (service or self.service).dispatch('dog/action', body)

    def start(self, service=None):
        service = service or self.service
        service._tick()
        if not any(service.status()['dog']['velocity'].values()):
            for _ in range(3):
                self.clock.advance(.21)
                if service._dog_state is not None:
                    service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
                service.dispatch('control/heartbeat', {'lease': service._lease})
                service._tick()

    def test_translation_sends_signed_autonomous_velocity(self):
        for name, vx in (('forward', .1), ('backward', -.1)):
            with self.subTest(name=name):
                lease = self.ready()
                self.sink.packets.clear()
                self.action(lease, name=name)
                self.start()
                moving = [(code, value) for code, value, _, _ in self.sink.packets
                          if code in (0x21010130, 0x21010131, 0x21010135,
                                      0x0140, 0x0145, 0x0141) and value]
                self.service.dispatch('dog/stop', {})
                self.assertEqual(moving, [(0x0140, vx)])

    def test_numeric_translation_speed_is_sent_in_each_direction(self):
        for name, speed, vx in (('forward', 1.0, 1.0), ('backward', .75, -.75)):
            with self.subTest(name=name):
                lease = self.ready()
                self.sink.packets.clear()
                accepted = self.action(lease, name=name, speed=speed)
                self.start()
                moving = [(code, value) for code, value, _, _ in self.sink.packets
                          if code in (0x0140, 0x0145, 0x0141) and value]
                self.service.dispatch('dog/stop', {})
                self.assertEqual(accepted['dog']['action']['speed'], speed)
                self.assertEqual(moving, [(0x0140, vx)])

    def test_zero_speed_action_completes_after_its_duration(self):
        lease = self.ready()
        self.sink.packets.clear()
        self.action(lease, name='forward', speed=0.0, duration=.2)
        self.service._tick()
        self.clock.advance(.1)
        self.service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
        self.clock.advance(.11)
        self.service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.service._tick()
        state = self.service.status()
        self.assertEqual(state['dog']['action']['phase'], 'completed')
        self.assertFalse(state['lease_active'])
        self.assertFalse(any(value for code, value, _, _ in self.sink.packets
                             if code in (0x0140, 0x0145, 0x0141)))

    def test_zero_speed_sequence_advances_to_the_next_action(self):
        lease = self.ready()
        self.sink.packets.clear()
        self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 10,
            'actions': [{'name': 'forward', 'speed': 0., 'duration': .2},
                        {'name': 'backward', 'speed': .7, 'duration': .2}],
        })
        self.service._tick()
        self.clock.advance(.21)
        self.service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.service._tick()
        state = self.service.status()
        self.assertEqual([entry['phase'] for entry in state['dog']['sequence']['actions']],
                         ['completed', 'running'])
        self.assertIn((0x0140, -.7, 1, ('127.0.0.1', 43893)), self.sink.packets)
        self.clock.advance(.21)
        self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['sequence']['phase'], 'completed')
        self.assertTrue(self.service.status()['lease_active'])

    def test_raw_velocity_accepts_manufacturer_vx_boundaries(self):
        for vx in (-1.0, 1.0):
            with self.subTest(vx=vx):
                lease = self.ready()
                self.sink.packets.clear()
                self.service.dispatch('dog/velocity', {'lease': lease, 'seq': 2,
                                                      'vx': vx, 'vy': 0, 'yaw': 0, 'ttl': .3})
                self.clock.advance(.051)
                self.service._tick()
                moving = [(code, value) for code, value, _, _ in self.sink.packets
                          if code in (0x0140, 0x0145, 0x0141) and value]
                self.service.dispatch('dog/stop', {})
                self.assertEqual(moving, [(0x0140, vx)])

    def test_direction_actions_map_to_native_axes_and_complete_with_stop(self):
        for name, vx, yaw in (('forward', .1, 0), ('backward', -.1, 0),
                              ('turn_left', 0, -.1), ('turn_right', 0, .1)):
            with self.subTest(name=name):
                lease = self.ready()
                state = self.action(lease, name=name)
                self.assertEqual(state['dog']['action']['phase'], 'running')
                self.assertFalse(state['dog']['actions_enabled'])
                self.start()
                self.assertEqual(self.service.status()['dog']['velocity'], dict(vx=vx, vy=0, yaw=yaw))
                self.clock.advance(.9)
                self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
                self.service.dispatch('control/heartbeat', {'lease': lease})
                self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
                self.clock.advance(.1)
                self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
                self.service._tick()
                state = self.service.status()
                self.assertEqual(state['dog']['action']['phase'], 'completed')
                self.assertEqual(state['dog']['action']['remaining_s'], 0)
                self.assertEqual(state['dog']['velocity'], dict(vx=0, vy=0, yaw=0))
                self.assertFalse(state['lease_active'])

    def test_stale_feedback_stops_while_normal_walking_is_accepted(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            self.action(lease, service, duration=5)
            self.start(service)
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            self.clock.advance(.1)
            service._tick()
            self.assertIn((0x0140, .1, 1, ('127.0.0.1', 43893)), sink.packets)
            self.clock.advance(.41)
            service._tick()
            self.assertEqual(service.status()['dog']['action']['phase'], 'fault')
            self.assertIn((control.VOICE, 0, 0, ('127.0.0.1', 43893)), sink.packets)

    def test_stale_feedback_at_action_deadline_faults_and_stops(self):
        lease = self.ready()
        self.action(lease, duration=.5)
        self.start()
        for _ in range(9):
            self.clock.advance(.05)
            self.service._tick()
        state = self.service.status()
        self.assertTrue(state['dog']['feedback']['fresh'])
        self.assertEqual(state['dog']['action']['phase'], 'running')

        self.sink.packets.clear()
        self.clock.advance(.06)
        self.service._tick()
        state = self.service.status()
        self.assertFalse(state['dog']['feedback']['fresh'])
        self.assertEqual(state['dog']['action']['phase'], 'fault')
        self.assertEqual(state['dog']['action']['reason'], 'Dog state feedback is stale')
        self.assertFalse(state['lease_active'])
        self.assertIn((control.VOICE, 0, 0, ('127.0.0.1', 43893)), self.sink.packets)
        self.assertIn((0x0140, 0.0, 1, ('127.0.0.1', 43893)), self.sink.packets)


    def test_sequence_transitions_between_actions_with_one_lease(self):
        lease = self.ready()
        state = self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
                {'name': 'forward', 'duration': .3},
                {'name': 'turn_left', 'speed': .2, 'duration': .4},
            ],
        })
        sequence = state['dog']['sequence']
        first, second = sequence['actions']
        self.assertEqual((first['phase'], second['phase']), ('running', 'queued'))
        self.assertNotEqual(first['id'], second['id'])
        self.start()
        self.clock.advance(.31)
        self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
        self.start()
        state = self.service.status()
        self.assertTrue(state['lease_active'])
        self.assertEqual(state['dog']['phase'], 'moving')
        self.assertEqual(state['dog']['velocity'], {'vx': 0.0, 'vy': 0.0, 'yaw': -.2})
        self.assertEqual([item['phase'] for item in state['dog']['sequence']['actions']],
                         ['completed', 'running'])
        self.assertEqual(self.service.dispatch('dog/action/status', {'id': first['id']})['phase'],
                         'completed')
        self.clock.advance(.41)
        self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
        self.service._tick()
        state = self.service.status()
        self.assertEqual(state['dog']['sequence']['phase'], 'completed')
        self.assertEqual([item['phase'] for item in state['dog']['sequence']['actions']],
                         ['completed', 'completed'])
        self.assertEqual(state['dog']['velocity'], {'vx': 0.0, 'vy': 0.0, 'yaw': 0.0})
        self.assertEqual(state['dog']['phase'], 'ready')
        self.assertTrue(state['lease_active'])
        self.service.dispatch('control/release', {'lease': lease})
        self.assertFalse(self.service.status()['lease_active'])

    def test_translation_turn_translation_sequence_keeps_autonomous_outputs(self):
        lease = self.ready()
        self.sink.packets.clear()
        self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 10,
            'actions': [{'name': 'forward', 'speed': .7, 'duration': .1},
                        {'name': 'turn_left', 'speed': .2, 'duration': .1},
                        {'name': 'backward', 'speed': .4, 'duration': .1}],
        })
        self.service._tick()
        for _ in range(3):
            self.clock.advance(.11)
            self.service._dog_state._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            self.service.dispatch('control/heartbeat', {'lease': lease})
            self.service._tick()
        axes = [(code, value) for code, value, _, _ in self.sink.packets
                if code in (0x21010130, 0x21010131, 0x21010135, 0x0140, 0x0145, 0x0141)]
        nonzero = [(code, value) for code, value in axes if value]
        self.assertEqual(nonzero, [(0x0140, .7), (0x0141, -.2), (0x0140, -.4)])
        first_turn = axes.index((0x0141, -.2))
        backward = axes.index((0x0140, -.4))
        self.assertIn((0x0140, 0), axes[1:first_turn])
        self.assertIn((0x0141, 0), axes[first_turn + 1:backward])
        self.assertNotIn(0x21010C02, [packet[0] for packet in self.sink.packets])
        state = self.service.status()
        self.assertTrue(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'completed')
        self.assertEqual([entry['phase'] for entry in state['dog']['sequence']['actions']],
                         ['completed', 'completed', 'completed'])
        self.assertIsNotNone(state['dog']['sequence']['zeroed_at'])

    def test_stop_or_lease_expiry_cancels_active_translation_sequence(self):
        for interruption in ('stop', 'expiry'):
            with self.subTest(interruption=interruption):
                lease = self.ready()
                self.service.dispatch('dog/action/sequence', {
                    'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 10,
                    'actions': [{'name': 'backward', 'duration': 5},
                                {'name': 'turn_right', 'speed': .2, 'duration': 1}],
                })
                self.start()
                self.assertEqual(self.service.status()['dog']['velocity']['vx'], -.1)
                self.sink.packets.clear()
                if interruption == 'stop':
                    self.service.dispatch('dog/stop', {'lease': lease})
                else:
                    self.clock.advance(2.01)
                self.service._tick()
                state = self.service.status()
                self.assertFalse(state['lease_active'])
                self.assertEqual(state['dog']['sequence']['phase'], 'cancelled')
                self.assertEqual([entry['phase'] for entry in state['dog']['sequence']['actions']],
                                 ['cancelled', 'queued'])
                self.assertFalse(any(value for code, value, _, _ in self.sink.packets
                                     if code in (0x21010130, 0x21010131, 0x21010135,
                                                 0x0140, 0x0145, 0x0141)))


if __name__ == '__main__':
    unittest.main()
