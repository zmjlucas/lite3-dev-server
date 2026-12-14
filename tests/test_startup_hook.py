"""Startup hooks through public clients and controlled HTTP transports."""
import asyncio
import json
import unittest
from contextlib import redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.server.arm.motion import ArmMotionGateway
from tests.fixtures.arm import ElasticTransport
from tests.fixtures.control import ManualClock, captured_startup, hardware_service
from tests.fixtures.http_connection import ControlEndpoint


class CameraResponse(BytesIO):
    def __init__(self):
        super().__init__(json.dumps({'sources': [], 'selected': None}).encode())
        self.status = 200
        self.headers = Message()
        self.headers.add_header('Content-Type', 'application/json')
        self.headers.add_header(sdk.CAMERA_PROTOCOL_HEADER, sdk.CAMERA_PROTOCOL_VERSION)


class StartupControlIntegrationTests(unittest.TestCase):
    def test_both_clients_enter_with_captured_cold_start_feedback(self):
        clock = ManualClock()
        gateway = ArmMotionGateway('/dev/testR5', transport=ElasticTransport())
        control = hardware_service(clock, gateway)
        self.addCleanup(control.close)
        control._dog_state._accept_datagram(captured_startup(), ('127.0.0.1', 50000))
        endpoint = ControlEndpoint(control, gateway)
        url = 'http://127.0.0.1:8080'

        async def enter_async():
            async with sdk.AsyncManagedClient(url):
                self.assertFalse(control.status()['lease_active'])

        output = StringIO()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch('lite3.sdk._camera.build_opener') as camera, redirect_stdout(output):
            camera.return_value.open.side_effect = [CameraResponse(), CameraResponse()]
            with sdk.ManagedClient(url):
                self.assertFalse(control.status()['lease_active'])
            asyncio.run(enter_async())
        self.assertEqual(output.getvalue().count("initialization='awaiting_first_stand'"), 2)
        self.assertEqual(camera.return_value.open.call_count, 2)
        self.assertEqual(endpoint.bodies('control/acquire'), [])
