"""Startup hooks through public clients and controlled HTTP transports."""
import asyncio
import json
import threading
import unittest
from contextlib import redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
from unittest.mock import Mock, patch

import lite3.sdk as sdk
from lite3.protocol.common import CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import ElasticTransport
from tests.fixtures.control import ManualClock, captured_startup, hardware_service
from tests.fixtures.http_connection import ControlEndpoint


class CameraResponse(BytesIO):
    def __init__(self):
        super().__init__(json.dumps({'sources': [], 'selected': None}).encode())
        self.status = 200
        self.headers = Message()
        self.headers.add_header('Content-Type', 'application/json')
        self.headers.add_header(CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION)


class StartupControlIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_quiet_entry_and_optional_diagnostics_with_cold_start_feedback(self):
        clock = ManualClock()
        gateway = ArmMotionGateway('/dev/testR5', transport=ElasticTransport())
        control = hardware_service(clock, gateway)
        self.addCleanup(control.close)
        control._dog_state._accept_datagram(captured_startup(), ('127.0.0.1', 50000))
        endpoint = ControlEndpoint(control, gateway)
        url = 'http://127.0.0.1:8080'

        reports = []

        async def diagnose(robot):
            reports.append(await robot.diagnose())

        output = StringIO()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch('lite3.sdk._camera.build_opener') as camera, redirect_stdout(output):
            camera.return_value.open.return_value = CameraResponse()
            async with sdk.Robot(url):
                self.assertFalse(control.status()['lease_active'])
                camera.return_value.open.assert_not_called()
            async with sdk.Robot(url, startup_hook=diagnose):
                self.assertEqual(reports[0].status.dog.feedback.initialization, 'awaiting_first_stand')
                self.assertIsNotNone(reports[0].cameras)
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(camera.return_value.open.call_count, 1)
        self.assertEqual(endpoint.bodies('control/acquire'), [])

    async def test_named_profile_is_loaded_on_entry_and_hook_failure_closes_the_tunnel(self):
        service = ControlService(dog_enabled=False)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service)
        tunnel = Mock(url='http://127.0.0.1:8080')
        profile = sdk.Profile(name='lab', constraints={'max_duration': .25})

        async def hook(robot):
            self.assertTrue(robot.compatibility.control)
            self.assertEqual(robot.constraints, profile.constraints)
            raise RuntimeError('Inspection failed')

        with patch('lite3.sdk.managed.robot.load_profile', return_value=profile) as load, \
                patch('lite3.sdk.managed.robot.Connection.open', return_value=tunnel) as connect, \
                patch('lite3.sdk._client.build_opener', return_value=endpoint):
            robot = sdk.Robot.from_profile('lab', startup_hook=hook)
            load.assert_not_called()
            connect.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'Inspection failed'):
                async with robot:
                    self.fail('The failed hook must prevent entry')
            load.assert_called_once_with('lab')
            connect.assert_called_once_with(profile, password=None)
        tunnel.close.assert_called_once_with()
        self.assertEqual(endpoint.bodies('control/acquire'), [])

    async def test_cancellation_while_opening_ssh_waits_for_the_worker_and_closes_the_tunnel(self):
        service = ControlService(dog_enabled=False)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service)
        tunnel = Mock(url='http://127.0.0.1:8080')
        entered, proceed = threading.Event(), threading.Event()

        def open_tunnel(profile, *, password):
            entered.set()
            proceed.wait(1)
            return tunnel

        with patch('lite3.sdk.managed.robot.Connection.open', side_effect=open_tunnel) as connect, \
                patch('lite3.sdk._client.build_opener', return_value=endpoint):
            robot = sdk.Robot.from_ssh(host='192.168.1.103')
            connect.assert_not_called()
            task = asyncio.create_task(robot.__aenter__())
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, .5))
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
            finally:
                proceed.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        tunnel.close.assert_called_once_with()
        self.assertEqual(endpoint.bodies('control/acquire'), [])
