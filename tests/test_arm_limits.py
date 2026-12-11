"""Vendor command limits across typed SDK, service, gateway, and worker."""
import math
from pathlib import Path
import sys
import time
import unittest
import warnings
from typing import get_args
from unittest.mock import patch

if sys.version_info >= (3, 9):
    from typing import get_type_hints
else:
    from typing_extensions import get_type_hints

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.arm.motion import ArmMotionGateway, _motion_profile
from lite3.server.control.service import ControlError, ControlService
from lite3.server.arm.worker import SerialSession, motion_targets
from lite3.sdk._preflight import check_preflight
from tests.test_control import TestClock
from tests.test_arm_motion import ManualClock, TimedTransport, wait_for_sample, wait_for_targets
from tests.test_r5_full_control import FakeTransport, finish


class ArmLimitTests(unittest.TestCase):
    def setUp(self):
        self.warning_filter = warnings.catch_warnings()
        self.warning_filter.__enter__()
        warnings.simplefilter('ignore', UserWarning)
        self.addCleanup(self.warning_filter.__exit__, None, None, None)

    def test_public_type_annotations_publish_degree_ranges(self):
        ranges = {'base': (-180, 180), 'shoulder': (-90, 90), 'elbow': (-90, 90),
                  'wrist': (-90, 90), 'hand': (-45, 45)}
        hints = get_type_hints(sdk.ArmTargets, include_extras=True)
        for joint, bounds in ranges.items():
            with self.subTest(joint=joint):
                annotated = next(arg for arg in get_args(hints[joint]) if arg is not type(None))
                metadata = annotated.__metadata__[0]
                self.assertIsInstance(metadata, sdk.ValueRange)
                self.assertEqual((metadata.lo, metadata.hi), bounds)
                self.assertTrue(metadata.lo_inclusive)
                self.assertTrue(metadata.hi_inclusive)
        for action in (sdk.ArmAction, sdk.ArmJog, sdk.DevClient.arm_action, sdk.DevClient.arm_jog):
            speed = get_type_hints(action, include_extras=True)['speed']
            annotated = next(arg for arg in get_args(speed) if arg is not type(None))
            self.assertEqual((annotated.__metadata__[0].lo, annotated.__metadata__[0].hi), (0, 360))
            self.assertFalse(annotated.__metadata__[0].lo_inclusive)
            self.assertFalse(annotated.__metadata__[0].hi_inclusive)
        speed = get_type_hints(sdk.validate_arm_jog, include_extras=True)['speed']
        self.assertFalse(speed.__metadata__[0].lo_inclusive)
        self.assertFalse(speed.__metadata__[0].hi_inclusive)

    def test_sdk_checks_absolute_targets_in_degrees_and_radians(self):
        ranges = {'base': 180, 'shoulder': 90, 'elbow': 90, 'wrist': 90, 'hand': 45}
        for joint, bound in ranges.items():
            for sign in (-1, 1):
                for factory, scale in ((sdk.Deg, 1), (sdk.Rad, math.pi / 180)):
                    with self.subTest(joint=joint, sign=sign, unit=factory.__name__):
                        sdk.ArmAction(sdk.ArmTargets(**{joint: factory(sign * bound * scale)}))
                        with self.assertRaises(ValueError):
                            sdk.ArmAction(sdk.ArmTargets(**{joint: factory(sign * (bound + .01) * scale)}))

    def test_sdk_speed_range_and_position_aware_jog(self):
        for factory, maximum in ((sdk.Deg, 360), (sdk.Rad, 2 * math.pi)):
            for speed in (maximum / 360, maximum / 2, maximum * .999):
                sdk.ArmJog('base', factory(0), speed=factory(speed))
                sdk.ArmAction(sdk.ArmTargets(base=factory(0)), speed=factory(speed))
            for speed in (-.01, 0, maximum, maximum + .01):
                with self.assertRaises(ValueError):
                    sdk.ArmJog('base', factory(0), speed=factory(speed))
                with self.assertRaises(ValueError):
                    sdk.ArmAction(sdk.ArmTargets(base=factory(0)), speed=factory(speed))
        sdk.ArmJog('base', sdk.Deg(0))
        sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(0)))
        for speed in (0, 360):
            with self.assertRaises(ValueError):
                sdk.validate_arm_jog('elbow', 0, speed=speed)
        sdk.validate_arm_jog('elbow', 1, speed=180, position_deg=sdk.ArmPosition(0, 0, 89, 0, 0))
        with self.assertRaises(ValueError):
            sdk.validate_arm_jog('elbow', 2, speed=180, position_deg=sdk.ArmPosition(0, 0, 89, 0, 0))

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
            ('arm/jog', {'joint': 'b', 'delta': 1, 'speed': 1, 'timeout': math.inf}),
            ('arm/action', {'targets': {'b': 0}, 'timeout': 0}),
            ('arm/action', {'targets': {'b': 0}, 'timeout': math.inf}),
            ('arm/action', {'targets': {'b': 0}, 'speed': None}),
            ('arm/action', {'targets': {'b': 10 ** 1000}}),
            ('arm/action', {'targets': {'b': 0}, 'acceleration': 0}),
            ('arm/action', {'targets': {'b': 0}, 'tolerance': -1}),
            ('arm/jog', {'joint': 'b', 'delta': 10 ** 1000, 'speed': 1}),
            ('arm/jog', {'joint': [], 'delta': 1, 'speed': 1}),
            ('arm/jog', {'joint': 'b', 'delta': 1, 'speed': None}),
            ('arm/jog', {'joint': 'b', 'delta': 1, 'speed': 1, 'acceleration': None}),
            ('arm/jog', {'joint': 'b', 'delta': 1, 'speed': 1, 'tolerance': -1}),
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

    def test_worker_checks_complete_targets_and_exclusive_speed_bounds(self):
        for joint, bound in (('b', 180), ('s', 90), ('e', 90), ('w', 90), ('h', 45)):
            for sign in (-1, 1):
                targets = dict(b=0, s=0, e=0, w=0, h=0)
                targets[joint] = sign * bound
                motion_targets(targets, 1)
                motion_targets(targets, 359)
                targets[joint] = sign * (bound + .01)
                payload, _, _ = motion_targets(targets, 10)
                self.assertEqual(payload[joint], targets[joint])
        for speed in (-.01, 0, 360, 360.01, True, math.inf, math.nan):
            with self.assertRaises(ValueError):
                motion_targets(dict(b=0, s=0, e=0, w=0, h=0), speed)

    def test_serial_session_rejects_invalid_speed_before_target_write(self):
        class Port:
            def __init__(self):
                self.writes = []

            def write(self, data):
                self.writes.append(data)
                return len(data)

        session = SerialSession('/dev/testR5')
        session._port = Port()
        targets = dict(b=0, s=0, e=0, w=0, h=0)
        for speed in (0, 360):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                session.write_targets(targets, speed)
        self.assertEqual(session._port.writes, [])
        session.write_targets(targets, 359)
        self.assertEqual(len(session._port.writes), 1)

    def test_preflight_rejects_speed_endpoints(self):
        gateway = ArmMotionGateway('/dev/testR5', transport=FakeTransport())
        service = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(service.close)
        status = service.status()
        for action, parameters in (('arm/action', {'targets': dict(b=0, s=0, e=0, w=0, h=0)}),
                                   ('arm/jog', {'joint': 'b', 'delta': 0})):
            for speed in (0, 1, 359, 360):
                with self.subTest(action=action, speed=speed):
                    decision = check_preflight(status, action, 'hardware',
                                               parameters=dict(parameters, speed=speed))
                    codes = [reason['code'] for reason in decision['reasons']]
                    self.assertEqual('invalid_parameters' in codes, speed in (0, 360))

    def test_gateway_fails_a_jog_beyond_the_measured_limit_before_write(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005):
            op = gateway.action(dict(b=0, s=90, e=0, w=0, h=45),
                                time.monotonic() + 3, speed=180)
            self.assertEqual(finish(gateway, op)['phase'], 'completed')
        self.assertEqual(transport.targets[0][1], 180)
        writes = len(transport.targets)
        for joint in ('s', 'h'):
            jog = gateway.jog(joint, 1, 180, time.monotonic() + 3)
            self.assertEqual(finish(gateway, jog)['phase'], 'failed')
        self.assertEqual(len(transport.targets), writes)
        self.assertTrue(gateway.status()['motion_enabled'])
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005):
            op = gateway.jog('s', -1, 180, time.monotonic() + 3, acceleration=100000)
            self.assertEqual(finish(gateway, op)['phase'], 'completed')
        self.assertEqual(transport.targets[-1][0]['s'], 89)
        self.assertTrue(all(speed == 180 for _, speed, _ in transport.targets[writes:]))

    def test_motion_planner_caps_derived_speed(self):
        start = dict(b=-180, s=0, e=0, w=0, h=0)
        goal = dict(b=180, s=0, e=0, w=0, h=0)
        duration, speed = _motion_profile(start, goal, .01, None, 1000000)
        self.assertGreater(speed, 0)
        self.assertLess(speed, 360)
        self.assertGreaterEqual(duration, 1.875)

    def test_interpolation_keeps_other_joints_at_their_boundaries(self):
        clock = ManualClock()

        class ValidatingTransport(TimedTransport):
            def write_targets(self, targets, speed, acceleration=10):
                motion_targets(targets, speed, acceleration)
                super().write_targets(targets, speed, acceleration)

        transport = ValidatingTransport(clock)
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        self.addCleanup(gateway.close)
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005), patch('lite3.server.arm.motion.UPDATE_INTERVAL', .005):
            initial = gateway.action(dict(b=180, s=90, e=-90, w=90, h=45), 1000, speed=None)
            wait_for_targets(transport, 1)
            clock.now += .02
            self.assertEqual(finish(gateway, initial)['phase'], 'completed')
            transport.samples.clear()
            transport.targets.clear()
            stationary = gateway.action({'b': 180}, 1000)
            self.assertEqual(finish(gateway, stationary)['writes'], 0)
            transport.samples.clear()
            transport.targets.clear()
            action = gateway.action({'b': -180}, 1000, speed=359, acceleration=1000000,
                                    interpolation='quintic')
            wait_for_targets(transport, 1)
            clock.now += .0013
            sample = wait_for_sample(transport, clock.now)
            self.assertEqual((sample['s'], sample['e'], sample['w'], sample['h']), (90, -90, 90, 45))
            clock.now += 2
            self.assertEqual(finish(gateway, action)['phase'], 'completed')
            self.assertTrue(all(0 < speed < 360 for _, speed, _ in transport.targets))
            self.assertGreater(transport.targets[0][1], 350)



if __name__ == '__main__':
    unittest.main()
