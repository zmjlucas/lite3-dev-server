"""Completion-check frequency through the public SDK and control service."""
import asyncio
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import _client as wire_client
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from tests.test_continuous_managed import ControlEndpoint
from tests.test_dev_client import arm_operation
from tests.test_r5_full_control import initialized_gateway


class CompletionFrequencyTests(unittest.TestCase):
    def setUp(self):
        self.setter = getattr(sdk, 'set_default_completion_frequency', None)
        self.getter = getattr(sdk, 'get_default_completion_frequency', None)
        self.assertTrue(callable(self.setter), 'the SDK must expose the frequency setter')
        self.assertTrue(callable(self.getter), 'the SDK must expose the frequency getter')
        original = self.getter()
        self.addCleanup(self.setter, original)

    def control_endpoint(self, endpoint_type=ControlEndpoint):
        gateway, transport = initialized_gateway()
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        return endpoint_type(ControlApplication(control, gateway)), transport

    def test_default_rejects_invalid_frequency_and_keeps_the_previous_value(self):
        self.setter(10)
        self.assertEqual(self.getter(), 10)
        for value in (0, -1, True, None, '20', float('nan'), float('inf')):
            with self.subTest(value=value), self.assertRaises((TypeError, ValueError)):
                self.setter(value)
            self.assertEqual(self.getter(), 10)

    def test_sequence_captures_the_default_for_all_arm_actions(self):
        setter = self.setter

        class ChangingEndpoint(ControlEndpoint):
            def open(self, request, timeout):
                response = super().open(request, timeout)
                if request.full_url.endswith('/api/arm/action') and len(self.bodies('arm/action')) == 1:
                    setter(250)
                return response

        self.setter(10)
        endpoint, _ = self.control_endpoint(ChangingEndpoint)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as robot:
                result = robot.run_sequence([sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(5)), timeout=2),
                                             sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(6)), timeout=2)])
                self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
                result = robot.run(sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(7)), timeout=2))
                self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([body.get('completion_frequency') for body in endpoint.bodies('arm/action')],
                         [10, 10, 250])

    def test_direct_and_async_clients_forward_the_current_default(self):
        self.setter(12.5)
        endpoint, _ = self.control_endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.DevClient('http://127.0.0.1:8080') as client:
                client.acquire('rate-test')
                status = client.arm_action(sdk.ArmTargets(hand=sdk.Deg(5)))
                client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=1, poll_interval=.002)
                status = client.arm_jog('hand', sdk.Deg(1), speed=sdk.Deg(359), acceleration=sdk.Deg(100000))
                client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=1, poll_interval=.002)

            async def run():
                async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as client:
                    return await client.run(sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(7)), timeout=1))

            self.assertEqual(asyncio.run(run()).phase, 'completed')
        self.assertEqual([body.get('completion_frequency') for body in endpoint.bodies('arm/action')], [12.5, 12.5])
        self.assertEqual(endpoint.bodies('arm/jog')[0].get('completion_frequency'), 12.5)

    def test_managed_completion_poll_uses_the_execution_snapshot(self):
        stopped = threading.Event()
        setter = self.setter

        class ChangingEndpoint(ControlEndpoint):
            def open(self, request, timeout):
                response = super().open(request, timeout)
                if request.full_url.endswith('/api/arm/operation'):
                    polls = len(self.bodies('arm/operation'))
                    if polls == 1:
                        setter(500)
                    if polls == 3:
                        stopped.set()
                return response

        self.setter(50)
        endpoint, transport = self.control_endpoint(ChangingEndpoint)

        def feedback():
            return {'position_deg': dict(transport.position), 'moving': not stopped.is_set(),
                    'observed': True, 'motion_enabled': True, 'reason': None}

        with patch.object(transport, 'read_state', side_effect=feedback), \
                patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                result = robot.run(sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(5)), timeout=2))
        self.assertEqual(result.phase, 'completed', result)
        starts = [at for path, _, at in endpoint.calls if path == 'arm/operation']
        self.assertGreaterEqual(len(starts), 3)
        self.assertTrue(all(b - a >= .016 for a, b in zip(starts, starts[1:])), starts)
        self.assertEqual(endpoint.bodies('arm/action')[0]['completion_frequency'], 50)

    def test_direct_wait_schedules_from_request_starts_and_honors_override(self):
        self.setter(20)
        for explicit_interval, expected in ((None, .05), (.1, .1)):
            with self.subTest(interval=explicit_interval):
                clock = [100.]
                starts = []
                client = wire_client.DevClient('http://127.0.0.1:8080')

                def request(path, validate, body=None, *args, **kwargs):
                    starts.append(clock[0])
                    clock[0] += .03
                    return dict(arm_operation(), phase='completed' if len(starts) == 3 else 'moving')

                def sleep(seconds):
                    clock[0] += seconds

                fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
                with patch.object(wire_client, 'time', fake_time), patch.object(client, '_request', side_effect=request):
                    kwargs = {} if explicit_interval is None else {'poll_interval': explicit_interval}
                    result = client.wait_arm_operation('operation-1', timeout=1, renew_lease=False, **kwargs)
                self.assertEqual(result['phase'], 'completed')
                self.assertAlmostEqual(starts[1] - starts[0], expected, places=6)
                self.assertAlmostEqual(starts[2] - starts[1], expected, places=6)

    def test_observer_timeout_only_stops_waiting(self):
        self.setter(20)
        clock = [100.]
        paths = []
        client = sdk.DevClient('http://127.0.0.1:8080')

        def request(path, validate, body=None, *args, **kwargs):
            paths.append(path)
            return arm_operation()

        def sleep(seconds):
            clock[0] += seconds

        fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        with patch.object(wire_client, 'time', fake_time), patch.object(client._client, '_request', side_effect=request):
            with self.assertRaises(sdk.DevClientTimeout):
                client.wait_arm_operation('operation-1', timeout=.12, renew_lease=False)
        self.assertEqual(paths, ['arm/operation', 'arm/operation', 'arm/operation'])

    def test_revoked_lease_triggers_immediate_operation_reconciliation(self):
        clock = [100.]
        polls, heartbeats = [], []
        client = wire_client.DevClient('http://127.0.0.1:8080')
        client._lease = 'owned'

        def request(path, validate, body=None, *args, **kwargs):
            if path == 'arm/operation':
                polls.append(clock[0])
                return dict(arm_operation(), phase='cancelled' if len(polls) == 2 else 'moving')
            heartbeats.append(clock[0])
            if len(heartbeats) == 2:
                raise wire_client.DevClientError('Lease revoked', 409)
            return {'dog': {'action': None}, 'lease_active': True}

        def sleep(seconds):
            clock[0] += seconds

        fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
        with patch.object(wire_client, 'time', fake_time), patch.object(client, '_request', side_effect=request):
            try:
                result = client.wait_arm_operation('operation-1', timeout=2, poll_interval=5,
                                                   heartbeat_interval=.5)
            except wire_client.DevClientTimeout as error:
                self.fail('A revoked lease must trigger an operation read: {}'.format(error))
        self.assertEqual(result['phase'], 'cancelled')
        self.assertAlmostEqual(polls[-1] - heartbeats[-1], 0.)


if __name__ == '__main__':
    unittest.main()
