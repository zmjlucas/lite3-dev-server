"""Controller feedback determines completion of R5 target operations."""
from collections import deque
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.arm.motion import ArmMotionGateway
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

    def test_default_tolerance_waits_for_two_in_range_samples(self):
        transport = FeedbackTransport([pose(-39), pose(-40), pose(-40)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), .01, time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertGreaterEqual(transport.reads, 3)
        self.assertEqual(result['tolerance_deg'], 5.)
        self.assertEqual(result['observed_position_deg']['h'], -40.)
        self.assertFalse(result['stop_verified'])

    def test_custom_tolerance_must_be_met_before_completion(self):
        transport = FeedbackTransport([pose(-44.4), pose(-44.6), pose(-44.6)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), .01, time.monotonic() + 2, tolerance=.5)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertGreaterEqual(transport.reads, 3)
        self.assertEqual(result['tolerance_deg'], .5)
        self.assertEqual(result['observed_position_deg']['h'], -44.6)

    def test_two_samples_within_tolerance_can_be_on_opposite_sides(self):
        transport = FeedbackTransport([pose(-44.4), pose(-45.6)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), .01, time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 2)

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
        transport = DelayedTransport(clock, [.3])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        with patch('lite3.server.arm.motion.VERIFY_TIMEOUT', .8):
            operation = gateway.action(pose(-45), .01, clock() + 3)
            result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'commanded_out_of_tolerance')
        self.assertIsNone(result['observed_position_deg'])

        clock = TestClock()
        transport = DelayedTransport(clock, [0, .3, 0, 0])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(pose(-45), .01, clock() + 3)
        self.assertEqual(finish(gateway, operation)['phase'], 'completed')
        self.assertEqual(transport.reads, 4)

    def test_partial_action_checks_the_requested_joint(self):
        transport = FeedbackTransport([pose(0), pose(0),
                                       pose(-44.296875, e=2.285156), pose(-44.296875, e=2.285156)])
        gateway = self.gateway(transport)
        initial = gateway.action(pose(0), .01, time.monotonic() + 2)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        operation = gateway.action({'h': -45}, .01, time.monotonic() + 2,
                                   speed=359, acceleration=1000000, tolerance=1)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(result['observed_position_deg']['e'], 2.285156)
        self.assertEqual(result['observed_position_deg']['h'], -44.296875)

    def test_verification_timeout_reports_out_of_tolerance(self):
        transport = FeedbackTransport([pose(-39)])
        gateway = self.gateway(transport)
        with patch('lite3.server.arm.motion.VERIFY_TIMEOUT', .08, create=True), \
                patch('lite3.server.arm.motion.VERIFY_INTERVAL', .01, create=True):
            operation = gateway.action(pose(-45), .01, time.monotonic() + 2)
            result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'commanded_out_of_tolerance')
        self.assertIn('tolerance', result['reason'])
        self.assertEqual(result['observed_position_deg']['h'], -39.)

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
        operation = gateway.action(pose(-45), .01, time.monotonic() + 2)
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
                operation = gateway.action(pose(-45), .01, time.monotonic() + 2)
                result = finish(gateway, operation)
                self.assertEqual(result['phase'], 'fault')
                self.assertIsNone(result['observed_position_deg'])
                self.assertTrue(gateway.status()['reconnect_required'])


if __name__ == '__main__':
    unittest.main()
