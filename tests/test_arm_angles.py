"""Explicit arm angle units at Python's user and transport boundaries."""
import asyncio
import json
import math
from pathlib import Path
import sys
import threading
import time
import unittest
import warnings
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.control.service import ControlService
from lite3.server.control.application import ControlApplication
from lite3.server.arm.motion import ArmMotionGateway
from tests.test_continuous_managed import ControlEndpoint
from tests.test_dev_client import Endpoint, HttpResponse
from tests.test_r5_full_control import FakeTransport, finish, initialized_gateway


class ArmAngleTests(unittest.TestCase):
    def setUp(self):
        interval = patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)
        period = patch('lite3.server.control.service.PERIOD', .01)
        period.start()
        self.addCleanup(period.stop)
        self.gateway, self.transport = initialized_gateway()
        self.control = ControlService(environment='dev', dog_enabled=False, arm_gateway=self.gateway)
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(ControlApplication(self.control, self.gateway))
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def angle(self, factory, value):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            return factory(value)

    def test_warning_thresholds_and_invalid_values(self):
        cases = [('Deg', 0, False), ('Deg', 0.0, False), ('Deg', -0.0, False),
                 ('Deg', 1e-12, True), ('Deg', -1e-12, True), ('Deg', 0.5, True),
                 ('Deg', -0.5, True), ('Deg', math.pi / 4, False),
                 ('Deg', -math.pi / 4, False), ('Rad', 4 * math.pi, False),
                 ('Rad', -4 * math.pi, False), ('Rad', 4 * math.pi + .01, True),
                 ('Rad', -4 * math.pi - .01, True)]
        for name, value, expected in cases:
            with self.subTest(name=name, value=value), warnings.catch_warnings(record=True) as found:
                warnings.simplefilter('always')
                getattr(sdk, name)(value)
                self.assertEqual(bool(found), expected)
                if expected:
                    self.assertTrue(issubclass(found[0].category, UserWarning))
                    self.assertIn('unit', str(found[0].message).lower())
                    self.assertEqual(Path(found[0].filename), Path(__file__))
        for factory in (sdk.Deg, sdk.Rad):
            for value in (True, '3', float('inf'), float('nan'), 10 ** 1000):
                with self.subTest(factory=factory, value=str(value)[:15]):
                    with self.assertRaises((TypeError, ValueError)):
                        factory(value)

    def test_direct_rejects_missing_or_mixed_units_without_sending_requests(self):
        deg, rad = sdk.Deg(30), sdk.Rad(math.pi / 2)
        client = sdk.DevClient('http://127.0.0.1:8080')
        for action in (
            lambda: client.arm_action(sdk.ArmTargets(base=1)),
            lambda: client.arm_action(sdk.ArmTargets(base=deg, shoulder=rad)),
            lambda: client.arm_action(sdk.ArmTargets(base=deg), speed=rad),
            lambda: client.arm_action(sdk.ArmTargets(base=deg), acceleration=1),
            lambda: client.arm_jog('elbow', 1),
            lambda: client.arm_jog('elbow', deg, speed=rad),
            lambda: client.arm_jog('elbow', deg, acceleration=rad),
        ):
            with self.assertRaises((TypeError, ValueError)):
                action()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            too_large = sdk.Rad(1e308)
        with self.assertRaises(ValueError):
            client.arm_action(sdk.ArmTargets(base=too_large))
        self.assertEqual(self.endpoint.calls, [])

    def test_direct_rejects_speed_endpoints_without_sending_requests(self):
        client = sdk.DevClient('http://127.0.0.1:8080')
        client.acquire('speed-test')
        self.endpoint.calls.clear()
        writes = len(self.transport.targets)
        for factory, maximum in ((sdk.Deg, 360), (sdk.Rad, 2 * math.pi)):
            for speed in (0, maximum):
                with self.subTest(unit=factory.__name__, speed=speed):
                    with self.assertRaises(sdk.DevClientError):
                        client.arm_action(sdk.ArmTargets(base=factory(0)), speed=factory(speed))
                    with self.assertRaises(sdk.DevClientError):
                        client.arm_jog('base', factory(0), speed=factory(speed))
        self.assertEqual(self.endpoint.calls, [])
        self.assertEqual(len(self.transport.targets), writes)

    def test_failed_presubmission_status_has_no_action_trace(self):
        original = self.endpoint.open
        status_reads = 0

        def lose_status(request, timeout):
            nonlocal status_reads
            if request.full_url.endswith('/api/status'):
                status_reads += 1
                if status_reads in (4, 5):
                    raise URLError('pre-submission status lost')
            return original(request, timeout)

        with patch.object(self.endpoint, 'open', side_effect=lose_status):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    robot.run_sequence([sdk.ArmJog('elbow', sdk.Deg(5))])
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE, result)
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(result.trace, (None,))
        self.assertFalse(self.endpoint.bodies('arm/jog'))

    def test_direct_converts_angles_and_derivatives_before_transport(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.DevClient('http://127.0.0.1:8080') as client:
                client.acquire('angle-test')
                client.arm_action(sdk.ArmTargets(base=sdk.Rad(math.pi / 2), shoulder=sdk.Rad(-math.pi / 4)),
                                  speed=sdk.Rad(math.pi), acceleration=sdk.Rad(math.pi / 2))
                body = endpoint.calls[-1][1]
                self.assertAlmostEqual(body['targets']['b'], 90)
                self.assertAlmostEqual(body['targets']['s'], -45)
                self.assertAlmostEqual(body['speed'], 180)
                self.assertAlmostEqual(body['acceleration'], 90)
                client.arm_jog('elbow', sdk.Rad(math.pi / 2), speed=sdk.Rad(math.pi),
                               acceleration=sdk.Rad(math.pi / 2))
                body = endpoint.calls[-1][1]
                self.assertAlmostEqual(body['delta'], 90)
                self.assertAlmostEqual(body['speed'], 180)
                self.assertAlmostEqual(body['acceleration'], 90)

    def test_arm_tolerance_is_independently_typed_and_sent_in_degrees(self):
        with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
            result = client.run(sdk.ArmAction(sdk.ArmTargets(hand=sdk.Rad(math.pi / 4)),
                                              speed=sdk.Rad(359 * math.pi / 180),
                                              acceleration=self.angle(sdk.Rad, 1000 * math.pi), timeout=2))
            self.assertEqual(result.phase, 'completed', result)
            body = self.endpoint.bodies('arm/action')[-1]
            self.assertIn('tolerance', body)
            self.assertEqual(body['tolerance'], 5.)
            result = client.run(sdk.ArmJog('hand', sdk.Rad(-.2), speed=sdk.Rad(359 * math.pi / 180),
                                           acceleration=self.angle(sdk.Rad, 1000 * math.pi), tolerance=sdk.Deg(2), timeout=2))
            self.assertEqual(result.phase, 'completed', result)
            self.assertEqual(self.endpoint.bodies('arm/jog')[-1]['tolerance'], 2.)
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            client.acquire('tolerance-test')
            client.arm_action(sdk.ArmTargets(hand=sdk.Deg(10)), speed=sdk.Deg(359),
                              acceleration=sdk.Deg(100000), tolerance=sdk.Rad(math.pi / 90))
            self.assertAlmostEqual(self.endpoint.bodies('arm/action')[-1]['tolerance'], 2.)

    def test_global_tolerance_updates_direct_requests_and_rejects_invalid_settings(self):
        original = sdk.get_default_tolerance()
        self.addCleanup(sdk.set_default_tolerance, original)
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.DevClient('http://127.0.0.1:8080') as client:
                client.acquire('default-tolerance')
                client.arm_action(sdk.ArmTargets(hand=sdk.Deg(0)))
                self.assertEqual(endpoint.calls[-1][1]['tolerance'], 5.)
                sdk.set_default_tolerance(sdk.Rad(math.pi / 90))
                client.arm_jog('hand', sdk.Deg(1))
                self.assertAlmostEqual(endpoint.calls[-1][1]['tolerance'], 2.)
                client.arm_action(sdk.ArmTargets(hand=sdk.Deg(0)), tolerance=sdk.Deg(3))
                self.assertEqual(endpoint.calls[-1][1]['tolerance'], 3.)
                sdk.set_default_tolerance(sdk.Deg(0))
                client.arm_jog('hand', sdk.Deg(1))
                self.assertEqual(endpoint.calls[-1][1]['tolerance'], 0.)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            for value, error in ((1., TypeError), (None, TypeError), (True, TypeError),
                                 (sdk.Deg(-1), ValueError), (sdk.Rad(-1), ValueError),
                                 (sdk.Rad(1e308), ValueError)):
                with self.subTest(value=value):
                    with self.assertRaises(error):
                        sdk.set_default_tolerance(value)
                    self.assertEqual(sdk.get_default_tolerance(), sdk.Deg(0))

    def test_global_tolerance_is_captured_by_new_sync_and_async_actions(self):
        original = sdk.get_default_tolerance()
        self.addCleanup(sdk.set_default_tolerance, original)
        earlier = sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(0)))
        sdk.set_default_tolerance(sdk.Deg(2))
        with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
            result = client.run_sequence([
                earlier,
                sdk.ArmJog('hand', sdk.Deg(1), speed=sdk.Deg(359), acceleration=sdk.Deg(100000), timeout=2),
                sdk.ArmJog('hand', sdk.Deg(1), speed=sdk.Deg(359), acceleration=sdk.Deg(100000),
                           tolerance=sdk.Deg(3), timeout=2),
            ])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual(self.endpoint.bodies('arm/action')[-1]['tolerance'], 5.)
        self.assertEqual([body['tolerance'] for body in self.endpoint.bodies('arm/jog')], [2., 3.])

        sdk.set_default_tolerance(sdk.Rad(math.pi / 45))
        async def run_async():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                return await client.run_sequence([
                    sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(0)),
                                  speed=sdk.Deg(359), acceleration=sdk.Deg(100000), timeout=2),
                    sdk.ArmJog('hand', sdk.Deg(1), speed=sdk.Deg(359), acceleration=sdk.Deg(100000), timeout=2),
                ])
        result = asyncio.run(run_async())
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertAlmostEqual(self.endpoint.bodies('arm/action')[-1]['tolerance'], 4.)
        self.assertAlmostEqual(self.endpoint.bodies('arm/jog')[-1]['tolerance'], 4.)

    def test_invalid_arm_tolerance_is_rejected_before_any_request(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            for tolerance, error in ((1., TypeError), (sdk.Deg(-1), ValueError),
                                     (sdk.Rad(-.1), ValueError)):
                with self.subTest(tolerance=tolerance):
                    with self.assertRaises(error):
                        sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(1)), tolerance=tolerance)
                    with self.assertRaises(error):
                        sdk.ArmJog('hand', sdk.Deg(1), tolerance=tolerance)
        self.assertEqual(self.endpoint.calls, [])

    def test_managed_sequences_validate_all_steps_and_convert_each_unit(self):
        with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
            self.endpoint.calls.clear()
            with self.assertRaises((TypeError, ValueError)):
                sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(30), shoulder=sdk.Rad(math.pi / 2)))
            with self.assertRaises(ValueError):
                sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(30)), speed=sdk.Rad(math.pi))
            with self.assertRaises(ValueError):
                sdk.ArmJog('elbow', sdk.Deg(5), acceleration=sdk.Rad(math.pi))
            targets = sdk.ArmTargets(base=sdk.Deg(30))
            sdk.ArmAction(targets)
            with self.assertRaises(AttributeError):
                targets.shoulder = sdk.Rad(math.pi / 2)
            with self.assertRaises((TypeError, ValueError)):
                client.run_sequence([sdk.ArmJog('elbow', sdk.Deg(5)), object()])
            self.assertEqual(self.endpoint.calls, [])
            steps = [sdk.ArmAction(sdk.ArmTargets(base=sdk.Rad(math.pi / 6)),
                                   speed=sdk.Rad(359 * math.pi / 180), acceleration=self.angle(sdk.Rad, 1000 * math.pi)),
                     sdk.ArmJog('elbow', sdk.Deg(5), speed=sdk.Deg(359), acceleration=sdk.Deg(100000)),
                     sdk.ArmJog('elbow', sdk.Rad(math.pi / 6), speed=sdk.Rad(359 * math.pi / 180),
                                acceleration=self.angle(sdk.Rad, 1000 * math.pi))]
            result = client.run_sequence(steps)
            self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
            self.assertAlmostEqual(result.results[-1].operation.observed_position_deg.elbow, 35)
        async def run_async():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                result = await client.run(sdk.ArmJog('elbow', sdk.Rad(math.pi / 4),
                    speed=sdk.Rad(359 * math.pi / 180), acceleration=self.angle(sdk.Rad, 1000 * math.pi), timeout=3))
                self.assertEqual(result.phase, 'completed', result)
                self.assertAlmostEqual(result.operation.observed_position_deg.elbow, 80)
        asyncio.run(run_async())
        self.assertAlmostEqual(self.endpoint.bodies('arm/jog')[-1]['speed'], 359.0)

    def test_managed_radians_match_synthetic_hardware_acknowledgements(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/test-only', transport=transport)
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(control)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                targets = sdk.ArmTargets(base=sdk.Rad(math.pi / 2), shoulder=sdk.Rad(0), elbow=sdk.Rad(0),
                                         wrist=sdk.Rad(0), hand=sdk.Rad(math.pi / 4))
                result = client.run(sdk.ArmAction(targets, speed=sdk.Rad(math.pi),
                                                  acceleration=sdk.Rad(math.pi), timeout=3))
                self.assertEqual(result.phase, 'completed', result)
                self.assertAlmostEqual(transport.targets[0][0]['b'], 90)
                self.assertAlmostEqual(transport.targets[0][0]['h'], 45)
                self.assertAlmostEqual(transport.targets[0][1], 180)
                result = client.run(sdk.ArmJog('shoulder', sdk.Rad(math.pi / 180),
                                               speed=sdk.Rad(math.pi / 2),
                                               acceleration=self.angle(sdk.Rad, 1000 * math.pi), timeout=3))
                self.assertEqual(result.phase, 'completed', result)
                self.assertAlmostEqual(endpoint.bodies('arm/jog')[0]['delta'], 1)
                self.assertAlmostEqual(endpoint.bodies('arm/jog')[0]['acceleration'], 180000)
                self.assertAlmostEqual(transport.targets[-1][0]['s'], 1)

    def test_hardware_sequence_advances_after_feedback_completion(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/test-only', transport=transport)
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(control)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                     wrist=sdk.Deg(0), hand=sdk.Deg(10))
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                result = client.run_sequence([
                    sdk.ArmAction(targets, timeout=4),
                    sdk.ArmJog('hand', sdk.Deg(-5), speed=sdk.Deg(359), acceleration=sdk.Deg(100000),
                               tolerance=sdk.Deg(2), timeout=4),
                ])
            async def run_async():
                async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                    return await client.run(sdk.ArmJog('hand', sdk.Deg(-1), speed=sdk.Deg(359),
                                                       acceleration=sdk.Deg(100000), timeout=3))
            async_result = asyncio.run(run_async())
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results], ['completed', 'completed'])
        self.assertEqual(result.results[-1].operation.observed_position_deg.hand, 5.)
        self.assertEqual(endpoint.bodies('arm/jog')[-2]['tolerance'], 2.)
        self.assertEqual(async_result.phase, 'completed', async_result)
        self.assertEqual(async_result.operation.observed_position_deg.hand, 4.)
        self.assertEqual(endpoint.bodies('arm/jog')[-1]['tolerance'], 5.)

        unverified = ControlEndpoint(control)
        feedback = {'position_deg': dict(transport.position, h=-5.), 'moving': False,
                    'observed': True, 'motion_enabled': True, 'reason': None}
        with patch.object(transport, 'read_state', return_value=feedback), \
                patch('lite3.sdk._client.build_opener', return_value=unverified):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                with self.assertRaises(sdk.VerificationError) as caught:
                    client.run_sequence([
                        sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(5)), timeout=2),
                        sdk.ArmJog('hand', sdk.Deg(1), timeout=2),
                    ])
        outcome = caught.exception.result
        self.assertEqual(outcome.status, sdk.SequenceStatus.FAILED)
        self.assertEqual(outcome.trace[0].phase, 'failed')
        self.assertIsNone(outcome.trace[1])
        self.assertEqual(unverified.bodies('arm/jog'), [])

    def test_only_relaxed_sequences_continue_after_out_of_tolerance(self):
        feedback = {'position_deg': dict.fromkeys('bsewh', 0.), 'moving': False, 'observed': True,
                    'motion_enabled': True, 'reason': None}
        actions = [sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(6)),
                                 speed=sdk.Deg(359), acceleration=sdk.Deg(100000), interpolation='quintic'),
                   sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(0)),
                                 speed=sdk.Deg(359), acceleration=sdk.Deg(100000), interpolation='quintic')]
        with patch.object(self.transport, 'read_state', return_value=feedback):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                with self.assertRaises(sdk.VerificationError) as caught:
                    client.run_sequence(actions)
                stopped = caught.exception.result
                self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
                sdk.set_default_strict(False)
                result = client.run_sequence(actions)
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results], ['failed', 'completed'])
        self.assertEqual(stopped.status, sdk.SequenceStatus.FAILED, stopped)
        self.assertEqual(stopped.reason_code, sdk.ReasonCode.TARGET_OUTSIDE_TOLERANCE)
        for sequence in (stopped, result):
            missed = sequence.trace[0]
            self.assertEqual(missed.reason_code, sdk.ReasonCode.TARGET_OUTSIDE_TOLERANCE)
            self.assertEqual(missed.operation.observed_position_deg.hand, 0.)
            self.assertEqual(missed.operation.target_position_deg.hand, 6.)
        self.assertEqual(stopped.trace[0].phase, 'failed')
        self.assertIsNone(stopped.trace[1])
        self.assertEqual(len(self.endpoint.bodies('arm/action')), 3)

    def test_managed_run_rejects_mismatched_tolerance_or_completion_evidence(self):
        for mismatch in ('tolerance', 'feedback'):
            with self.subTest(mismatch=mismatch):
                transport = FakeTransport()
                gateway = ArmMotionGateway('/dev/test-only', transport=transport)
                control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
                control.start()
                self.addCleanup(control.close)

                class MismatchedEndpoint(ControlEndpoint):
                    def open(self, request, timeout):
                        response = super().open(request, timeout)
                        path = request.full_url.split('/api/', 1)[1]
                        if path not in ('arm/action', 'arm/operation'):
                            return response
                        data = json.loads(response.read())
                        if mismatch == 'tolerance' and path == 'arm/action':
                            data['arm']['hardware_operation']['tolerance_deg'] = 50.
                        if mismatch == 'feedback':
                            operation = data['arm']['hardware_operation'] if path == 'arm/action' else data
                            if operation['phase'] == 'completed':
                                operation['observed_position_deg']['h'] = -100.
                        return HttpResponse(data)

                endpoint = MismatchedEndpoint(control)
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', UserWarning)
                    targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                             wrist=sdk.Deg(0), hand=sdk.Deg(10))
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            client.run(sdk.ArmAction(targets, timeout=2))
                result = caught.exception.result
                self.assertEqual(result.phase, 'unknown', result)
                self.assertEqual(len(endpoint.bodies('arm/action')), 1)

    def test_managed_hardware_rejects_changed_operation_kind(self):
        cases = (('action', 'poll', 'diagnostic'), ('jog', 'submit', 'diagnostic'),
                 ('jog', 'poll', 'diagnostic'))
        for action_type, stage, kind in cases:
            with self.subTest(action_type=action_type, stage=stage, kind=kind):
                transport = FakeTransport()
                gateway = ArmMotionGateway('/dev/test-only', transport=transport)
                control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
                control.start()
                self.addCleanup(control.close)
                if action_type == 'jog':
                    initial = gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
                    self.assertEqual(finish(gateway, initial)['phase'], 'completed')
                if stage == 'poll':
                    transport.read_release = threading.Event()
                    self.addCleanup(transport.read_release.set)

                class ChangedKindEndpoint(ControlEndpoint):
                    def open(self, request, timeout):
                        response = super().open(request, timeout)
                        path = request.full_url.split('/api/', 1)[1]
                        if path != ('arm/' + action_type if stage == 'submit' else 'arm/operation'):
                            return response
                        if stage == 'poll':
                            transport.read_release.set()
                        data = json.loads(response.read())
                        original = data['arm']['hardware_operation'] if stage == 'submit' else data
                        forged = dict(operation_id=original['operation_id'], kind='adaptive_elasticity',
                                      enabled=True, phase='commanded_unverified', reason=None, writes=1,
                                      hold_status='not_needed', stop_verified=False)
                        if stage == 'submit':
                            data['arm']['hardware_operation'] = forged
                            return HttpResponse(data)
                        return HttpResponse(forged)

                endpoint = ChangedKindEndpoint(control)
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', UserWarning)
                    targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                             wrist=sdk.Deg(0), hand=sdk.Deg(10))
                    action = (sdk.ArmAction(targets) if action_type == 'action' else
                              sdk.ArmJog('hand', sdk.Deg(1), speed=sdk.Deg(10)))
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            client.run(action)
                result = caught.exception.result
                self.assertEqual(result.phase, 'unknown', result)


if __name__ == '__main__':
    unittest.main()
