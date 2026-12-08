"""Controller feedback determines completion of R5 target operations."""
from collections import deque
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.arm.gateway import cached_feedback
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from tests.test_r5_full_control import FakeTransport, finish


class FeedbackTransport(FakeTransport):
    def __init__(self, samples):
        super().__init__()
        self.samples = deque(samples)
        self.last_sample = None
        self.reads = 0

    def read_state(self):
        self.reads += 1
        if self.samples:
            self.last_sample = self.samples.popleft()
        return {'position_deg': dict(self.last_sample), 'observed': True,
                'motion_enabled': True, 'reason': None}


def pose(h, e=0):
    return {'b': 0., 's': 0., 'e': e, 'w': 0., 'h': h}


class ArmFeedbackCompletionTests(unittest.TestCase):
    def setUp(self):
        interval = patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)

    def gateway(self, transport):
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        return gateway

    def test_converted_shoulder_feedback_completes_target(self):
        class SerialPort:
            def __init__(self):
                self.writes = []

            def reset_input_buffer(self):
                self.data = io.BytesIO(
                    b'{"T":1051,"b":0,"s":-0.863631183998495,"e":0,"w":0,"t":0}\n')

            def write(self, data):
                self.writes.append(json.loads(data))
                return len(data)

            def read(self, count):
                return self.data.read(count)

            def close(self):
                pass

        port = SerialPort()
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = self.gateway(session)
        with patch('lite3.server.arm.motion.VERIFY_TIMEOUT', .08):
            operation = gateway.action(dict(b=0, s=45, e=0, w=0, h=0), time.monotonic() + 2)
            result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertAlmostEqual(result['observed_position_deg']['s'], 49.482421899)
        self.assertEqual(result['tolerance_deg'], 5.)
        self.assertFalse(result['stop_verified'])
        commands = [message for message in port.writes if message['T'] == 122]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]['s'], 45)

    def test_default_tolerance_waits_for_two_in_range_samples(self):
        transport = FeedbackTransport([pose(-39), pose(-40), pose(-40)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertGreaterEqual(transport.reads, 3)
        self.assertEqual(result['tolerance_deg'], 5.)
        self.assertEqual(result['observed_position_deg']['h'], -40.)
        self.assertFalse(result['stop_verified'])

    def test_custom_tolerance_must_be_met_before_completion(self):
        transport = FeedbackTransport([pose(-44.4), pose(-44.6), pose(-44.6)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + 2, tolerance=.5)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertGreaterEqual(transport.reads, 3)
        self.assertEqual(result['tolerance_deg'], .5)
        self.assertEqual(result['observed_position_deg']['h'], -44.6)

    def test_two_samples_within_tolerance_can_be_on_opposite_sides(self):
        transport = FeedbackTransport([pose(-44.4), pose(-45.6)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 2)

    def test_completion_accepts_feedback_received_after_point_nine_seconds(self):
        class TestClock:
            offset = 0.

            def __call__(self):
                return time.monotonic() + self.offset

        class SlowTransport(FeedbackTransport):
            def read_state(self):
                clock.offset += .93
                return super().read_state()

        clock = TestClock()
        transport = SlowTransport([pose(-45)])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        with patch('lite3.server.arm.motion.VERIFY_TIMEOUT', 5):
            operation = gateway.action(pose(-45), clock() + 10)
            result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 2)
        self.assertFalse(result['stop_verified'])

    def test_cached_feedback_marks_a_slow_read_fresh_until_its_age_limit(self):
        sample = {'position_deg': pose(-45), 'sample_monotonic': 10.}
        self.assertTrue(cached_feedback(sample, 'local_serial', 10.93, True)['fresh'])
        self.assertFalse(cached_feedback(sample, 'local_serial', 12.1, True)['fresh'])
        self.assertFalse(cached_feedback(sample, 'local_serial', 10.93, False)['fresh'])

    def test_stale_feedback_cannot_complete_and_interrupts_consecutive_samples(self):
        class TestClock:
            offset = 0.

            def __call__(self):
                return time.monotonic() + self.offset

        class DelayedTransport(FeedbackTransport):
            def __init__(self, clock, delays):
                super().__init__([pose(-45)])
                self.clock, self.delays = clock, deque(delays)

            def read_state(self):
                delay = self.delays.popleft() if len(self.delays) > 1 else self.delays[0]
                self.clock.offset += delay
                return super().read_state()

        clock = TestClock()
        transport = DelayedTransport(clock, [2.1])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(pose(-45), clock() + 10)
        result = finish(gateway, operation)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.assertIsNone(result['observed_position_deg'])

        clock = TestClock()
        transport = DelayedTransport(clock, [0, 2.1, 0, 0])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(pose(-45), clock() + 10)
        self.assertEqual(finish(gateway, operation)['phase'], 'completed')
        self.assertEqual(transport.reads, 4)

    def test_partial_action_checks_the_requested_joint(self):
        transport = FeedbackTransport([pose(0), pose(0),
                                       pose(-44.296875, e=2.285156), pose(-44.296875, e=2.285156)])
        gateway = self.gateway(transport)
        initial = gateway.action(pose(0), time.monotonic() + 2)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        operation = gateway.action({'h': -45}, time.monotonic() + 2,
                                   speed=359, acceleration=1000000, tolerance=1)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(result['observed_position_deg']['e'], 2.285156)
        self.assertEqual(result['observed_position_deg']['h'], -44.296875)

    def test_direct_action_can_complete_after_thirty_seconds(self):
        clock = [100.]
        entered, release = threading.Event(), threading.Event()

        class SlowFeedback(FeedbackTransport):
            def read_state(self):
                sample = super().read_state()
                if self.reads == 1:
                    entered.set()
                    release.wait(1)
                return sample

        transport = SlowFeedback([pose(0), pose(-45), pose(-45)])
        gateway = ArmMotionGateway('/dev/testR5', clock=lambda: clock[0], transport=transport)
        self.addCleanup(gateway.close)
        self.addCleanup(release.set)
        operation = gateway.action(pose(-45), 1000)
        self.assertTrue(entered.wait(.5))
        clock[0] += 31
        release.set()
        result = finish(gateway, operation, timeout=1)
        self.assertEqual(result['phase'], 'completed', result)
        self.assertGreaterEqual(transport.reads, 3)

    def test_verification_timeout_reports_out_of_tolerance(self):
        transport = FeedbackTransport([pose(0), pose(0), pose(-.8)])
        gateway = self.gateway(transport)
        with patch('lite3.server.arm.motion.VERIFY_TIMEOUT', .08, create=True), \
                patch('lite3.server.arm.motion.VERIFY_INTERVAL', .01, create=True):
            initial = gateway.action(pose(0), time.monotonic() + 2)
            self.assertEqual(finish(gateway, initial)['phase'], 'completed')
            operation = gateway.action({'h': -1}, time.monotonic() + 2, speed=359,
                                       acceleration=1000000, tolerance=.1, interpolation='quintic')
            result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'commanded_out_of_tolerance')
        self.assertIn('tolerance', result['reason'])
        self.assertEqual(result['observed_position_deg']['h'], -.8)

    def test_stop_during_feedback_read_never_reports_completed(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingTransport(FeedbackTransport):
            def read_state(self):
                entered.set()
                release.wait(2)
                return super().read_state()

        transport = BlockingTransport([pose(-45)])
        gateway = self.gateway(transport)
        self.addCleanup(release.set)
        operation = gateway.action(pose(-45), time.monotonic() + 2)
        self.assertTrue(entered.wait(.5), 'completion must read feedback')
        self.assertEqual(gateway.stop()['phase'], 'stopping')
        release.set()
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'cancelled')

    def test_missing_or_invalid_feedback_faults_without_completion(self):
        for sample in ({'b': 0, 's': 0, 'e': 0, 'w': 0}, pose(float('nan'))):
            with self.subTest(sample=sample):
                transport = FeedbackTransport([sample])
                gateway = self.gateway(transport)
                operation = gateway.action(pose(-45), time.monotonic() + 2)
                result = finish(gateway, operation)
                self.assertEqual(result['phase'], 'fault')
                self.assertIsNone(result['observed_position_deg'])
                self.assertTrue(gateway.status()['reconnect_required'])


if __name__ == '__main__':
    unittest.main()
