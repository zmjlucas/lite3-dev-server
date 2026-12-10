"""Startup hooks through public clients and controlled HTTP transports."""
import asyncio
from contextlib import redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
import unittest
import warnings
from unittest.mock import patch

from tests.test_managed_client import ManagedEndpoint
import lite3.sdk as sdk


class CameraResponse(BytesIO):
    def __init__(self):
        super().__init__(json.dumps({'sources': [], 'selected': None}).encode())
        self.status = 200
        self.headers = Message()
        self.headers.add_header('Content-Type', 'application/json')
        self.headers.add_header(sdk.CAMERA_PROTOCOL_HEADER, sdk.CAMERA_PROTOCOL_VERSION)


class StartupEnvironment:
    def setUp(self):
        self.events = []
        self.results = []
        self.status_failure = None
        self.camera_failure = False
        environment = self

        class Endpoint(ManagedEndpoint):
            def open(self, request, timeout):
                if request.full_url.endswith('/api/status'):
                    environment.events.append('status')
                    if environment.status_failure == environment.events.count('status'):
                        raise RuntimeError('status unavailable')
                return super().open(request, timeout)

        class CameraEndpoint:
            def open(self, request, timeout):
                environment.events.append('camera')
                if environment.camera_failure:
                    raise RuntimeError('camera unavailable')
                return CameraResponse()

        control = patch('lite3.sdk._client.build_opener', return_value=Endpoint())
        camera = patch('lite3.sdk._camera.build_opener', return_value=CameraEndpoint())
        control.start()
        camera.start()
        self.addCleanup(control.stop)
        self.addCleanup(camera.stop)

    def action(self, action, timeout=30.0):
        self.events.append((type(action).__name__, action.enabled))
        if self.results:
            return self.results.pop(0)
        return sdk.ActionResult('commanded_unverified')

    def assert_default_output(self, output, client_name):
        self.assertIn('DogStatus(', output)
        self.assertIn('ArmStatus(', output)
        self.assertIn('CameraSourceCatalog(sources=[], selected=None)', output)
        self.assertGreaterEqual(output.lower().count('unverified'), 2)
        self.assertIn('[notice]', output)
        self.assertIn(client_name, output)
        self.assertIn('/startup-hook/', output)


class SyncStartupTests(StartupEnvironment, unittest.TestCase):
    def client(self, **kwargs):
        client = sdk.ManagedClient('http://127.0.0.1:8080', **kwargs)
        action = patch.object(client._managed, 'run', side_effect=self.action)
        action.start()
        self.addCleanup(action.stop)
        return client

    def test_default_runs_before_body_in_order(self):
        client = self.client()
        self.assertEqual(self.events, [])
        output = StringIO()
        with redirect_stdout(output), client as robot:
            self.assertIn('[notice]', output.getvalue())
            self.events.append('body')
            self.assertIs(robot, client)
        self.assertEqual(self.events, ['status', 'status', 'camera',
                                      ('SetAdaptiveElasticity', True), ('SetAutonomous', True), 'body'])
        self.assert_default_output(output.getvalue(), 'ManagedClient')

    def test_completed_results_pass_and_each_entry_runs_the_hook(self):
        self.results = [sdk.ActionResult('completed') for _ in range(4)]
        output = StringIO()
        with redirect_stdout(output), self.client() as robot:
            with robot:
                pass
        self.assertEqual(self.events.count(('SetAdaptiveElasticity', True)), 2)
        self.assertEqual(self.events.count(('SetAutonomous', True)), 2)
        self.assertEqual(output.getvalue().count('[notice]'), 2)
        self.assertIn('command completed', output.getvalue())

    def test_none_and_custom_hooks_replace_default(self):
        for hook in (None, lambda robot: self.events.append('custom')):
            with self.subTest(hook=hook):
                self.events.clear()
                output = StringIO()
                with redirect_stdout(output), self.client(startup_hook=hook):
                    self.events.append('body')
                self.assertEqual(self.events, ['body'] if hook is None else ['custom', 'body'])
                self.assertNotIn('[notice]', output.getvalue())

    def test_builtin_can_be_passed_or_called_by_custom_hook(self):
        builtin = sdk.default_sync_startup_hook
        output = StringIO()
        with redirect_stdout(output), self.client(startup_hook=builtin):
            pass
        self.assertIn('[notice]', output.getvalue())

        self.events.clear()
        output = StringIO()
        with redirect_stdout(output), self.client(startup_hook=lambda robot: builtin(robot)):
            pass
        self.assertEqual(self.events[-2:], [('SetAdaptiveElasticity', True), ('SetAutonomous', True)])
        self.assertNotIn('[notice]', output.getvalue())

    def test_failed_query_closes_client_before_body(self):
        for failure in ('first status', 'second status', 'camera'):
            with self.subTest(failure=failure):
                self.events.clear()
                self.status_failure = {'first status': 1, 'second status': 2}.get(failure)
                self.camera_failure = failure == 'camera'
                client = self.client()
                with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'unavailable'):
                    with client:
                        self.fail('body must not run')
                self.assertFalse(any(isinstance(event, tuple) for event in self.events))
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    client.get_status()

    def test_unsuccessful_action_results_stop_and_close(self):
        failures = [sdk.ActionResult(phase, reason='failed')
                    for phase in ('fault', 'timed_out', 'unknown', 'cancelled', 'commanded_out_of_tolerance')]
        failures.append(sdk.ActionResult('commanded_unverified', cleanup_error='release failed'))
        for result in failures:
            with self.subTest(result=result):
                self.events.clear()
                self.results = [result]
                client = self.client()
                output = StringIO()
                with redirect_stdout(output), self.assertRaises(RuntimeError):
                    with client:
                        self.fail('body must not run')
                self.assertEqual(self.events[-1], ('SetAdaptiveElasticity', True))
                self.assertNotIn('[notice]', output.getvalue())
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    client.get_status()

    def test_custom_hook_error_preserved_if_close_also_fails(self):
        def fail_startup(robot):
            raise ValueError('startup failed')

        client = self.client(startup_hook=fail_startup)
        close = client.close

        def fail_close():
            close()
            raise RuntimeError('close failed')

        with patch.object(client, 'close', side_effect=fail_close):
            with self.assertRaisesRegex(ValueError, 'startup failed') as error:
                with client:
                    self.fail('body must not run')
        self.assertIsInstance(error.exception.__cause__, RuntimeError)

    def test_async_hook_is_rejected_and_closed_before_sync_body(self):
        client = self.client(startup_hook=sdk.default_async_startup_hook)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always', RuntimeWarning)
            with self.assertRaisesRegex(TypeError, 'synchronous'):
                with client:
                    self.fail('body must not run')
        self.assertFalse(any(isinstance(item.message, RuntimeWarning) for item in caught))
        self.assertEqual(self.events, [])
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            client.get_status()

    def test_second_command_failure_reports_reason_and_closes(self):
        self.results = [sdk.ActionResult('commanded_unverified'), sdk.ActionResult('fault', reason='mode denied')]
        client = self.client()
        with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'mode denied'):
            with client:
                self.fail('body must not run')
        self.assertEqual(self.events[-2:], [('SetAdaptiveElasticity', True), ('SetAutonomous', True)])
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            client.get_status()


class AsyncStartupTests(StartupEnvironment, unittest.IsolatedAsyncioTestCase):
    def client(self, **kwargs):
        client = sdk.AsyncManagedClient('http://127.0.0.1:8080', **kwargs)

        async def run_action(action, timeout=30.0):
            return self.action(action, timeout)

        action = patch.object(client._managed, 'run', side_effect=run_action)
        action.start()
        self.addCleanup(action.stop)
        return client

    async def test_default_runs_before_body_in_order(self):
        client = self.client()
        self.assertEqual(self.events, [])
        output = StringIO()
        with redirect_stdout(output):
            async with client as robot:
                self.assertIn('[notice]', output.getvalue())
                self.events.append('body')
                self.assertIs(robot, client)
        self.assertEqual(self.events, ['status', 'status', 'camera',
                                      ('SetAdaptiveElasticity', True), ('SetAutonomous', True), 'body'])
        self.assert_default_output(output.getvalue(), 'AsyncManagedClient')

    async def test_none_and_custom_hooks_replace_default(self):
        async def custom(robot):
            self.events.append('custom')
            return False

        for hook in (None, custom):
            with self.subTest(hook=hook):
                self.events.clear()
                output = StringIO()
                with redirect_stdout(output):
                    async with self.client(startup_hook=hook):
                        self.events.append('body')
                self.assertEqual(self.events, ['body'] if hook is None else ['custom', 'body'])
                self.assertNotIn('[notice]', output.getvalue())

    async def test_builtin_can_be_passed_or_called_by_custom_hook(self):
        builtin = sdk.default_async_startup_hook
        output = StringIO()
        with redirect_stdout(output):
            async with self.client(startup_hook=builtin):
                pass
        self.assertIn('[notice]', output.getvalue())

        async def custom(robot):
            await builtin(robot)

        self.events.clear()
        output = StringIO()
        with redirect_stdout(output):
            async with self.client(startup_hook=custom):
                pass
        self.assertEqual(self.events[-2:], [('SetAdaptiveElasticity', True), ('SetAutonomous', True)])
        self.assertNotIn('[notice]', output.getvalue())

    async def test_failed_query_closes_client_before_body(self):
        for failure in ('first status', 'second status', 'camera'):
            with self.subTest(failure=failure):
                self.events.clear()
                self.status_failure = {'first status': 1, 'second status': 2}.get(failure)
                self.camera_failure = failure == 'camera'
                client = self.client()
                with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'unavailable'):
                    async with client:
                        self.fail('body must not run')
                self.assertFalse(any(isinstance(event, tuple) for event in self.events))
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    await client.get_status()

    async def test_unsuccessful_action_results_stop_and_close(self):
        failures = [sdk.ActionResult(phase, reason='failed')
                    for phase in ('fault', 'timed_out', 'unknown', 'cancelled', 'commanded_out_of_tolerance')]
        failures.append(sdk.ActionResult('commanded_unverified', cleanup_error='release failed'))
        for result in failures:
            with self.subTest(result=result):
                self.events.clear()
                self.results = [result]
                client = self.client()
                output = StringIO()
                with redirect_stdout(output), self.assertRaises(RuntimeError):
                    async with client:
                        self.fail('body must not run')
                self.assertEqual(self.events[-1], ('SetAdaptiveElasticity', True))
                self.assertNotIn('[notice]', output.getvalue())
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    await client.get_status()

    async def test_custom_hook_error_preserved_if_close_also_fails(self):
        async def fail_startup(robot):
            raise ValueError('startup failed')

        client = self.client(startup_hook=fail_startup)
        close = client.aclose

        async def fail_close():
            await close()
            raise RuntimeError('close failed')

        with patch.object(client, 'aclose', side_effect=fail_close):
            with self.assertRaisesRegex(ValueError, 'startup failed') as error:
                async with client:
                    self.fail('body must not run')
        self.assertIsInstance(error.exception.__cause__, RuntimeError)

    async def test_second_command_failure_reports_reason_and_closes(self):
        self.results = [sdk.ActionResult('commanded_unverified'), sdk.ActionResult('fault', reason='mode denied')]
        client = self.client()
        with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'mode denied'):
            async with client:
                self.fail('body must not run')
        self.assertEqual(self.events[-2:], [('SetAdaptiveElasticity', True), ('SetAutonomous', True)])
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            await client.get_status()

    async def test_cancelled_hook_closes_client(self):
        async def cancel(robot):
            raise asyncio.CancelledError()

        client = self.client(startup_hook=cancel)
        with self.assertRaises(asyncio.CancelledError):
            async with client:
                self.fail('body must not run')
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            await client.get_status()


class StartupControlIntegrationTests(unittest.TestCase):
    def test_both_clients_send_the_default_commands_through_managed_control(self):
        import socket
        import time
        from types import SimpleNamespace

        from lite3.server.arm.motion import ArmMotionGateway
        from lite3.server.control.service import ControlService
        from lite3.server.dog.state import DogStateReceiver
        from tests.test_adaptive_elasticity import ElasticTransport
        from tests.test_continuous_managed import ControlEndpoint
        from tests.test_control import DatagramSink
        from tests.test_dog_state import state_packet

        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot

        def fresh_feedback():
            receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            return snapshot()

        sink = DatagramSink()
        real_socket = socket.socket

        def socket_factory(*args, **kwargs):
            if args[:2] == (socket.AF_INET, socket.SOCK_DGRAM):
                return sink
            return real_socket(*args, **kwargs)

        transport = ElasticTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        camera = SimpleNamespace(open=lambda request, timeout: CameraResponse())
        with patch.object(receiver, 'snapshot', side_effect=fresh_feedback), patch.object(receiver, 'start'), \
                patch('lite3.server.control.service.socket.socket', side_effect=socket_factory), \
                patch('lite3.server.control.service.STOP_BURSTS', 1):
            service = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=receiver,
                                     arm_gateway=gateway, clock=clock)
            service.start()
            try:
                endpoint = ControlEndpoint(service)
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                        patch('lite3.sdk._camera.build_opener', return_value=camera), redirect_stdout(StringIO()):
                    with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, heartbeat_interval=.02):
                        pass

                    async def enter_async():
                        async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                                          heartbeat_interval=.02):
                            pass

                    asyncio.run(enter_async())
                self.assertEqual([body['enabled'] for body in endpoint.bodies('arm/adaptive-elasticity')],
                                 [True, True])
                self.assertEqual([body['enabled'] for body in endpoint.bodies('dog/set-autonomous')], [True, True])
                self.assertEqual([write['mode'] for write in transport.port.writes], [1, 1])
                self.assertFalse(service.status()['lease_active'])
            finally:
                service.close()
