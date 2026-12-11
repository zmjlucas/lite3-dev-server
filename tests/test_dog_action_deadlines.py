"""Dog action and preparation limits on the shared control writer."""
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from tests.test_control import DatagramSink, TestClock, hardware_service, prepare_dog
from tests.test_dog_state import state_packet


class DogActionDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.sink = DatagramSink()
        sockets = patch.object(control.socket, 'socket', return_value=self.sink)
        sockets.start()
        self.addCleanup(sockets.stop)
        self.service = hardware_service(self.clock)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'deadline-test'})['lease']
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def batch(self, *actions):
        return self.service.dispatch('dog/action/sequence', {
            'lease': self.lease, 'seq': 2, 'actions': list(actions),
        })['dog']['sequence']['actions']

    def tick_after(self, seconds):
        self.clock.advance(seconds)
        self.service._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.service._tick()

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

    def test_action_timeout_stops_before_next_entry_even_after_duration_passes(self):
        active, queued = self.batch({'name': 'forward', 'duration': .25, 'timeout': .125},
                                    {'name': 'turn_right', 'duration': 1})
        self.tick_after(0)
        self.tick_after(.3)
        state = self.service.status()
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'timed_out')
        action = self.service.dispatch('dog/action/status', {'id': active['id']})
        self.assertEqual((action['phase'], action['reason']), ('timed_out', 'action_timeout'))
        self.assertEqual(state['dog']['sequence']['actions'][1], queued)
        self.assertIn(control.VOICE, [code for code, _, _, _ in self.sink.packets])
        self.assertFalse(any(code == 0x0141 and value for code, value, _, _ in self.sink.packets))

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

    def test_slow_first_velocity_write_counts_against_action_timeout(self):
        active, queued = self.batch({'name': 'forward', 'duration': 1, 'timeout': .02},
                                    {'name': 'backward', 'duration': 1})

        def delay_write(code, value):
            if code == 0x0140 and value > 0:
                self.clock.advance(.03)

        self.sink.after_send = delay_write
        self.tick_after(0)
        state = self.service.status()
        action = state['dog']['action']
        self.assertEqual((action['id'], action['phase'], action['reason']),
                         (active['id'], 'timed_out', 'action_timeout'))
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['actions'][1], queued)

    def test_single_action_timeout_starts_at_first_zero_output(self):
        action = self.service.dispatch('dog/action', {'lease': self.lease, 'seq': 2, 'name': 'forward',
                                      'speed': 0, 'duration': 1, 'timeout': .125,
                                      'preparation_timeout': 1})['dog']['action']
        self.tick_after(.5)
        self.assertEqual(self.service.status()['dog']['action']['phase'], 'running')
        self.tick_after(.125)
        state = self.service.status()
        self.assertFalse(state['lease_active'])
        result = self.service.dispatch('dog/action/status', {'id': action['id']})
        self.assertEqual((result['phase'], result['reason']), ('timed_out', 'action_timeout'))

    def test_invalid_timeout_on_a_later_entry_rejects_the_whole_batch(self):
        for field in ('timeout', 'preparation_timeout'):
            for value in (0, -1, float('inf'), float('nan'), True, '1', None, 10 ** 400):
                with self.subTest(field=field, value=value):
                    with self.assertRaises(control.ControlError) as failure:
                        self.batch({'name': 'forward', 'duration': 1},
                                   {'name': 'backward', 'duration': 1, field: value})
                    self.assertEqual(failure.exception.code, 'invalid_request')
                    self.assertIn(field, str(failure.exception))
        self.assertIsNone(self.service.status()['dog']['action'])
