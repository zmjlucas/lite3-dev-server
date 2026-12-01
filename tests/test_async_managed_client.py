"""Async lifecycle at the real SDK's HTTP boundary; no robot I/O."""
import asyncio
import unittest
from unittest.mock import patch

from tests.test_managed_client import ManagedEndpoint
import lite3_dev_server as sdk


class AsyncManagedClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertTrue(hasattr(sdk, 'AsyncManagedClient'), 'SDK must export AsyncManagedClient')
        self.endpoint = ManagedEndpoint()
        self.patcher = patch('lite3_dev_server.client.build_opener', return_value=self.endpoint)
        self.patcher.start()
        self.client = sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                                             poll_interval=.002, heartbeat_interval=.01)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.patcher.stop()

    async def wait_event(self, event):
        deadline = asyncio.get_running_loop().time() + 1
        while not event.is_set():
            self.assertLess(asyncio.get_running_loop().time(), deadline, 'worker event did not arrive')
            await asyncio.sleep(.001)

    def start(self, timeout=1):
        return asyncio.create_task(self.client.run(sdk.DogAction('forward'), timeout=timeout))

    async def test_await_keeps_event_loop_responsive_until_completion(self):
        self.endpoint.complete = False
        pending = self.start()
        await self.wait_event(self.endpoint.submitted)
        await self.wait_event(self.endpoint.heartbeat_seen)
        self.assertFalse(pending.done())
        self.endpoint.complete = True
        result = await pending
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(result.action_id, 'action-1')
        self.assertEqual(result.status['dog']['phase'], 'disarmed')

    async def test_task_cancel_waits_for_cleanup_and_client_can_be_reused(self):
        self.endpoint.complete = False
        pending = self.start()
        await self.wait_event(self.endpoint.heartbeat_seen)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertIsNone(self.endpoint.lease)
        self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        workers = [thread for path, _, thread in self.endpoint.calls if path == 'control/heartbeat']
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.endpoint.complete = True
        self.assertEqual((await self.client.run(sdk.DogAction('forward'))).phase, 'completed')


if __name__ == '__main__':
    unittest.main()
