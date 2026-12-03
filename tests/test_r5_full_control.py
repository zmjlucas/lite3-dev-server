"""Offline contract for normal R5 hardware control."""
import threading
import time
import unittest
from unittest.mock import patch

from src.arm_gateway import ArmGatewayError
from src.arm_motion import ArmMotionGateway


class FakeTransport:
    def __init__(self):
        self.position = {'b': 10., 's': 20., 'e': 30., 'w': 40., 'h': 0.}
        self.targets = []
        self.failed = False
        self.closed = False
        self.read_entered = threading.Event()
        self.read_release = None

    def read_state(self):
        self.read_entered.set()
        if self.read_release:
            self.read_release.wait(2)
        return {'position_deg': dict(self.position),
                'observed': True, 'motion_enabled': True, 'reason': None}

    def write_targets(self, targets, speed, acceleration=10):
        if self.failed:
            raise ArmGatewayError('partial write')
        self.targets.append((dict(targets), speed, acceleration))
        self.position.update(targets)

    def status(self):
        return {'connected': True, 'reconnect_required': self.failed, 'cached_feedback': None}

    def reconnect(self):
        self.failed = False
        return {'connected': False, 'reconnect_required': False, 'motion_enabled': True, 'reason': None}

    def close(self):
        self.closed = True


def finish(gateway, operation, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = gateway.operation(operation['operation_id'])
        if result['phase'] in ('completed', 'commanded_unverified', 'fault', 'cancelled'):
            return result
        time.sleep(.005)
    raise AssertionError('operation did not finish')


def initialized_gateway():
    transport = FakeTransport()
    transport.position = dict.fromkeys('bsewh', 0.)
    gateway = ArmMotionGateway('/dev/testR5', transport=transport)
    with patch('src.arm_motion.VERIFY_INTERVAL', .001):
        initial = gateway.action(dict.fromkeys('bsewh', 0.), .001, time.monotonic() + 2)
        if finish(gateway, initial)['phase'] != 'completed':
            gateway.close()
            raise AssertionError('Initial arm target was not acknowledged')
    return gateway, transport


class R5HardwareTests(unittest.TestCase):
    def setUp(self):
        interval = patch('src.arm_motion.VERIFY_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)
        self.transport = FakeTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.addCleanup(self.gateway.close)

    def test_first_absolute_action_enables_all_joints_and_verifies_feedback(self):
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('s', 25, 25, time.monotonic() + 2)
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.action({'h': -30}, .05, time.monotonic() + 2)
        operation = self.gateway.action({'b': 170, 's': -80, 'e': 80, 'w': -80, 'h': -30},
                                        .05, time.monotonic() + 2, speed=55, acceleration=23)
        final = finish(self.gateway, operation)
        self.assertEqual(final['phase'], 'completed')
        self.assertFalse(final['stop_verified'])
        self.gateway.stop()
        self.assertEqual(self.gateway.operation(final['operation_id'])['hold_status'], 'unavailable')
        self.assertEqual(self.transport.targets[-1][0],
                         {'b': 170, 's': -80, 'e': 80, 'w': -80, 'h': -30})
        self.assertEqual(len(self.transport.targets), 1)
        self.assertEqual(self.transport.targets[0][1:], (55, 23))
        self.transport.position.update(b=165, s=-96, e=124, w=-118)
        self.assertEqual(self.gateway.read_state()['position_deg']['h'], -30)
        operation = self.gateway.jog('s', 25, 360, time.monotonic() + 2, acceleration=100000)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'completed')
        self.assertEqual(self.transport.targets[-1][0]['s'], -55)
        self.assertEqual(self.transport.targets[-1][0]['h'], -30)
        self.assertEqual(self.transport.targets[-1][0]['e'], 80)
        self.assertEqual(self.transport.targets[-1][0]['b'], 170)


    def test_failed_write_requires_reconnect_and_new_gripper_target(self):
        self.transport.failed = True
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=15), .05, time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'fault')
        self.gateway.reconnect()
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('b', 1, 1, time.monotonic() + 2)


if __name__ == '__main__':
    unittest.main()
