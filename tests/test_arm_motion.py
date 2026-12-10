"""Exercise cancellation and the R5 worker protocol with synthetic transports."""
import io
import json
import math
import threading
import time
import unittest
from unittest import mock

from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm import worker as arm_worker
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
        interval = mock.patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)
        interval = mock.patch('lite3.server.arm.motion.UPDATE_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)
        self.clock = ManualClock()
        self.transport = TimedTransport(self.clock)
        self.gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=self.transport)
        self.addCleanup(self.gateway.close)
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=12), 1000)
        wait_for_targets(self.transport, 1)
        self.clock.now += .06
        self.assertEqual(finish(self.gateway, operation)['phase'], 'completed')
        self.transport.targets.clear()
        self.transport.samples.clear()

    def test_action_eases_targets_at_both_ends_and_preserves_other_joints(self):
        try:
            operation = self.gateway.action({'b': 10}, lease_deadline=1000, speed=9.375,
                                            acceleration=100, interpolation='quintic')
        except TypeError as error:
            self.fail('An arm action must accept optional interpolation: {}'.format(error))
        positions = [wait_for_sample(self.transport, self.clock.now)]
        for _ in range(4):
            self.clock.now += .5
            positions.append(wait_for_sample(self.transport, self.clock.now))
        self.assertEqual(finish(self.gateway, operation)['phase'], 'completed')
        self.assertAlmostEqual(positions[1]['b'], 1.03515625)
        self.assertAlmostEqual(positions[2]['b'], 5)
        self.assertAlmostEqual(positions[3]['b'], 8.96484375)
        self.assertEqual(positions[4], dict(b=10, s=0, e=0, w=0, h=12))
        self.assertAlmostEqual(self.gateway.operation(operation['operation_id']).get('planned_duration'), 2)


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
        operation = gateway.action(dict(b=90, s=0, e=0, w=0, h=20), time.monotonic() + 2)
        self.assertTrue(entered.wait(1))
        self.assertEqual(gateway.stop()['phase'], 'stopping')
        release.set()
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'cancelled')
        self.assertEqual(result['hold_status'], 'unavailable')
        self.assertFalse(result['stop_verified'])
        self.assertEqual(len(transport.targets), 1)


class WorkerProtocolTests(unittest.TestCase):
    def test_feedback_accepts_a_reply_after_point_nine_seconds(self):
        clock = [100.]

        class SerialPort:
            def __init__(self):
                self.data = io.BytesIO(b'{"T":1051,"b":0,"s":-0.7853981633974483,"e":0,"w":0,"t":0,"move":0}\n')
                self.delayed = False

            def reset_input_buffer(self):
                pass

            def write(self, data):
                return len(data)

            def read(self, count):
                if not self.delayed:
                    self.delayed = True
                    clock[0] += .93
                    return b''
                return self.data.read(count)

        session = arm_worker.SerialSession('/dev/testR5')
        session._port = SerialPort()
        with mock.patch.object(arm_worker.time, 'monotonic', side_effect=lambda: clock[0]):
            try:
                state = session._query()
            except TimeoutError:
                self.fail('A feedback reply after 0.93 seconds must be accepted')
        self.assertAlmostEqual(state['position_deg']['s'], 45.)

    def test_feedback_converts_joints_to_public_degrees(self):
        class SerialPort:
            def __init__(self, frame):
                self.data = io.BytesIO(frame)
                self.requests = []

            def reset_input_buffer(self):
                pass

            def write(self, data):
                self.requests.append(data)
                return len(data)

            def read(self, count):
                return self.data.read(count)

        for shoulder, expected in ((-0.7853981633974483, 45),
                                   (0.5235987755982988, -30), (0, 0)):
            with self.subTest(shoulder=shoulder):
                frame = {'T': 1051, 'b': 0.5235987755982988, 's': shoulder,
                         'e': -0.7853981633974483, 'w': 1.0471975511965976, 't': -0.773126317, 'move': 0}
                port = SerialPort((json.dumps(frame) + '\n').encode())
                session = arm_worker.SerialSession('/dev/testR5')
                session._port = port
                state = session._query()
                self.assertEqual(port.requests, [b'{"T":105}\n'])
                self.assertEqual(set(state['position_deg']), set('bsewh'))
                for joint, degrees in (('b', 30), ('s', expected), ('e', -45),
                                       ('w', 60), ('h', -44.296875)):
                    self.assertAlmostEqual(state['position_deg'][joint], degrees, places=4)
                self.assertNotIn('gripper_position_deg', state)

    def test_feedback_requires_a_finite_gripper_value(self):
        class SerialPort:
            def __init__(self, value):
                frame = {'T': 1051, 'b': 0, 's': 0, 'e': 0, 'w': 0, 'move': 0}
                if value is not None:
                    frame['t'] = value
                self.data = io.BytesIO((json.dumps(frame) + '\n').encode())

            def reset_input_buffer(self):
                pass

            def write(self, data):
                return len(data)

            def read(self, count):
                return self.data.read(count)

        for value in (None, True, 'bad', math.nan, math.inf):
            with self.subTest(value=value):
                session = arm_worker.SerialSession('/dev/testR5')
                session._port = SerialPort(value)
                with self.assertRaises(ValueError):
                    session._query()

    def test_worker_accepts_only_complete_validated_target_commands(self):
        targets = dict(b=10, s=20, e=30, w=40, h=40)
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


if __name__ == '__main__':
    unittest.main()
