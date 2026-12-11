"""Startup hooks through public clients and controlled HTTP transports."""
import asyncio
from contextlib import redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
import logging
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
        self.status_failure = None
        self.camera_failure = False
        self.notices = StringIO()
        notice_logger = logging.getLogger('lite3.sdk.startup')
        for name, value in (('handlers', [logging.StreamHandler(self.notices)]),
                            ('level', logging.INFO), ('propagate', False)):
            setting = patch.object(notice_logger, name, value)
            setting.start()
            self.addCleanup(setting.stop)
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

    def notice_text(self):
        self.assertTrue(sdk.flush_logging(timeout=1))
        return self.notices.getvalue()

    def assert_default_output(self, output, client_name):
        self.assertIn('DogStatus(', output)
        self.assertIn('ArmStatus(', output)
        self.assertIn('CameraSourceCatalog(sources=[], selected=None)', output)
        notice = self.notice_text()
        self.assertIn('default startup hook', notice)
        self.assertIn(client_name, notice)
        self.assertIn('/startup-hook/', notice)


class SyncStartupTests(StartupEnvironment, unittest.TestCase):
    def client(self, **kwargs):
        return sdk.ManagedClient('http://127.0.0.1:8080', **kwargs)

    def test_default_runs_before_body_in_order(self):
        client = self.client()
        self.assertEqual(self.events, [])
        output = StringIO()
        with redirect_stdout(output), client as robot:
            self.assertIn('default startup hook', self.notice_text())
            self.events.append('body')
            self.assertIs(robot, client)
        self.assertEqual(self.events, ['status', 'status', 'status', 'camera', 'body'])
        self.assert_default_output(output.getvalue(), 'ManagedClient')

    def test_each_entry_runs_the_hook(self):
        output = StringIO()
        with redirect_stdout(output), self.client() as robot:
            with robot:
                pass
        self.assertEqual(self.events, ['status', 'status', 'status', 'camera', 'status', 'status', 'camera'])
        self.assertEqual(self.notice_text().count('default startup hook'), 2)

    def test_none_and_custom_hooks_replace_default(self):
        for hook in (None, lambda robot: self.events.append('custom')):
            with self.subTest(hook=hook):
                self.events.clear()
                output = StringIO()
                with redirect_stdout(output), self.client(startup_hook=hook):
                    self.events.append('body')
                self.assertEqual(self.events, ['status', 'body'] if hook is None else ['status', 'custom', 'body'])
                self.assertNotIn('default startup hook', self.notice_text())

    def test_builtin_can_be_passed_or_called_by_custom_hook(self):
        builtin = sdk.default_sync_startup_hook
        output = StringIO()
        with redirect_stdout(output), self.client(startup_hook=builtin):
            pass
        self.assertIn('default startup hook', self.notice_text())
        self.notices.seek(0)
        self.notices.truncate()

        self.events.clear()
        output = StringIO()
        with redirect_stdout(output), self.client(startup_hook=lambda robot: builtin(robot)):
            pass
        self.assertEqual(self.events, ['status', 'status', 'status', 'camera'])
        self.assertNotIn('default startup hook', self.notice_text())

    def test_failed_query_closes_client_before_body(self):
        for failure in ('first status', 'second status', 'camera'):
            with self.subTest(failure=failure):
                self.events.clear()
                self.status_failure = {'first status': 2, 'second status': 3}.get(failure)
                self.camera_failure = failure == 'camera'
                client = self.client()
                with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'unavailable'):
                    with client:
                        self.fail('body must not run')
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
        self.assertEqual(self.events, ['status'])
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            client.get_status()

class AsyncStartupTests(StartupEnvironment, unittest.IsolatedAsyncioTestCase):
    def client(self, **kwargs):
        return sdk.AsyncManagedClient('http://127.0.0.1:8080', **kwargs)

    async def test_default_runs_before_body_in_order(self):
        client = self.client()
        self.assertEqual(self.events, [])
        output = StringIO()
        with redirect_stdout(output):
            async with client as robot:
                self.assertIn('default startup hook', self.notice_text())
                self.events.append('body')
                self.assertIs(robot, client)
        self.assertEqual(self.events, ['status', 'status', 'status', 'camera', 'body'])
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
                self.assertEqual(self.events, ['status', 'body'] if hook is None else ['status', 'custom', 'body'])
                self.assertNotIn('default startup hook', self.notice_text())

    async def test_builtin_can_be_passed_or_called_by_custom_hook(self):
        builtin = sdk.default_async_startup_hook
        output = StringIO()
        with redirect_stdout(output):
            async with self.client(startup_hook=builtin):
                pass
        self.assertIn('default startup hook', self.notice_text())
        self.notices.seek(0)
        self.notices.truncate()

        async def custom(robot):
            await builtin(robot)

        self.events.clear()
        output = StringIO()
        with redirect_stdout(output):
            async with self.client(startup_hook=custom):
                pass
        self.assertEqual(self.events, ['status', 'status', 'status', 'camera'])
        self.assertNotIn('default startup hook', self.notice_text())

    async def test_failed_query_closes_client_before_body(self):
        for failure in ('first status', 'second status', 'camera'):
            with self.subTest(failure=failure):
                self.events.clear()
                self.status_failure = {'first status': 2, 'second status': 3}.get(failure)
                self.camera_failure = failure == 'camera'
                client = self.client()
                with redirect_stdout(StringIO()), self.assertRaisesRegex(RuntimeError, 'unavailable'):
                    async with client:
                        self.fail('body must not run')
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
    def test_both_clients_enter_with_captured_cold_start_feedback(self):
        import socket
        import time
        from types import SimpleNamespace

        from lite3.server.arm.motion import ArmMotionGateway
        from lite3.server.control.service import ControlService
        from lite3.server.dog.state import DogStateReceiver
        from tests.dog_hardware_fixture import captured_startup
        from tests.test_adaptive_elasticity import ElasticTransport
        from tests.test_continuous_managed import ControlEndpoint
        from tests.test_control import DatagramSink

        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot

        def fresh_feedback():
            receiver._accept_datagram(captured_startup(), ('127.0.0.1', 50000))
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
                entered, errors = [], []
                output = StringIO()
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                        patch('lite3.sdk._camera.build_opener', return_value=camera), redirect_stdout(output):
                    try:
                        with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                               heartbeat_interval=.02):
                            entered.append('sync')
                    except RuntimeError as error:
                        errors.append(str(error))

                    async def enter_async():
                        try:
                            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                                              heartbeat_interval=.02):
                                entered.append('async')
                        except RuntimeError as error:
                            errors.append(str(error))

                    asyncio.run(enter_async())
                self.assertEqual(entered, ['sync', 'async'], errors)
                self.assertEqual(output.getvalue().count("initialization='awaiting_first_stand'"), 2)
            finally:
                service.close()
