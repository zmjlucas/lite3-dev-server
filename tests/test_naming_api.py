"""Canonical SDK names keep the existing request and result contracts."""
import asyncio
import unittest
from unittest.mock import patch

import lite3_dev_server as sdk
from tests.test_managed_client import managedEndpoint


class namingApiTests(unittest.TestCase):
    def test_direct_client_set_speed_uses_the_existing_protocol(self):
        self.assertTrue(hasattr(sdk, 'devClient'))
        endpoint = managedEndpoint()
        with patch('lite3_dev_server._client.build_opener', return_value=endpoint):
            with sdk.devClient('http://127.0.0.1:8080') as robot:
                robot.acquire()
                self.assertEqual(robot.set_speed('high').dog.speed_level, 'high')
                self.assertFalse(hasattr(robot, 'setSpeed'))
        self.assertEqual(endpoint.bodies('dog/set-speed'),
                         [{'lease': 'lease-1', 'seq': 1, 'level': 'high'}])
        self.assertFalse(hasattr(sdk, 'DevClient'))

    def test_async_client_set_speed_uses_the_existing_protocol(self):
        self.assertTrue(hasattr(sdk, 'asyncManagedClient'))
        for name in sdk.__all__:
            self.assertTrue(name.isupper() or not name[0].isupper(), name)
        for client_type in (sdk.devClient, sdk.managedClient, sdk.asyncManagedClient):
            for old_name in ('setSpeed', 'setAutonomous', 'standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot'):
                self.assertFalse(hasattr(client_type, old_name), (client_type, old_name))
        endpoint = managedEndpoint()

        async def exercise():
            async with sdk.asyncManagedClient('http://127.0.0.1:8080', poll_interval=.002) as robot:
                result = await robot.set_speed('medium')
                self.assertEqual(result.phase, 'completed')
                self.assertEqual(result.status.dog.speed_level, 'medium')

        with patch('lite3_dev_server._client.build_opener', return_value=endpoint):
            asyncio.run(exercise())
        self.assertEqual(endpoint.bodies('dog/set-speed'),
                         [{'lease': 'lease-1', 'seq': 1, 'level': 'medium'}])
        self.assertFalse(hasattr(sdk, 'AsyncManagedClient'))
