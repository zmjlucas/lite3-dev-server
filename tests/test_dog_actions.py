"""Timed actions exercise the real writer with a clock and a datagram sink."""
import unittest
from unittest.mock import patch

from src import control, dog_state
from tests.test_control import Clock, DatagramSink, prepare_dog
from tests.test_dog_state import state_packet


class DogActionTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.service = control.ControlService(clock=self.clock, environment='dev', simulate=True)
        self.addCleanup(self.service.close)

    def ready(self, service=None):
        service = service or self.service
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
        if service._drive_stage is not None:
            for _ in range(3):
                self.clock.advance(.21)
                if service._dog_state is not None:
                    service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
                service.dispatch('control/heartbeat', {'lease': service._lease})
                service._tick()

    def test_direction_actions_map_to_native_axes_and_complete_with_stop(self):
        for name, vx, yaw in (('forward', .5, 0), ('backward', -.5, 0),
                              ('turn_left', 0, -.1), ('turn_right', 0, .1)):
            with self.subTest(name=name):
                lease = self.ready()
                state = self.action(lease, name=name)
                self.assertEqual(state['dog']['action']['phase'], 'running')
                self.assertFalse(state['dog']['actions_enabled'])
                self.start()
                self.assertEqual(self.service.status()['dog']['velocity'], dict(vx=vx, vy=0, yaw=yaw))
                self.clock.advance(.9)
                self.service.dispatch('control/heartbeat', {'lease': lease})
                self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
                self.clock.advance(.1)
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
            self.assertIn((0x21010130, 32767, 0, ('127.0.0.1', 43893)), sink.packets)
            self.clock.advance(.41)
            service._tick()
            self.assertEqual(service.status()['dog']['action']['phase'], 'fault')
            self.assertIn((control.VOICE, 0, 0, ('127.0.0.1', 43893)), sink.packets)

    def test_lookup_keeps_completed_action_after_a_successor_starts(self):
        first = self.action(self.ready())['dog']['action']
        self.start()
        self.clock.advance(1)
        self.service._tick()
        second = self.action(self.ready(), name='turn_left', speed=.2)['dog']['action']
        expected = dict(first, phase='completed', reason='duration_elapsed', remaining_s=0.0)
        self.assertEqual(self.service.dispatch('dog/action/status', {'id': first['id']}), expected)
        current = self.service.dispatch('dog/action/status', {'id': second['id']})
        self.assertEqual(current, second)
        self.assertEqual(current['phase'], 'running')
        self.assertEqual(self.service.status()['dog']['action'], second)
        current['name'] = 'backward'
        self.assertEqual(self.service.dispatch('dog/action/status', {'id': second['id']}), second)
        self.clock.advance(300)
        with self.assertRaises(control.ControlError) as caught:
            self.service.dispatch('dog/action/status', {'id': first['id']})
        self.assertEqual(caught.exception.code, 'not_found')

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

    def test_sequence_rejects_an_invalid_later_action_before_starting(self):
        lease = self.ready()
        request = {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
            {'name': 'forward', 'duration': .3},
            {'name': 'turn_left', 'speed': 9, 'duration': .4},
        ]}
        with self.assertRaises(control.ControlError) as caught:
            self.service.dispatch('dog/action/sequence', request)
        self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(self.service.status()['dog']['phase'], 'ready')
        self.assertIsNone(self.service.status()['dog']['action'])
        request['actions'][1]['speed'] = .2
        self.assertEqual(self.service.dispatch('dog/action/sequence', request)['dog']['phase'], 'moving')

    def test_sequence_feedback_loss_at_boundary_does_not_start_next_action(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            service.dispatch('dog/action/sequence', {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
                {'name': 'forward', 'duration': .5},
                {'name': 'turn_left', 'speed': .2, 'duration': .4},
            ]})
            self.start(service)
            self.clock.advance(.51)
            service._tick()
            state = service.status()
            self.assertFalse(state['lease_active'])
            self.assertEqual(state['dog']['sequence']['phase'], 'fault')
            self.assertEqual([item['phase'] for item in state['dog']['sequence']['actions']],
                             ['fault', 'queued'])
            self.assertNotIn((0x141, -.2, 1, ('127.0.0.1', 43893)), sink.packets)

    def test_sequence_lease_expiry_cancels_pending_motion(self):
        lease = self.ready()
        self.service.dispatch('dog/action/sequence', {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
            {'name': 'forward', 'duration': 5},
            {'name': 'backward', 'duration': 1},
        ]})
        self.service._tick()
        self.clock.advance(2.01)
        self.service._tick()
        state = self.service.status()
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'cancelled')
        self.assertEqual([item['phase'] for item in state['dog']['sequence']['actions']],
                         ['cancelled', 'queued'])

    def test_deadline_crossed_during_a_write_never_sends_the_old_velocity(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            service.dispatch('dog/action/sequence', {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
                {'name': 'forward', 'duration': .3},
                {'name': 'turn_left', 'speed': .2, 'duration': .4},
            ]})
            self.start(service)
            sink.packets.clear()
            self.clock.advance(.29)

            def cross_deadline(code, amount):
                if code == control.HEARTBEAT:
                    sink.after_send = None
                    self.clock.advance(.02)

            sink.after_send = cross_deadline
            service._tick()
            self.start(service)
            self.assertNotIn((0x21010130, 32767, 0, ('127.0.0.1', 43893)), sink.packets)
            self.assertIn((0x141, -.2, 1, ('127.0.0.1', 43893)), sink.packets)
            self.assertNotIn(control.VOICE, [packet[0] for packet in sink.packets])

    def test_axis_transition_clears_old_turn_before_a_short_forward_action(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            service.dispatch('dog/action/sequence', {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20, 'actions': [
                {'name': 'turn_left', 'speed': .2, 'duration': .3},
                {'name': 'forward', 'duration': .001},
                {'name': 'backward', 'duration': 1},
            ]})
            self.start(service)
            sink.packets.clear()
            self.clock.advance(.31)

            def slow_zero_axis(code, amount):
                if code in (0x140, 0x145, 0x141) and amount == 0:
                    self.clock.advance(.002)

            sink.after_send = slow_zero_axis
            self.start(service)
            forward = (0x21010130, 32767, 0, ('127.0.0.1', 43893))
            yaw_zero = (0x141, 0., 1, ('127.0.0.1', 43893))
            self.assertIn(forward, sink.packets)
            self.assertIn(yaw_zero, sink.packets[:sink.packets.index(forward)])

    def test_batch_remains_running_until_writer_has_sent_zero_velocity(self):
        lease = self.ready()
        self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
            'actions': [{'name': 'forward', 'duration': .3}],
        })
        self.start()
        self.clock.advance(.31)
        before_writer = self.service.status()
        self.assertEqual(before_writer['dog']['sequence']['phase'], 'running')
        self.assertEqual(before_writer['dog']['phase'], 'moving')
        self.service._tick()
        after_writer = self.service.status()
        self.assertEqual(after_writer['dog']['sequence']['phase'], 'completed')
        self.assertEqual(after_writer['dog']['phase'], 'ready')
        self.assertIsNotNone(after_writer['dog']['sequence']['zeroed_at'])

    def test_walking_continuation_requires_the_immediately_previous_batch_id(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            first = service.dispatch('dog/action/sequence', {
                'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
                'actions': [{'name': 'forward', 'duration': .1}],
            })['dog']['sequence']['id']
            self.start(service)
            self.clock.advance(.11)
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            service._tick()
            request = {'lease': lease, 'seq': 3, 'deadline_monotonic': self.clock() + 20,
                       'actions': [{'name': 'turn_left', 'speed': .1, 'duration': .1}]}
            with self.assertRaises(control.ControlError) as caught:
                service.dispatch('dog/action/sequence', request)
            self.assertEqual(caught.exception.code, 'conflict')
            request['continue_from'] = first
            self.assertEqual(service.dispatch('dog/action/sequence', request)['dog']['phase'], 'moving')

    def test_walking_continuation_expires_after_idle(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            first = service.dispatch('dog/action/sequence', {
                'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
                'actions': [{'name': 'forward', 'duration': .1}],
            })['dog']['sequence']['id']
            self.start(service)
            self.clock.advance(.11)
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            service._tick()
            self.clock.advance(1.0)
            service.dispatch('control/heartbeat', {'lease': lease})
            self.clock.advance(1.01)
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            with self.assertRaises(control.ControlError) as caught:
                service.dispatch('dog/action/sequence', {
                    'lease': lease, 'seq': 3, 'deadline_monotonic': self.clock() + 20,
                    'continue_from': first,
                    'actions': [{'name': 'turn_left', 'speed': .1, 'duration': .1}],
                })
            self.assertEqual(caught.exception.code, 'conflict')

    def test_continuation_window_is_rechecked_after_slow_validation(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            first = service.dispatch('dog/action/sequence', {
                'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
                'actions': [{'name': 'forward', 'duration': .1}],
            })['dog']['sequence']['id']
            self.start(service)
            self.clock.advance(.11)
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            service._tick()
            self.clock.advance(1.1)
            service.dispatch('control/heartbeat', {'lease': lease})
            feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
            original = control.action_velocity

            def slow_validate(*args):
                self.clock.advance(1.1)
                feedback._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
                return original(*args)

            with patch.object(control, 'action_velocity', side_effect=slow_validate):
                with self.assertRaises(control.ControlError) as caught:
                    service.dispatch('dog/action/sequence', {
                        'lease': lease, 'seq': 3, 'deadline_monotonic': self.clock() + 20,
                        'continue_from': first,
                        'actions': [{'name': 'turn_left', 'speed': .1, 'duration': .1}],
                    })
            self.assertEqual(caught.exception.code, 'conflict')

    def test_intervening_arm_motion_invalidates_walking_continuation(self):
        lease = self.ready()
        first = self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
            'actions': [{'name': 'forward', 'duration': .1}],
        })['dog']['sequence']['id']
        self.start()
        self.clock.advance(.11)
        self.service._tick()
        self.service.dispatch('arm/jog', {'lease': lease, 'seq': 3, 'joint': 'e',
                                          'delta': 2, 'speed': 1})
        original = control.feedback_status

        def walking(*args, **kwargs):
            feedback = original(*args, **kwargs)
            feedback.update(motion_state=1, standing=False, motion_ready=True, posture='unknown')
            return feedback

        with patch.object(control, 'feedback_status', side_effect=walking):
            with self.assertRaises(control.ControlError) as caught:
                self.service.dispatch('dog/action/sequence', {
                    'lease': lease, 'seq': 4, 'deadline_monotonic': self.clock() + 20,
                    'continue_from': first,
                    'actions': [{'name': 'turn_left', 'speed': .1, 'duration': .1}],
                })
        self.assertEqual(caught.exception.code, 'conflict')

    def test_server_deadline_stops_before_a_queued_successor(self):
        lease = self.ready()
        self.service.dispatch('dog/action/sequence', {
            'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + .2,
            'actions': [{'name': 'forward', 'duration': .3},
                        {'name': 'backward', 'duration': .1}],
        })
        self.service._tick()
        self.clock.advance(.21)
        self.service._tick()
        state = self.service.status()
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'fault')
        self.assertEqual([action['phase'] for action in state['dog']['sequence']['actions']],
                         ['fault', 'queued'])
        self.assertEqual(state['dog']['sequence']['actions'][0]['reason'], 'sequence_deadline_elapsed')

    def test_failed_zero_velocity_write_faults_the_batch(self):
        sink = DatagramSink()
        feedback = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=feedback)
        self.addCleanup(service.close)
        with patch.object(control.socket, 'socket', return_value=sink):
            lease = self.ready(service)
            feedback._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            service.dispatch('dog/action/sequence', {
                'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 20,
                'actions': [{'name': 'forward', 'duration': .1}],
            })
            self.start(service)
            sink.fail_codes.add(0x140)
            self.clock.advance(.11)
            service._tick()
            state = service.status()
            self.assertEqual(state['dog']['sequence']['phase'], 'fault')
            self.assertIsNone(state['dog']['sequence']['zeroed_at'])
            self.assertFalse(state['lease_active'])


if __name__ == '__main__':
    unittest.main()
