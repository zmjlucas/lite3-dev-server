"""Offline contract for normal R5 hardware control."""
import copy
import json
import threading
import time
import unittest
from unittest import mock

from src import server
from src.arm_gateway import ArmGatewayError
from src.arm_motion import ArmMotionGateway
from src.remote.arm_worker import SerialSession
from src.lite3_dev_server import _responses
from src.lite3_dev_server.preflight import check_preflight
from src.lite3_dev_server.validation import validate_arm_jog
from src.lite3_dev_server import cli


class FakeTransport:
    def __init__(self):
        self.position = {'b': 10., 's': 20., 'e': 30., 'w': 40.}
        self.targets = []
        self.failed = False
        self.closed = False
        self.read_entered = threading.Event()
        self.read_release = None

    def read_state(self):
        self.read_entered.set()
        if self.read_release:
            self.read_release.wait(2)
        return {'position_deg': dict(self.position), 'gripper_position_deg': None,
                'observed': True, 'motion_enabled': True, 'reason': None}

    def write_targets(self, targets, speed, acceleration=10):
        if self.failed:
            raise ArmGatewayError('partial write')
        self.targets.append((dict(targets), speed, acceleration))
        self.position.update({key: value for key, value in targets.items() if key != 'h'})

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


class R5HardwareTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.addCleanup(self.gateway.close)

    def test_first_absolute_action_enables_all_joints_and_reports_unverified(self):
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('s', 25, 25, time.monotonic() + 2)
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.action({'h': -30}, .05, time.monotonic() + 2)
        operation = self.gateway.action({'b': 170, 's': -100, 'e': 120, 'w': -120, 'h': -30},
                                        .05, time.monotonic() + 2, speed=55, acceleration=23)
        final = finish(self.gateway, operation)
        self.assertEqual(final['phase'], 'commanded_unverified')
        self.assertFalse(final['stop_verified'])
        self.gateway.stop()
        self.assertEqual(self.gateway.operation(final['operation_id'])['hold_status'], 'unavailable')
        self.assertEqual(self.transport.targets[-1][0],
                         {'b': 170, 's': -100, 'e': 120, 'w': -120, 'h': -30})
        self.assertEqual(len(self.transport.targets), 1)
        self.assertEqual(self.transport.targets[0][1:], (55, 23))
        self.transport.position.update(b=165, s=-96, e=124, w=-118)
        self.assertIsNone(self.gateway.read_state()['gripper_position_deg'])
        operation = self.gateway.jog('s', 25, 500, time.monotonic() + 2, acceleration=10000)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.assertEqual(self.transport.targets[-1][0]['s'], -75)
        self.assertEqual(self.transport.targets[-1][0]['h'], -30)
        self.assertEqual(self.transport.targets[-1][0]['e'], 120)
        self.assertEqual(self.transport.targets[-1][0]['b'], 170)

    def test_stop_before_initial_admission_prevents_target_submission(self):
        entered, release = threading.Event(), threading.Event()
        real_write = self.gateway._write
        def pending(*args):
            entered.set()
            release.wait(2)
            return real_write(*args)
        with mock.patch.object(self.gateway, '_write', side_effect=pending):
            operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=15), .05, time.monotonic() + 2)
            self.assertTrue(entered.wait(1))
            self.gateway.stop('stop')
            release.set()
            self.assertEqual(finish(self.gateway, operation)['phase'], 'cancelled')
            self.assertEqual(self.transport.targets, [])

    def test_full_target_does_not_require_feedback(self):
        with mock.patch.object(self.transport, 'read_state', side_effect=AssertionError('feedback unavailable')):
            operation = self.gateway.action(dict(b=1, s=2, e=3, w=4, h=5), .05, time.monotonic() + 2)
            self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.assertEqual(self.transport.targets[-1][0], dict(b=1, s=2, e=3, w=4, h=5))

    def test_hardware_interpolates_extreme_finite_targets_with_explicit_speed(self):
        initial = self.gateway.action(dict(b=1e308, s=0, e=0, w=0, h=0), .05, time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, initial)['phase'], 'commanded_unverified')
        operation = self.gateway.action({'b': -1e308}, .05, time.monotonic() + 10,
                                        speed=1e308, acceleration=1e308)
        self.assertEqual(finish(self.gateway, operation, timeout=5)['phase'], 'commanded_unverified')
        self.assertEqual(self.transport.targets[-1][0]['b'], -1e308)

    def test_failed_write_requires_reconnect_and_new_gripper_target(self):
        self.transport.failed = True
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=15), .05, time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'fault')
        self.gateway.reconnect()
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('b', 1, 1, time.monotonic() + 2)

    def test_standard_hardware_mode_enables_dog_and_arm(self):
        options = server.parse_args(['--source', 'none', '--dog-host', '127.0.0.1'])
        service, gateway = server.development_services(options)
        try:
            state = service.status()
            self.assertTrue(state['dog']['motion_enabled'])
            self.assertTrue(state['arm']['motion_enabled'])
            self.assertNotIn('capabilities', state['arm'])
            self.assertNotIn('operation', state['arm'])
            self.assertEqual(set(state['arm']['hardware_capabilities']['joints']), set('bsewh'))
            _responses.control_status(state)
            state['lease_active'] = True
            blockers = check_preflight(state, 'arm/jog', 'hardware', owns_lease=True)['reasons']
            self.assertIn('initial_targets_required', [reason['code'] for reason in blockers])
            self.assertFalse(check_preflight(state, 'arm/action', 'hardware', owns_lease=True,
                                             parameters={'targets': {'h': 45}, 'duration': 15})['ok'])
            self.assertTrue(check_preflight(state, 'arm/action', 'hardware', owns_lease=True,
                                            parameters={'targets': dict(b=0, s=0, e=0, w=0, h=45), 'duration': 15})['ok'])
            validate_arm_jog('w', 90, 40, capabilities=state['arm']['capabilities'])
        finally:
            service.close()

    def test_cli_can_set_initial_gripper_target_offline(self):
        self.assertEqual(cli.main(['arm', 'action', '--b', '0', '--s', '0', '--e', '0', '--w', '0', '--h', '45', '--duration', '1',
                                   '--transport', 'real', '--dry-run']), 0)


class SerialWriteTests(unittest.TestCase):
    def test_full_t122_command_and_short_write_latch(self):
        session = SerialSession('/dev/testR5')
        port = mock.Mock()
        port.write.side_effect = lambda payload: len(payload)
        session._open = lambda: setattr(session, '_port', port)
        targets = dict(b=170., s=-100., e=120., w=-120., h=-30.)
        session.write_targets(targets, 30., acceleration=22.)
        packet = json.loads(port.write.call_args[0][0])
        self.assertEqual(packet, dict(targets, T=122, spd=30., acc=22.))
        port.write.return_value = 1
        port.write.side_effect = None
        with self.assertRaises(OSError):
            session.write_targets(targets, 30.)
        with self.assertRaises(RuntimeError):
            session.write_targets(targets, 30.)


if __name__ == '__main__':
    unittest.main()
