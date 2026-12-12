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
from lite3.server.control.service import ControlService
from tests.test_r5_full_control import FakeTransport, finish


class FeedbackTransport(FakeTransport):
    def __init__(self, samples, moving=None):
        super().__init__()
        self.samples = deque(samples)
        self.movement = deque(moving if moving is not None else [False])
        self.last_movement = False
        self.last_sample = None
        self.reads = 0

    def read_state(self):
        self.reads += 1
        if self.samples:
            self.last_sample = self.samples.popleft()
        if self.movement:
            self.last_movement = self.movement.popleft()
        return {'position_deg': dict(self.last_sample), 'moving': self.last_movement, 'observed': True,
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

    def test_at_target_waits_for_controller_to_report_stopped(self):
        transport = FeedbackTransport([pose(-45), pose(-45), pose(-45)], [True, True, False])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 3)
        self.assertIs(result.get('observed_moving'), False)

    def test_stopped_outside_tolerance_reports_the_result_immediately(self):
        transport = FeedbackTransport([pose(-39)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + .2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'failed')
        self.assertEqual(transport.reads, 2)
        self.assertIs(result.get('observed_moving'), False)

    def test_query_frequency_is_measured_between_request_starts(self):
        for response_time, frequency, expected_gap in ((.03, 20, .05), (.07, 20, .07), (2.1, .25, 4.0)):
            with self.subTest(response_time=response_time):
                clock = [100.]
                entered, release = threading.Event(), threading.Event()

                class TimedTransport(FeedbackTransport):
                    def __init__(self):
                        super().__init__([pose(0), pose(0)], [True, False])
                        self.starts = []

                    def read_state(self):
                        self.starts.append(clock[0])
                        if len(self.starts) == 1:
                            entered.set()
                            release.wait(1)
                            clock[0] += response_time
                        return super().read_state()

                transport = TimedTransport()
                gateway = ArmMotionGateway('/dev/testR5', clock=lambda: clock[0], transport=transport)
                self.addCleanup(gateway.close)
                self.addCleanup(release.set)
                try:
                    operation = gateway.action(pose(0), 200, completion_frequency=frequency)
                except TypeError as error:
                    self.fail('An arm operation must accept a completion frequency: {}'.format(error))
                self.assertTrue(entered.wait(.5))
                cancel = gateway._active.cancel

                def advance(interval):
                    clock[0] += interval
                    return False

                with patch.object(cancel, 'wait', side_effect=advance):
                    release.set()
                    result = finish(gateway, operation, timeout=1)
                self.assertEqual(result['phase'], 'completed')
                self.assertAlmostEqual(transport.starts[1] - transport.starts[0], expected_gap, places=6)

    def test_service_passes_the_requested_frequency_to_the_arm(self):
        clock = [100.]
        entered, release = threading.Event(), threading.Event()

        class TimedTransport(FeedbackTransport):
            def __init__(self):
                super().__init__([pose(0), pose(0)], [True, False])
                self.starts = []

            def read_state(self):
                self.starts.append(clock[0])
                if len(self.starts) == 1:
                    entered.set()
                    release.wait(1)
                return super().read_state()

        transport = TimedTransport()
        gateway = ArmMotionGateway('/dev/testR5', clock=lambda: clock[0], transport=transport)
        service = ControlService(arm_gateway=gateway, dog_enabled=False, clock=lambda: clock[0])
        self.addCleanup(service.close)
        self.addCleanup(release.set)
        lease = service.dispatch('control/acquire', {'owner': 'test'})['lease']
        status = service.dispatch('arm/action', {'lease': lease, 'seq': 1, 'targets': pose(0),
                                                 'completion_frequency': 10, 'timeout': 2.5})
        operation = status['arm']['hardware_operation']
        self.assertEqual(operation['timeout_s'], 2.5)
        self.assertTrue(entered.wait(.5))
        self.assertFalse(gateway.operation(operation['operation_id'])['action_started'])
        cancel = gateway._active.cancel

        def advance(interval):
            clock[0] += interval
            return False

        with patch.object(cancel, 'wait', side_effect=advance):
            release.set()
            self.assertEqual(finish(gateway, operation, timeout=1)['phase'], 'completed')
        self.assertAlmostEqual(transport.starts[1] - transport.starts[0], .1, places=6)

    def test_interpolation_cannot_start_after_the_preparation_deadline(self):
        class TestClock:
            offset = 0.

            def __call__(self):
                return time.monotonic() + self.offset

        class DelayedTransport(FakeTransport):
            delay = False

            def read_state(self):
                if self.delay:
                    self.delay = False
                    entered.set()
                    release.wait(1)
                return super().read_state()

        entered, release = threading.Event(), threading.Event()
        clock = TestClock()
        transport = DelayedTransport()
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        self.addCleanup(release.set)
        initial = gateway.action(pose(0), clock() + 100)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        transport.targets.clear()
        transport.delay = True
        operation = gateway.action({'h': -10}, clock() + 100, speed=359,
                                   acceleration=1000000, interpolation='quintic')
        self.assertTrue(entered.wait(.5))
        clock.offset += 31
        release.set()
        result = finish(gateway, operation, timeout=.25)
        self.assertEqual((result['phase'], result['reason']), ('timed_out', 'preparation_timeout'))
        self.assertFalse(result['action_started'])
        self.assertEqual(transport.targets, [])

    def test_converted_shoulder_feedback_completes_target(self):
        class SerialPort:
            def __init__(self):
                self.writes = []

            def reset_input_buffer(self):
                self.data = io.BytesIO(
                    b'{"T":1051,"b":0,"s":-0.863631183998495,"e":0,"w":0,"t":0,"move":0}\n')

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
        operation = gateway.action(dict(b=0, s=45, e=0, w=0, h=0), time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertAlmostEqual(result['observed_position_deg']['s'], 49.482421899)
        self.assertEqual(result['tolerance_deg'], 5.)
        self.assertFalse(result['stop_verified'])
        commands = [message for message in port.writes if message['T'] == 122]
        self.assertEqual(commands, [])

    def test_default_tolerance_accepts_boundary_when_stopped(self):
        transport = FeedbackTransport([pose(-40)])
        gateway = self.gateway(transport)
        operation = gateway.action(pose(-45), time.monotonic() + 2)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 1)
        self.assertEqual(result['tolerance_deg'], 5.)
        self.assertEqual(result['observed_position_deg']['h'], -40.)
        self.assertFalse(result['stop_verified'])

    def test_custom_tolerance_must_be_met_before_completion(self):
        for angle, expected in ((-44.6, 'completed'), (-44.4, 'failed')):
            with self.subTest(angle=angle):
                transport = FeedbackTransport([pose(angle)])
                gateway = self.gateway(transport)
                operation = gateway.action(pose(-45), time.monotonic() + 2, tolerance=.5)
                result = finish(gateway, operation)
                self.assertEqual(result['phase'], expected)
                self.assertEqual(transport.reads, 1 if expected == 'completed' else 2)
                self.assertEqual(result['tolerance_deg'], .5)
                self.assertEqual(result['observed_position_deg']['h'], angle)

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
        operation = gateway.action(pose(-45), clock() + 10)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(transport.reads, 1)
        self.assertFalse(result['stop_verified'])

    def test_cached_feedback_marks_a_slow_read_fresh_until_its_age_limit(self):
        sample = {'position_deg': pose(-45), 'moving': False, 'sample_monotonic': 10.}
        self.assertTrue(cached_feedback(sample, 'local_serial', 10.93, True)['fresh'])
        self.assertFalse(cached_feedback(sample, 'local_serial', 12.1, True)['fresh'])
        self.assertFalse(cached_feedback(sample, 'local_serial', 10.93, False)['fresh'])

    def test_stale_feedback_cannot_complete_until_a_fresh_sample_arrives(self):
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
        self.assertEqual(transport.targets, [])

        clock = TestClock()
        transport = DelayedTransport(clock, [2.1, 0])
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(pose(-45), clock() + 10)
        self.assertEqual(finish(gateway, operation)['phase'], 'completed')
        self.assertEqual(transport.reads, 2)

    def test_partial_action_uses_a_new_sample_for_the_omitted_joint(self):
        transport = FeedbackTransport([pose(0), pose(-44.296875, e=2.285156)])
        gateway = self.gateway(transport)
        initial = gateway.action(pose(0), time.monotonic() + 2)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        operation = gateway.action({'h': -45}, time.monotonic() + 2,
                                   speed=359, acceleration=1000000, tolerance=1)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(result['target_position_deg']['e'], 2.285156)
        self.assertEqual(result['observed_position_deg']['e'], 2.285156)
        self.assertEqual(result['observed_position_deg']['h'], -44.296875)

    def test_direct_action_can_use_an_explicit_longer_preparation_timeout(self):
        clock = [100.]
        entered, release = threading.Event(), threading.Event()

        class SlowFeedback(FeedbackTransport):
            def read_state(self):
                sample = super().read_state()
                if self.reads == 1:
                    entered.set()
                    release.wait(1)
                return sample

        transport = SlowFeedback([pose(0), pose(-45)], [True, False])
        gateway = ArmMotionGateway('/dev/testR5', clock=lambda: clock[0], transport=transport)
        self.addCleanup(gateway.close)
        self.addCleanup(release.set)
        operation = gateway.action(pose(-45), 1000, preparation_timeout=35)
        self.assertTrue(entered.wait(.5))
        clock[0] += 31
        release.set()
        result = finish(gateway, operation, timeout=1)
        self.assertEqual(result['phase'], 'completed', result)
        self.assertGreaterEqual(transport.reads, 2)

    def test_jog_after_failure_uses_its_own_observation(self):
        transport = FeedbackTransport([pose(0), pose(0), pose(0)])
        gateway = self.gateway(transport)
        initial = gateway.action(pose(0), time.monotonic() + 2)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        operation = gateway.action({'h': -1}, time.monotonic() + 2, tolerance=.1)
        self.assertEqual(finish(gateway, operation)['phase'], 'failed')
        jog = gateway.jog('h', .5, 359, time.monotonic() + 2, acceleration=1000000, tolerance=.1)
        self.assertEqual(finish(gateway, jog)['phase'], 'failed')
        self.assertEqual(transport.targets[-1][0]['h'], .5)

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
                self.assertEqual(transport.targets, [])

        transport = FeedbackTransport([pose(-45)], [None])
        gateway = self.gateway(transport)
        result = finish(gateway, gateway.action(pose(-45), time.monotonic() + 2))
        self.assertEqual(result['phase'], 'fault')
        self.assertTrue(gateway.status()['reconnect_required'])


if __name__ == '__main__':
    unittest.main()
