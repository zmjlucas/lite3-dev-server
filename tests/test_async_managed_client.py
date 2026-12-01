"""Async lifecycle at the real SDK's HTTP boundary; no robot I/O."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from tests.test_managed_client import ManagedEndpoint
import lite3_dev_server as sdk


class ObservedExecutor(ThreadPoolExecutor):
    def __init__(self):
        super().__init__(max_workers=1)
        self.jobs = []

    def submit(self, *args, **kwargs):
        job = super().submit(*args, **kwargs)
        self.jobs.append(job)
        return job


async def executor_cancel_probe(mode):
    """Run in a subprocess so a blocked event loop produces a bounded failure."""
    gate = threading.Event()
    loop = asyncio.get_running_loop()
    with ObservedExecutor() as executor:
        loop.set_default_executor(executor)
        blocker = loop.run_in_executor(None, gate.wait)
        with patch('lite3_dev_server.client.build_opener', return_value=ManagedEndpoint()):
            client = sdk.AsyncManagedClient('http://127.0.0.1:8080')
        running = asyncio.create_task(client.run(sdk.DogAction('forward')))
        try:
            await asyncio.sleep(0)
            if mode == 'waiting':
                closing = asyncio.create_task(client.aclose())
                await asyncio.sleep(0)
            # Cancels the actual executor job while it is queued (also works on 3.8).
            assert executor.jobs[-1].cancel()
            if mode == 'before':
                await asyncio.sleep(0)
                await client.aclose()
            else:
                await closing
            try:
                await running
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError('executor cancellation should cancel the run')
        finally:
            gate.set()
        await blocker


class ExecutorCancellationTests(unittest.TestCase):
    def probe(self, mode):
        code = ('import asyncio; from tests.test_async_managed_client import executor_cancel_probe; '
                'asyncio.run(executor_cancel_probe({!r}))').format(mode)
        try:
            result = subprocess.run([sys.executable, '-B', '-c', code],
                                    cwd=str(Path(__file__).resolve().parents[1]),
                                    capture_output=True, text=True, timeout=3)
        except subprocess.TimeoutExpired:
            self.fail('aclose blocked the event loop after executor cancellation')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_close_after_executor_cancels_queued_job(self):
        self.probe('before')

    def test_executor_cancellation_does_not_cancel_close_waiter(self):
        self.probe('waiting')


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

    async def test_repeated_task_cancel_still_waits_for_release(self):
        self.endpoint.complete = False
        releasing, release_allowed = threading.Event(), threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                releasing.set()
                if not release_allowed.wait(1):
                    raise AssertionError('test failed to unblock release')
            return original(request, timeout)

        self.endpoint.open = open
        pending = self.start()
        try:
            await self.wait_event(self.endpoint.submitted)
            pending.cancel()
            await self.wait_event(releasing)
            pending.cancel()
            await asyncio.sleep(.01)
            self.assertFalse(pending.done(), 'repeated cancellation abandoned cleanup')
            with self.assertRaises(RuntimeError):
                await self.client.run(sdk.DogAction('backward'))
        finally:
            release_allowed.set()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertIsNone(self.endpoint.lease)

    async def test_cancel_before_executor_starts_prevents_network_requests(self):
        gate = threading.Event()
        with ObservedExecutor() as executor:
            loop = asyncio.get_running_loop()
            loop.set_default_executor(executor)
            blocker = loop.run_in_executor(None, gate.wait)
            pending = self.start()
            try:
                await asyncio.sleep(0)
                pending.cancel()
                gate.set()
                # Let the worker finish before the loop can deliver CancelledError.
                executor.jobs[-1].result(timeout=1)
                self.assertEqual(self.endpoint.calls, [])
            finally:
                gate.set()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            await blocker
        self.assertEqual(self.endpoint.calls, [])

    async def test_deadline_includes_time_queued_in_executor(self):
        gate = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as executor:
            loop = asyncio.get_running_loop()
            loop.set_default_executor(executor)
            blocker = loop.run_in_executor(None, gate.wait)
            pending = self.start(timeout=.01)
            try:
                await asyncio.sleep(.03)
            finally:
                gate.set()
            result = await pending
            await blocker
        self.assertEqual(result.phase, 'timed_out')
        self.assertEqual(self.endpoint.calls, [])

    async def test_aclose_cancels_active_execution_and_rejects_new_work(self):
        self.endpoint.complete = False
        pending = self.start()
        await self.wait_event(self.endpoint.submitted)
        await self.client.aclose()
        self.assertEqual((await pending).phase, 'cancelled')
        self.assertIsNone(self.endpoint.lease)
        with self.assertRaises(RuntimeError):
            await self.client.run(sdk.DogAction('forward'))

    async def test_cancelled_aclose_waits_for_release_without_blocking_loop(self):
        self.endpoint.complete = False
        releasing, release_allowed = threading.Event(), threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                releasing.set()
                if not release_allowed.wait(1):
                    raise AssertionError('test failed to unblock release')
            return original(request, timeout)

        self.endpoint.open = open
        pending = self.start()
        await self.wait_event(self.endpoint.submitted)
        closing = asyncio.create_task(self.client.aclose())
        try:
            await self.wait_event(releasing)
            closing.cancel()
            await asyncio.sleep(.01)
            self.assertFalse(closing.done())
            with self.assertRaises(RuntimeError):
                await self.client.run(sdk.DogAction('backward'))
        finally:
            release_allowed.set()
        with self.assertRaises(asyncio.CancelledError):
            await closing
        self.assertEqual((await pending).phase, 'cancelled')
        self.assertIsNone(self.endpoint.lease)

    async def test_context_exit_and_explicit_cancel(self):
        self.endpoint.complete = False
        async with self.client:
            pending = self.start()
            await self.wait_event(self.endpoint.submitted)
            self.client.cancel()
            self.assertEqual((await pending).phase, 'cancelled')
        with self.assertRaises(RuntimeError):
            async with self.client:
                pass

    async def test_overlapping_call_cannot_cancel_the_active_run(self):
        self.endpoint.complete = False
        pending = self.start()
        await self.wait_event(self.endpoint.submitted)
        with self.assertRaises(RuntimeError):
            await self.client.run(sdk.DogAction('backward'))
        self.assertIsNotNone(self.endpoint.lease)
        self.assertEqual(self.endpoint.submissions, 1)
        self.endpoint.complete = True
        self.assertEqual((await pending).phase, 'completed')

    async def test_set_speed_run_and_sequence_share_confirmed_gear(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        result = await self.client.setSpeed()
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(self.endpoint.count('dog/stand-up-if-not'), 0)
        result = await self.client.run_sequence(
            [sdk.SetSpeed('high'), sdk.DogAction('forward'), sdk.SetSpeed('low')],
            policy='completed_only')
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(result.results[1].status['dog']['action']['speed_level'], 'high')
        self.assertEqual(result.results[1].status['dog']['action']['speed'], 2.5)

    async def test_sequence_halts_on_fault(self):
        self.endpoint.terminal_phase = 'fault'
        result = await self.client.run_sequence(
            [sdk.DogAction('forward'), sdk.DogAction('backward')], policy='completed_only')
        self.assertEqual(result.phase, 'fault')
        self.assertEqual(len(result.results), 1)
        self.assertEqual(self.endpoint.submissions, 1)

    async def test_invalid_arguments_fail_before_network(self):
        with self.assertRaises(ValueError):
            await self.client.run(sdk.DogAction('forward'), timeout=0)
        with self.assertRaises(ValueError):
            await self.client.run_sequence([], policy='completed_only')
        with self.assertRaises(ValueError):
            await self.client.run_sequence([sdk.DogAction('forward')], policy='continue')
        self.assertEqual(self.endpoint.calls, [])

    async def test_executor_submission_failure_releases_reservation(self):
        loop = asyncio.get_running_loop()
        with patch.object(loop, 'run_in_executor', side_effect=RuntimeError('executor unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'executor unavailable'):
                await self.client.run(sdk.DogAction('forward'))
        self.assertEqual(self.endpoint.calls, [])
        self.assertEqual((await self.client.run(sdk.DogAction('forward'))).phase, 'completed')

    async def test_client_rejects_a_different_event_loop(self):
        async with self.client:
            def other_loop():
                return asyncio.run(self.client.run(sdk.DogAction('forward')))
            with self.assertRaisesRegex(RuntimeError, 'event loop'):
                await asyncio.get_running_loop().run_in_executor(None, other_loop)
        self.assertEqual(self.endpoint.calls, [])


if __name__ == '__main__':
    unittest.main()
