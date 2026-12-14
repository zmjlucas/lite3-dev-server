"""Canonical SDK names keep the existing request and result contracts."""
import asyncio
import inspect
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from tests.test_managed_client import ManagedEndpoint


class NamingApiTests(unittest.TestCase):
    def test_direct_client_forward_sends_numeric_speed(self):
        self.assertTrue(hasattr(sdk, 'DevClient'))
        endpoint = ManagedEndpoint()
        endpoint.state['dog'].update(phase='ready', actions_enabled=True)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.DevClient('http://127.0.0.1:8080') as robot:
                robot.acquire()
                self.assertEqual(robot.forward(duration=.5, speed=.8).dog.action.speed, .8)
        self.assertEqual(endpoint.bodies('dog/action'), [
            {'lease': 'lease-1', 'seq': 1, 'name': 'forward', 'speed': .8, 'duration': .5}])
        self.assertFalse(hasattr(sdk, 'devClient'))

    def test_async_client_sequence_sends_and_acknowledges_numeric_speeds(self):
        self.assertTrue(hasattr(sdk, 'AsyncManagedClient'))
        for name in sdk.__all__:
            if inspect.isclass(getattr(sdk, name)):
                self.assertTrue(name[0].isupper(), name)
        for client_type in (sdk.DevClient, sdk.ManagedClient, sdk.AsyncManagedClient):
            for old_name in ('setAutonomous', 'standUp', 'standUpIfNot', 'lieDown', 'lieDownIfNot'):
                self.assertFalse(hasattr(client_type, old_name), (client_type, old_name))
        endpoint = ManagedEndpoint()

        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as robot:
                result = await robot.run_sequence(
                    [sdk.DogAction('forward', speed=.65), sdk.DogAction('backward', speed=.25),
                     sdk.DogAction('turn_right')])
                self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
                self.assertEqual([step.phase for step in result.results], ['completed'] * 3)
                self.assertEqual([step.action_id for step in result.results],
                                 ['action-1', 'action-2', 'action-3'])
                self.assertEqual([action.speed for action in result.results[-1].status.dog.sequence.actions],
                                 [.65, .25, .2])

        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            asyncio.run(exercise())
        actions = endpoint.bodies('dog/action/sequence')[0]['actions']
        self.assertEqual([{k: action[k] for k in ('name', 'speed', 'duration')} for action in actions], [
            {'name': 'forward', 'speed': .65, 'duration': 1.},
            {'name': 'backward', 'speed': .25, 'duration': 1.},
            {'name': 'turn_right', 'speed': .2, 'duration': 1.},
        ])
        self.assertFalse(hasattr(sdk, 'asyncManagedClient'))
