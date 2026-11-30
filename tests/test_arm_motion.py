"""Exercise cancellation and the R5 worker protocol with synthetic transports."""
import io
import json
import math
import threading
import time
import unittest
from unittest import mock

from src.arm_gateway import ArmGateway
from src.arm_motion import ArmMotionGateway
from src.remote import arm_worker
from tests.test_arm_gateway import FakeProcess, STATE
from tests.test_r5_full_control import FakeTransport, finish


class ManualClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class TimedTransport(FakeTransport):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.samples = []

    def write_targets(self, targets, speed, acceleration=10):
        timestamp = self.clock()
        super().write_targets(targets, speed, acceleration)
        self.samples.append((timestamp, dict(targets)))


def wait_for_targets(transport, count):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if len(transport.targets) >= count:
            return
        time.sleep(.005)
    raise AssertionError('target was not submitted')


def wait_for_sample(transport, timestamp):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        for recorded_at, targets in transport.samples:
            if recorded_at == timestamp:
                return targets
        time.sleep(.005)
    raise AssertionError('target was not submitted at the requested time')


class SmoothTargetTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.transport = TimedTransport(self.clock)
        self.gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=self.transport)
        self.addCleanup(self.gateway.close)
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=12), .05, 1000)
        wait_for_targets(self.transport, 1)
        self.clock.now += .06
        self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.transport.targets.clear()
        self.transport.samples.clear()

    def test_action_eases_targets_at_both_ends_and_preserves_other_joints(self):
        operation = self.gateway.action({'b': 10}, 2, 1000, speed=10, acceleration=100)
        positions = [wait_for_sample(self.transport, self.clock.now)]
        for _ in range(4):
            self.clock.now += .5
            positions.append(wait_for_sample(self.transport, self.clock.now))
        self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.assertAlmostEqual(positions[1]['b'], 1.03515625)
        self.assertAlmostEqual(positions[2]['b'], 5)
        self.assertAlmostEqual(positions[3]['b'], 8.96484375)
        self.assertEqual(positions[4], dict(b=10, s=0, e=0, w=0, h=12))
        self.assertEqual(self.gateway.operation(operation['operation_id']).get('planned_duration'), 2)

    def test_planned_duration_respects_jog_speed_and_acceleration(self):
        operation = self.gateway.jog('s', 10, 5, 1000, acceleration=2)
        wait_for_targets(self.transport, 1)
        state = self.gateway.operation(operation['operation_id'])
        # Quintic ease has a peak normalized acceleration of 10/sqrt(3).
        self.assertAlmostEqual(state.get('planned_duration', 0), math.sqrt(50 / math.sqrt(3)))
        self.assertEqual(state['speed_deg_s'], 5)
        self.gateway.stop()
        self.assertEqual(finish(self.gateway, operation)['phase'], 'cancelled')

    def test_planned_duration_respects_requested_speed(self):
        operation = self.gateway.jog('s', 10, 5, 1000, acceleration=1000)
        wait_for_targets(self.transport, 1)
        state = self.gateway.operation(operation['operation_id'])
        self.assertEqual(state['duration'], 2)
        self.assertAlmostEqual(state['planned_duration'], 3.75)
        self.gateway.stop()
        self.assertEqual(finish(self.gateway, operation)['phase'], 'cancelled')

    def test_unspecified_action_speed_supports_the_planned_peak(self):
        operation = self.gateway.action({'b': 10}, 2, 1000, acceleration=100)
        wait_for_targets(self.transport, 1)
        state = self.gateway.operation(operation['operation_id'])
        self.assertEqual(state['planned_duration'], 2)
        self.assertAlmostEqual(state['controller_speed'], 9.375)
        self.assertAlmostEqual(self.transport.targets[0][1], 9.375)
        self.gateway.stop()
        self.assertEqual(finish(self.gateway, operation)['phase'], 'cancelled')

    def test_unrepresentable_planned_duration_faults_before_submitting_targets(self):
        operation = self.gateway.action({'b': 1e308}, 1, 1000, speed=1e-308)
        result = finish(self.gateway, operation)
        self.assertEqual(result['phase'], 'fault')
        self.assertEqual(result['writes'], 0)
        self.assertEqual(self.transport.targets, [])

    def test_cancel_during_stream_admits_no_more_targets(self):
        operation = self.gateway.action({'b': 10}, 2, 1000, speed=10, acceleration=100)
        wait_for_sample(self.transport, self.clock.now)
        self.clock.now += .5
        wait_for_sample(self.transport, self.clock.now)
        self.gateway.stop()
        self.assertEqual(finish(self.gateway, operation)['phase'], 'cancelled')
        count = len(self.transport.targets)
        self.clock.now += 10
        time.sleep(.12)
        self.assertEqual(len(self.transport.targets), count)


class MotionRaceTests(unittest.TestCase):
    def test_stop_during_in_flight_write_admits_no_further_writes(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingTransport(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                entered.set()
                release.wait(2)
                super().write_targets(targets, speed, acceleration)

        transport = BlockingTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(dict(b=90, s=0, e=0, w=0, h=20), 1, time.monotonic() + 2)
        self.assertTrue(entered.wait(1))
        self.assertEqual(gateway.stop()['phase'], 'stopping')
        release.set()
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'cancelled')
        self.assertEqual(result['hold_status'], 'unavailable')
        self.assertFalse(result['stop_verified'])
        self.assertEqual(len(transport.targets), 1)

    def test_lease_expiry_before_admission_prevents_target_submission(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        entered, release = threading.Event(), threading.Event()
        real_write = gateway._write
        def pending(*args):
            entered.set()
            release.wait(2)
            return real_write(*args)
        with mock.patch.object(gateway, '_write', side_effect=pending):
            operation = gateway.action(dict(b=0, s=0, e=0, w=0, h=20), .05, time.monotonic() + .05)
            self.assertTrue(entered.wait(1))
            time.sleep(.06)
            release.set()
            result = finish(gateway, operation)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.assertEqual(transport.targets, [])


class WorkerProtocolTests(unittest.TestCase):
    def test_worker_accepts_only_complete_validated_target_commands(self):
        targets = dict(b=10, s=20, e=30, w=40, h=50)
        requests = [
            {'id': 1, 'action': 'write_targets', 'targets': targets, 'speed': 25, 'acceleration': 12},
            {'id': 2, 'action': 'write_targets', 'targets': {'b': 1}, 'speed': 25, 'acceleration': 12},
            {'id': 3, 'action': 'send', 'T': 122},
        ]
        incoming = io.BytesIO(b''.join((json.dumps(row) + '\n').encode() for row in requests))
        outgoing = io.BytesIO()
        fake = mock.Mock()
        fake.write_targets.side_effect = lambda target, speed, acceleration: arm_worker.motion_targets(target, speed, acceleration)
        with mock.patch.object(arm_worker, 'SerialSession', return_value=fake):
            arm_worker.serve('/dev/testR5', incoming, outgoing)
        replies = [json.loads(line) for line in outgoing.getvalue().splitlines()]
        self.assertEqual([item['ok'] for item in replies], [True, False, False])
        fake.write_targets.assert_any_call(targets, 25, 12)

    def test_ssh_gateway_serializes_a_full_target_request(self):
        processes = []
        def responder(request):
            if request['action'] == 'read_state':
                return {'id': request['id'], 'ok': True, 'state': STATE}
            return {'id': request['id'], 'ok': True}
        def create(*args, **kwargs):
            process = FakeProcess(responder)
            processes.append(process)
            return process
        gateway = ArmGateway('/dev/testR5', host='robot')
        try:
            with mock.patch('src.arm_gateway.subprocess.Popen', side_effect=create):
                gateway.read_state()
                targets = dict(b=10, s=20, e=30, w=40, h=50)
                gateway.write_targets(targets, 25)
            self.assertEqual(processes[0].requests[-1]['targets'], targets)
            self.assertEqual(processes[0].requests[-1]['action'], 'write_targets')
        finally:
            gateway.close()
            for process in processes:
                process.terminate()
                process.wait(1)
                process.stdout.close()


if __name__ == '__main__':
    unittest.main()
