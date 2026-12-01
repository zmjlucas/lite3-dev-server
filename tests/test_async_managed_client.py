"""Async lifecycle at the real SDK's HTTP boundary; no robot I/O."""
import asyncio
import threading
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

    async def test_observations_are_awaitable_and_preserve_feedback_and_lookup_errors(self):
        self.endpoint.state['dog']['speed_level'] = 'medium'
        status, dog, gear, arm, sample, action, operation = await asyncio.gather(
            self.client.get_status(), self.client.get_dog_status(), self.client.get_speed(),
            self.client.get_arm_status(), self.client.get_arm_state(),
            self.client.get_dog_action_status('action-1'), self.client.get_arm_operation('operation-1'))
        self.assertEqual((status['dog']['speed_level'], dog['speed_level'], gear),
                         ('medium', 'medium', 'medium'))
        self.assertEqual(arm['position_deg']['e'], 0)
        self.assertEqual(sample['position_deg']['e'], 3)
        self.assertEqual(sample['position_deg']['h'], -44.3)
        self.assertTrue(sample['observed'])
        self.assertEqual(action['id'], 'action-1')
        self.assertEqual(operation['operation_id'], 'operation-1')
        with self.assertRaises(sdk.DevClientError) as error:
            await self.client.get_dog_action_status('missing')
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(self.endpoint.acquisitions, 0)

    async def test_live_arm_read_does_not_block_loop_or_active_run(self):
        reading = threading.Event()
        release = threading.Event()
        original = self.endpoint.open

        def delayed(request, timeout):
            if request.full_url.endswith('/api/arm/state'):
                reading.set()
                if not release.wait(2):
                    raise AssertionError('test did not release the arm read')
            return original(request, timeout)

        self.endpoint.open = delayed
        self.addCleanup(release.set)
        read = asyncio.create_task(self.client.get_arm_state())
        await self.wait_event(reading)
        self.endpoint.complete = False
        run = self.start()
        await self.wait_event(self.endpoint.heartbeat_seen)
        self.assertEqual(await self.client.get_speed(), 'low')
        self.assertFalse(read.done())
        self.endpoint.complete = True
        self.assertEqual((await run).phase, 'completed')
        release.set()
        self.assertEqual((await read)['position_deg']['w'], 4)

    async def test_failed_arm_observation_leaves_an_active_action_running(self):
        self.endpoint.complete = False
        run = self.start()
        await self.wait_event(self.endpoint.heartbeat_seen)
        original = self.endpoint.open

        def unavailable(request, timeout):
            if request.full_url.endswith('/api/arm/state'):
                raise self.endpoint.error('arm/state', 503, 'Arm feedback unavailable')
            return original(request, timeout)

        self.endpoint.open = unavailable
        with self.assertRaises(sdk.DevClientError) as error:
            await self.client.get_arm_state()
        self.assertEqual(error.exception.status, 503)
        self.assertFalse(run.done())
        self.assertIsNotNone(self.endpoint.lease)
        self.endpoint.complete = True
        self.assertEqual((await run).phase, 'completed')

    async def test_cancellation_and_close_wait_for_inflight_queries(self):
        reading = threading.Event()
        release = threading.Event()
        original = self.endpoint.open

        def delayed(request, timeout):
            if request.full_url.endswith('/api/arm/state'):
                reading.set()
                if not release.wait(2):
                    raise AssertionError('test did not release the arm read')
            return original(request, timeout)

        self.endpoint.open = delayed
        self.addCleanup(release.set)
        read = asyncio.create_task(self.client.get_arm_state())
        await self.wait_event(reading)
        read.cancel()
        close = asyncio.create_task(self.client.aclose())
        await asyncio.sleep(.01)
        self.assertFalse(read.done())
        self.assertFalse(close.done())
        with self.assertRaises(RuntimeError):
            await self.client.get_speed()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await read
        await close


if __name__ == '__main__':
    unittest.main()
