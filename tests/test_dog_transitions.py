"""Dog transitions preserve guarded writes and sequence continuation."""
import threading
import unittest
from unittest.mock import patch

from src import control, dog_state
from tests.test_control import DatagramSink, TestClock, prepare_dog
from tests.test_dog_state import state_packet


class AdvancingClock(TestClock):
    step = .0001

    def __call__(self):
        value = self.now
        self.now += self.step
        return value


class DogTransitionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.sink = DatagramSink()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        socket_patch = patch.object(control.socket, 'socket', return_value=self.sink)
        socket_patch.start()
        self.addCleanup(socket_patch.stop)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1',
                                              dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'transition-test'})['lease']

    def observe(self, basic=6, motion=0):
        self.receiver._accept_datagram(state_packet(basic=basic, motion=motion), ('127.0.0.1', 50000))

    def ready(self):
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def start_sequence(self, seq=2, continue_from=None):
        body = {'lease': self.lease, 'seq': seq, 'deadline_monotonic': self.clock() + 10,
                'actions': [{'name': 'turn_left', 'speed': .2, 'duration': .2}]}
        if continue_from is not None:
            body['continue_from'] = continue_from
        return self.service.dispatch('dog/action/sequence', body)['dog']['sequence']

    def finish_sequence(self):
        sequence = self.start_sequence()
        self.service._tick()
        self.clock.advance(.21)
        self.observe(motion=1)
        self.service._tick()
        finished = self.service.status()['dog']['sequence']
        self.assertEqual(finished['id'], sequence['id'])
        self.assertEqual(finished['phase'], 'completed')
        self.assertIsNotNone(finished['zeroed_at'])
        return finished

    def test_completed_sequence_can_continue_with_walking_feedback(self):
        self.ready()
        finished = self.finish_sequence()
        self.assertTrue(self.service.status()['lease_active'])
        first_output = next(index for index, packet in enumerate(self.sink.packets)
                            if packet[0] == 0x0141 and packet[1] != 0)
        zeros = [(code, value) for code, value, _, _ in self.sink.packets[first_output + 1:] if value == 0]
        for code in (0x21010130, 0x21010131, 0x21010135, 0x0140, 0x0145, 0x0141):
            self.assertIn((code, 0), zeros)
        next_sequence = self.start_sequence(seq=3, continue_from=finished['id'])
        self.assertEqual(next_sequence['phase'], 'running')

    def test_speed_selection_invalidates_sequence_continuation(self):
        self.ready()
        finished = self.finish_sequence()
        self.service.dispatch('dog/set-speed', {'lease': self.lease, 'seq': 3, 'level': 'medium'})
        with self.assertRaises(control.ControlError) as caught:
            self.start_sequence(seq=4, continue_from=finished['id'])
        self.assertEqual(caught.exception.code, 'conflict')

    def test_sequence_continuation_expires_while_lease_is_kept_alive(self):
        self.ready()
        finished = self.finish_sequence()
        self.clock.advance(1.01)
        self.service.dispatch('control/heartbeat', {'lease': self.lease})
        self.clock.advance(1.01)
        self.observe(motion=1)
        with self.assertRaises(control.ControlError) as caught:
            self.start_sequence(seq=3, continue_from=finished['id'])
        self.assertEqual(caught.exception.code, 'conflict')
        self.assertTrue(self.service.status()['lease_active'])

    def test_accepted_arm_command_invalidates_sequence_continuation(self):
        simulated = control.ControlService(clock=self.clock, environment='dev', simulate=True)
        self.addCleanup(simulated.close)
        lease = simulated.dispatch('control/acquire', {'owner': 'arm-test'})['lease']
        prepare_dog(simulated, self.clock, lease)
        body = {'lease': lease, 'seq': 2, 'deadline_monotonic': self.clock() + 10,
                'actions': [{'name': 'turn_left', 'speed': .2, 'duration': .2}]}
        sequence = simulated.dispatch('dog/action/sequence', body)['dog']['sequence']
        simulated._tick()
        self.clock.advance(.21)
        simulated._tick()
        self.assertEqual(simulated.status()['dog']['sequence']['phase'], 'completed')
        simulated.dispatch('arm/jog', {'lease': lease, 'seq': 3, 'joint': 'b', 'delta': 1, 'speed': 1})
        body.update(seq=4, continue_from=sequence['id'])
        with self.assertRaises(control.ControlError) as caught:
            simulated.dispatch('dog/action/sequence', body)
        self.assertEqual(caught.exception.code, 'conflict')

    def test_failed_final_zero_write_faults_sequence_without_completion_time(self):
        self.ready()
        self.start_sequence()
        self.service._tick()
        self.clock.advance(.21)
        self.observe(motion=1)
        self.sink.fail_codes.add(0x0145)
        self.service._tick()
        status = self.service.status()
        self.assertFalse(status['lease_active'])
        self.assertEqual(status['dog']['sequence']['phase'], 'fault')
        self.assertIsNone(status['dog']['sequence']['zeroed_at'])

    def test_stop_during_one_output_prevents_later_nonzero_outputs(self):
        self.ready()
        self.service.dispatch('dog/velocity', {'lease': self.lease, 'seq': 2,
                                              'vx': .1, 'vy': .1, 'yaw': .1, 'ttl': .5})
        def stop_on_first_output(code, amount):
            if code == 0x0140 and amount:
                self.service.dispatch('dog/stop', {'lease': self.lease})
        self.sink.after_send = stop_on_first_output
        self.clock.advance(.05)
        self.service._tick()
        moving = [(code, value) for code, value, _, _ in self.sink.packets
                  if code in (0x0140, 0x0145, 0x0141) and value]
        self.assertEqual(moving, [(0x0140, .1)])
        self.assertFalse(self.service.status()['lease_active'])

    def advance_before_feedback_guard(self, seconds):
        entered = threading.Event()
        resume = threading.Event()
        original_guard = self.receiver.guarded_posture_send

        def delayed_guard(expected, send, destination=None):
            entered.set()
            if not resume.wait(1.0):
                raise RuntimeError('Timed out waiting to exercise the feedback guard')
            return original_guard(expected, send, destination)

        self.receiver.guarded_posture_send = delayed_guard
        worker = threading.Thread(target=self.service._tick)
        worker.start()
        try:
            self.assertTrue(entered.wait(1.0), 'Writer did not reach the feedback guard')
            self.clock.advance(seconds)
        finally:
            resume.set()
            worker.join(1.0)
        self.assertFalse(worker.is_alive())

    def test_lease_expiring_before_feedback_guard_prevents_posture_toggle(self):
        self.clock.advance(1.8)
        self.observe(basic=1)
        self.service.dispatch('dog/stand', {'lease': self.lease, 'seq': 1})
        self.advance_before_feedback_guard(.3)
        self.assertFalse(any(packet[0] == 0x21010202 for packet in self.sink.packets))
        self.assertFalse(self.service.status()['lease_active'])

    def test_posture_deadline_expiring_at_feedback_guard_prevents_toggle(self):
        self.observe(basic=1)
        self.service.dispatch('dog/stand', {'lease': self.lease, 'seq': 1})
        for _ in range(6):
            self.clock.advance(1.5)
            self.service.dispatch('control/heartbeat', {'lease': self.lease})
        self.clock.advance(.8)
        self.service.dispatch('control/heartbeat', {'lease': self.lease})
        self.observe(basic=1)
        self.advance_before_feedback_guard(.3)
        status = self.service.status()
        self.assertFalse(any(packet[0] == 0x21010202 for packet in self.sink.packets))
        self.assertFalse(status['lease_active'])
        self.assertEqual(status['dog']['posture_action']['phase'], 'fault')

    def test_simulation_flag_change_cannot_authorize_hardware_with_simulated_feedback(self):
        simulated = control.ControlService(clock=self.clock, environment='dev', simulate=True)
        self.addCleanup(simulated.close)
        lease = simulated.dispatch('control/acquire', {'owner': 'simulation-test'})['lease']
        prepare_dog(simulated, self.clock, lease)
        simulated.simulate = False
        with self.assertRaises(control.ControlError) as caught:
            simulated.dispatch('dog/velocity', {'lease': lease, 'seq': 2,
                                                'vx': .1, 'vy': 0, 'yaw': 0, 'ttl': .5})
        self.assertEqual(caught.exception.code, 'conflict')
        self.assertFalse(any(packet[0] == 0x0140 and packet[1] for packet in self.sink.packets))

    def test_snapshot_remaining_time_is_current_at_server_timestamp(self):
        clock = AdvancingClock()
        receiver = dog_state.DogStateReceiver('127.0.0.1', clock=clock)
        service = control.ControlService(clock=clock, dog_host='127.0.0.1', dog_state=receiver)
        self.addCleanup(service.close)
        lease = service.dispatch('control/acquire', {'owner': 'timestamp-test'})['lease']
        prepare_dog(service, clock, lease)
        sent_at = []

        def record_output(code, amount):
            if code == 0x0141 and amount:
                sent_at.append(clock())

        self.sink.after_send = record_output
        service.dispatch('dog/action', {'lease': lease, 'seq': 2, 'name': 'turn_left',
                                        'speed': .1, 'duration': 1.0})
        service._tick()
        self.assertEqual(len(sent_at), 1)
        status = service.snapshot()
        deadline = sent_at[0] + clock.step + 1.0
        self.assertLessEqual(status['dog']['action']['remaining_s'],
                             deadline - status['server_monotonic'] + 1e-9)


if __name__ == '__main__':
    unittest.main()
