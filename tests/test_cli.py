"""Checks for CLI authorization and real control requests."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from lite3.sdk import cli
from lite3.sdk import _cli_execution
from lite3.sdk import get_default_tolerance, set_default_tolerance
from tests.test_continuous_managed import ControlEndpoint
from tests.test_r5_full_control import initialized_gateway
from tests.test_dev_client import HttpResponse, control_status
from tests.test_managed_client import ManagedEndpoint


class CliOfflineTests(unittest.TestCase):
    def invoke(self, arguments):
        output, diagnostic = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostic):
            with patch('socket.socket', side_effect=AssertionError('Command used a network socket')):
                code = cli.main(arguments)
        return code, output.getvalue(), diagnostic.getvalue()

    def test_mutation_requires_full_execute_flag_at_every_parser_level(self):
        command = ['dog', 'forward', '--duration', '1', '--transport', 'real']
        cases = [command, ['--exec'] + command, ['dog', '--exec'] + command[1:],
                 command + ['--exec'], command + ['--execut'],
                 ['arm', 'jog', 'elbow', '--delta', '1', '--speed', '1', '--transport', 'real'],
                 ['reset', '--revision', 'observed', '--transport', 'real'],
                 ['dog', 'set-speed', '--transport', 'real']]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

    def test_arm_motion_validates_and_sends_converted_degrees(self):
        base = ['arm', 'action', '--base', str(math.pi / 18), '--speed', str(math.pi),
                '--acceleration', str(1000 * math.pi), '--transport', 'real', '--execute']
        self.assert_argument_error(base)
        self.assert_argument_error(base + ['--unit', 'rad', '--tolerance', '-1'])
        self.assert_argument_error(base + ['--unit', 'rad', '--completion-frequency', '0'])
        self.assert_argument_error(['arm', 'action', '--base', '181', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])
        self.assert_argument_error(['arm', 'jog', 'elbow', '--delta', '1', '--speed', '361', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])
        self.assert_argument_error(['arm', 'jog', 'e', '--delta', '1', '--speed', '1', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])

        gateway, transport = initialized_gateway()
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(ControlApplication(control, gateway))
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            code, output, _ = self.invoke(base + ['--unit', 'rad', '--tolerance', str(math.pi / 90),
                                                  '--completion-frequency', '7.5', '--action-timeout', '3.2',
                                                  '--wait-timeout', '2.1', '--timeout', '.7'])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['result']['phase'], 'completed')
        body = endpoint.bodies('arm/action')[-1]
        self.assertAlmostEqual(body['targets']['b'], 10.)
        self.assertAlmostEqual(body['speed'], 180.)
        self.assertAlmostEqual(body['acceleration'], 180000.)
        self.assertAlmostEqual(body['tolerance'], 2.)
        self.assertEqual(body['completion_frequency'], 7.5)
        self.assertEqual(body['timeout'], 3.2)
        self.assertAlmostEqual(transport.targets[-1][0]['b'], 10.)

        original = get_default_tolerance()
        self.addCleanup(set_default_tolerance, original)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            for tolerance in (cli.Deg(5), cli.Rad(math.pi / 60)):
                set_default_tolerance(tolerance)
                interpolation = ['--interpolation', 'quintic'] if isinstance(tolerance, cli.Deg) else []
                code, output, diagnostic = self.invoke(base + ['--unit', 'rad'] + interpolation)
                self.assertEqual(code, 0, output)
                self.assertIn('INFO', diagnostic)
                self.assertIn('skipped', diagnostic.lower())
                expected = 5. if isinstance(tolerance, cli.Deg) else 3.
                self.assertAlmostEqual(endpoint.bodies('arm/action')[-1]['tolerance'], expected)
                if interpolation:
                    self.assertEqual(endpoint.bodies('arm/action')[-1]['interpolation'], 'quintic')

        operation = {'operation_id': 'arm-1', 'phase': 'failed',
                     'reason': 'target outside tolerance'}
        client = SimpleNamespace(arm_action=lambda *args, **kwargs: {
            'arm': {'simulated': False, 'hardware_operation': operation}})
        args = SimpleNamespace(command='arm.action', action_timeout=30., angle_targets={}, interpolation=None,
                               angle_speed=None, angle_acceleration=None,
                               angle_tolerance=cli.Deg(1), wait_timeout=1, completion_frequency=20)
        with self.assertRaises(cli._ExecutionError) as error:
            cli._arm_jog(args, client, cli._Cancellation(), float('inf'))
        self.assertIs(error.exception.result, operation)

    def test_arm_wait_bounds_http_observation_and_starts_cleanup_at_deadline(self):
        for slow_route in ('arm/operation', 'control/heartbeat'):
            with self.subTest(route=slow_route):
                clock = [10.]
                calls = []
                operation = dict(operation_id='operation-1', kind='hardware_targets', simulated=False,
                                 phase='moving', reason=None, action_started=True, timeout_s=30.,
                                 interpolation=None, requested_targets={'e': 1.}, acceleration_deg_s2=10.,
                                 target_position_deg=None, commanded_position_deg=None, tolerance_deg=5.,
                                 observed_position_deg=None, observed_moving=None, writes=0,
                                 hold_status='not_needed', stop_verified=False)
                state = control_status(lease_active=True)
                state['arm'].update(hardware_operation=operation, capabilities=dict(
                    joints=['e'], asynchronous=True, stop_verified=False, gripper_feedback=True))

                def respond(request, timeout):
                    route = request.full_url.split('/api/')[1]
                    calls.append((route, clock[0], timeout))
                    if route == slow_route:
                        clock[0] += timeout
                        raise TimeoutError('socket read timed out')
                    if route == 'control/acquire':
                        return HttpResponse(dict(lease='owned', status=state))
                    if route == 'arm/operation':
                        return HttpResponse(operation)
                    return HttpResponse(state)

                def sleep(seconds):
                    clock[0] += seconds

                with patch('lite3.sdk._client.build_opener', return_value=SimpleNamespace(open=respond)), \
                        patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                        patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
                    code, output, _ = self.invoke(['arm', 'jog', 'elbow', '--delta', '1', '--speed', '1',
                                                   '--unit', 'deg', '--transport', 'real', '--execute',
                                                   '--timeout', '2', '--wait-timeout', '.15',
                                                   '--completion-frequency', '2'])
                self.assertEqual(code, 1, output)
                result = json.loads(output)
                self.assertEqual(result['result']['operation_id'], operation['operation_id'])
                _, started, timeout = next(call for call in calls if call[0] == slow_route)
                self.assertAlmostEqual(started + timeout, 10.15)
                self.assertEqual(calls[-1][0], 'control/release')
                self.assertAlmostEqual(calls[-1][1], 10.15)
                self.assertEqual(calls[-1][2], 2.)

    def test_slow_completion_checks_do_not_delay_heartbeats(self):
        clock = [100.]
        polls, heartbeats = [], []

        class Client:
            def arm_action(self, *args, **kwargs):
                return {'arm': {'hardware_operation': {'operation_id': 'arm-1', 'phase': 'moving'}}}

            def heartbeat(self, *, deadline):
                heartbeats.append(clock[0])

            def arm_operation(self, operation_id, *, deadline):
                polls.append(clock[0])
                return {'operation_id': operation_id, 'kind': 'hardware_targets', 'phase': 'completed' if len(polls) == 2 else 'moving',
                        'reason': None}

        args = SimpleNamespace(command='arm.action', action_timeout=30., angle_targets={}, interpolation=None,
                               angle_speed=None, angle_acceleration=None, angle_tolerance=cli.Deg(1),
                               wait_timeout=3, completion_frequency=.5)

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
            result = cli._arm_jog(args, Client(), cli._Cancellation(), clock[0] + args.wait_timeout)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(len(polls), 2)
        self.assertAlmostEqual(polls[1] - polls[0], 2.)
        self.assertGreaterEqual(len(heartbeats), 3)
        self.assertLess(max(b - a for a, b in zip(heartbeats, heartbeats[1:])), .5)

    def test_slow_heartbeat_does_not_starve_arm_completion_checks(self):
        clock = [100.]
        polls, heartbeats = [], []

        class Client:
            def arm_action(self, *args, **kwargs):
                return {'arm': {'hardware_operation': {'operation_id': 'arm-1', 'phase': 'moving'}}}

            def heartbeat(self, *, deadline):
                heartbeats.append(clock[0])
                clock[0] += .15

            def arm_operation(self, operation_id, *, deadline):
                polls.append(clock[0])
                return {'operation_id': operation_id, 'kind': 'hardware_targets', 'phase': 'completed' if heartbeats else 'moving',
                        'reason': None}

        args = SimpleNamespace(command='arm.action', action_timeout=30., angle_targets={}, interpolation=None,
                               angle_speed=None, angle_acceleration=None, angle_tolerance=cli.Deg(1),
                               wait_timeout=1, completion_frequency=20)

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
            try:
                result = cli._arm_jog(args, Client(), cli._Cancellation(), clock[0] + args.wait_timeout)
            except cli.DevClientError as error:
                self.fail('Slow heartbeats must leave time to read completion: {}'.format(error))
        self.assertEqual(result['phase'], 'completed')
        self.assertTrue(heartbeats)
        self.assertGreater(polls[-1], heartbeats[0])

    def test_revoked_arm_lease_is_reconciled_without_waiting_for_the_next_poll(self):
        clock = [100.]
        polls = []

        class Client:
            def arm_action(self, *args, **kwargs):
                return {'arm': {'hardware_operation': {'operation_id': 'arm-1', 'phase': 'moving'}}}

            def heartbeat(self, *, deadline):
                raise cli.DevClientError('Lease revoked', 409)

            def arm_operation(self, operation_id, *, deadline):
                polls.append(clock[0])
                return {'operation_id': operation_id, 'kind': 'hardware_targets', 'phase': 'cancelled' if len(polls) == 2 else 'moving',
                        'reason': 'lease revoked'}

        args = SimpleNamespace(command='arm.action', action_timeout=30., angle_targets={}, interpolation=None,
                               angle_speed=None, angle_acceleration=None, angle_tolerance=cli.Deg(1),
                               wait_timeout=2, completion_frequency=.2)

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
            with self.assertRaises(cli._ExecutionError) as error:
                cli._arm_jog(args, Client(), cli._Cancellation(), clock[0] + args.wait_timeout)
        self.assertEqual(error.exception.result['phase'], 'cancelled')
        self.assertLess(polls[-1] - polls[0], 1.)

    def test_dog_preparation_and_action_share_wait_limit_and_leave_time_for_release(self):
        for slow in ('status', 'control/heartbeat'):
            with self.subTest(route=slow):
                clock = [10.]
                endpoint = ManagedEndpoint()
                endpoint.complete = False
                calls = []
                def respond(request, timeout):
                    route = request.full_url.split('/api/')[1]
                    calls.append((route, clock[0], timeout))
                    if route == 'dog/stand-up-if-not':
                        clock[0] += .03
                    if route == slow and endpoint.submitted.is_set():
                        clock[0] += timeout
                        raise TimeoutError('response took too long')
                    return endpoint.open(request, timeout)

                def sleep(seconds):
                    clock[0] += seconds

                with patch('lite3.sdk._client.build_opener', return_value=SimpleNamespace(open=respond)), \
                        patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                        patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
                    code, output, _ = self.invoke(['dog', 'forward', '--duration', '1', '--transport', 'real',
                                                   '--execute', '--timeout', '.5', '--wait-timeout', '.15',
                                                   '--action-timeout', '2.75',
                                                   '--completion-frequency', '2'])
                self.assertEqual(code, 1, output)
                self.assertIn('timed out', json.loads(output)['error'])
                self.assertEqual(endpoint.bodies('dog/action')[0]['timeout'], 2.75)
                self.assertEqual([item[0] for item in calls[-2:]], [slow, 'control/release'])
                self.assertAlmostEqual(calls[-2][1] + calls[-2][2], 10.15)
                self.assertAlmostEqual(calls[-1][1], 10.15)
                self.assertEqual(calls[-1][2], .5)
                self.assertIsNone(endpoint.lease)

    def test_dog_completion_checks_and_heartbeats_use_separate_rates(self):
        clock = [100.]
        polls, heartbeats = [], []
        action = {'id': 'dog-1', 'phase': 'running', 'reason': None}
        state = {'mode': 'hardware', 'estop': False, 'lease_active': True,
                 'dog': {'action': action, 'actions_enabled': True, 'motion_enabled': True,
                         'simulated': False, 'capabilities': {'actions': {}}}}

        class Client:
            def stand_up_if_not(self, *, deadline):
                return state

            def dog_action(self, *args, **kwargs):
                return state

            def heartbeat(self, *, deadline):
                heartbeats.append(clock[0])
                return state

            def status(self, *, deadline):
                polls.append(clock[0])
                if len(polls) == 2:
                    action['phase'] = 'completed'
                return state

        args = SimpleNamespace(command='dog.forward', transport='real', speed=.1, duration=1, action_timeout=30.,
                               wait_timeout=3, completion_frequency=2)

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
            result = cli._dog_action(args, Client(), cli._Cancellation(), clock[0] + args.wait_timeout)
        self.assertEqual(result['dog']['action']['phase'], 'completed')
        self.assertAlmostEqual(polls[1] - polls[0], .5)
        self.assertGreaterEqual(len(heartbeats), 3)

    def test_dog_completion_reported_by_heartbeat_finishes_the_command(self):
        clock = [100.]
        action = {'id': 'dog-1', 'phase': 'running', 'reason': None}
        state = {'mode': 'hardware', 'estop': False, 'lease_active': True,
                 'dog': {'action': action, 'actions_enabled': True, 'motion_enabled': True,
                         'simulated': False, 'capabilities': {'actions': {}}}}

        class Client:
            def stand_up_if_not(self, *, deadline):
                return state

            def dog_action(self, *args, **kwargs):
                return state

            def status(self, *, deadline):
                return state

            def heartbeat(self, *, deadline):
                if action['phase'] == 'completed':
                    raise cli.DevClientError('The completed action released its lease')
                action['phase'] = 'completed'
                return state

        args = SimpleNamespace(command='dog.forward', transport='real', speed=.1, duration=1, action_timeout=30.,
                               wait_timeout=3, completion_frequency=.5)

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(_cli_execution.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(_cli_execution.time, 'sleep', side_effect=sleep):
            try:
                result = cli._dog_action(args, Client(), cli._Cancellation(), clock[0] + args.wait_timeout)
            except cli.DevClientError as error:
                self.fail('A completed action must finish the CLI command: {}'.format(error))
        self.assertEqual(result['dog']['action']['phase'], 'completed')

    def assert_argument_error(self, arguments):
        code, output, diagnostic = self.invoke(arguments)
        self.assertEqual(code, 2, (arguments, output, diagnostic))
        result = json.loads(output)
        self.assertFalse(result['ok'])
        self.assertEqual(result['kind'], 'argument_error')
        self.assertTrue(result['error'])
        self.assertTrue(diagnostic)
        self.assertNotIn('Traceback', diagnostic)


if __name__ == '__main__':
    unittest.main()
