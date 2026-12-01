"""Canonical SDK names keep the existing request and result contracts."""
import asyncio
import inspect
import unittest
from unittest.mock import patch

import lite3_dev_server as sdk
from tests.test_managed_client import ManagedEndpoint


class NamingApiTests(unittest.TestCase):
    def test_direct_client_set_speed_uses_the_existing_protocol(self):
        self.assertTrue(hasattr(sdk, 'DevClient'))
        endpoint = ManagedEndpoint()
        with patch('lite3_dev_server._client.build_opener', return_value=endpoint):
            with sdk.DevClient('http://127.0.0.1:8080') as robot:
                robot.acquire()
                self.assertEqual(robot.set_speed('high').dog.speed_level, 'high')
                self.assertFalse(hasattr(robot, 'setSpeed'))
        self.assertEqual(endpoint.bodies('dog/set-speed'),
                         [{'lease': 'lease-1', 'seq': 1, 'level': 'high'}])
        self.assertFalse(hasattr(sdk, 'devClient'))

    def test_async_client_set_speed_uses_the_existing_protocol(self):
        self.assertTrue(hasattr(sdk, 'AsyncManagedClient'))
        for name in sdk.__all__:
            if inspect.isclass(getattr(sdk, name)):
                self.assertTrue(name[0].isupper(), name)
        for client_type in (sdk.DevClient, sdk.ManagedClient, sdk.AsyncManagedClient):
            for old_name in ('setSpeed', 'setAutonomous', 'standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot'):
                self.assertFalse(hasattr(client_type, old_name), (client_type, old_name))
        endpoint = ManagedEndpoint()

        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002) as robot:
                result = await robot.set_speed('medium')
                self.assertEqual(result.phase, 'completed')
                self.assertEqual(result.status.dog.speed_level, 'medium')

        with patch('lite3_dev_server._client.build_opener', return_value=endpoint):
            asyncio.run(exercise())
        self.assertEqual(endpoint.bodies('dog/set-speed'),
                         [{'lease': 'lease-1', 'seq': 1, 'level': 'medium'}])
        self.assertFalse(hasattr(sdk, 'asyncManagedClient'))
