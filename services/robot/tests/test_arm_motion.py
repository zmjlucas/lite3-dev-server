"""Check R5 trajectories, command limits and cancellation."""
import math
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlError, ControlService
from tests.fixtures.arm import FakeTransport, finish
from tests.fixtures.control import ManualClock


class TimedTransport(FakeTransport):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.samples = []

    def write_targets(self, targets, speed, acceleration=10):
        timestamp = self.clock()
        super().write_targets(targets, speed, acceleration)
        self.samples.append((timestamp, dict(targets)))


def wait_for_sample(transport, timestamp):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        for recorded_at, targets in transport.samples:
            if recorded_at == timestamp:
                return targets
        time.sleep(.005)
    raise AssertionError('target was not submitted at the requested time')


class ArmMotionTests(unittest.TestCase):
    @patch('lite3.server.arm.motion.UPDATE_INTERVAL', .005)
    def test_action_eases_targets_at_both_ends_and_preserves_other_joints(self):
        self.clock = ManualClock()
        self.transport = TimedTransport(self.clock)
        self.transport.position = dict(b=0, s=0, e=0, w=0, h=12)
        self.gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=self.transport)
        self.addCleanup(self.gateway.close)
        operation = self.gateway.action({'b': 10}, lease_deadline=1000, speed=9.375,
                                        acceleration=100, interpolation='quintic')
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

    def test_service_rejects_invalid_requests_without_consuming_sequence(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        service = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(service.close)
        lease = service.dispatch('control/acquire', {'owner': 'bounds'})['lease']
        for joint, bound in (('b', 180), ('s', 90), ('e', 90), ('w', 90), ('h', 45)):
            for target in (-bound - .01, bound + .01):
                with self.subTest(joint=joint, target=target):
                    with self.assertRaises(ControlError):
                        service.dispatch('arm/action', {'lease': lease, 'seq': 1, 'targets': {joint: target}})
        for speed in (-.01, 0, 360, 360.01):
            for action, values in (('arm/action', {'targets': {'b': 0}}),
                                   ('arm/jog', {'joint': 'b', 'delta': 1})):
                with self.subTest(action=action, speed=speed):
                    with self.assertRaises(ControlError):
                        service.dispatch(action, dict(values, lease=lease, seq=1, speed=speed))
        invalid_requests = (
            ('arm/jog', {'joint': 'b', 'delta': 1, 'speed': 1, 'timeout': 0}),
            ('arm/action', {'targets': {'b': 0}, 'timeout': math.inf}),
            ('arm/action', {'targets': {'b': 0}, 'acceleration': 0}),
            ('arm/action', {'targets': {'b': 0}, 'tolerance': -1}),
            ('arm/jog', {'joint': 'b', 'delta': 10 ** 1000, 'speed': 1}),
        )
        for action, values in invalid_requests:
            with self.subTest(action=action, values=values):
                with self.assertRaises(ControlError) as caught:
                    service.dispatch(action, dict(values, lease=lease, seq=1))
                self.assertEqual(caught.exception.code, 'invalid_request')
        self.assertEqual(transport.targets, [])
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
            status = service.dispatch('arm/action', {'lease': lease, 'seq': 1,
                'targets': dict(b=180, s=0, e=0, w=0, h=0), 'speed': 180})
            operation = status['arm']['hardware_operation']
            self.assertEqual(finish(gateway, operation)['phase'], 'completed')
            status = service.dispatch('arm/jog', {'lease': lease, 'seq': 2, 'joint': 'b', 'delta': 1, 'speed': 180})
            self.assertEqual(finish(gateway, status['arm']['hardware_operation'])['phase'], 'failed')
            status = service.dispatch('arm/jog', {'lease': lease, 'seq': 3, 'joint': 'b',
                                                   'delta': -1, 'speed': 180, 'acceleration': 100000})
            self.assertEqual(finish(gateway, status['arm']['hardware_operation'])['phase'], 'completed')
        self.assertEqual(transport.targets[-1][0]['b'], 179)

    def test_expired_lease_cancels_a_slow_completion_wait(self):
        class Moving(FakeTransport):
            def read_state(self):
                return dict(super().read_state(), moving=True)

        gateway = ArmMotionGateway('/dev/testR5', transport=Moving())
        self.addCleanup(gateway.close)
        operation = gateway.action({'s': 20}, time.monotonic() + .05, timeout=30, completion_frequency=.1)
        result = finish(gateway, operation, timeout=.3)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.assertEqual(result['writes'], 0)
