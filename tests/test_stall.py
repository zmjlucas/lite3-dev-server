"""Managed wait actions and their interaction with robot control."""
import asyncio
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import lite3.sdk as sdk
from tests.test_managed_client import ManagedEndpoint


class StallTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = ManagedEndpoint()
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self):
        client = sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.002,
                                   heartbeat_interval=.01, startup_hook=None)
        self.addCleanup(client.close)
        return client

    def test_run_waits_without_contacting_the_server(self):
        self.assertTrue(hasattr(sdk, 'Stall'), 'SDK must export Stall')
        client = self.client()
        started = time.monotonic()
        result = client.run(sdk.Stall(.025))
        self.assertGreaterEqual(time.monotonic() - started, .025)
        self.assertEqual(result.phase, 'completed')
        self.assertIsNone(result.action_id)
        self.assertEqual(self.endpoint.calls, [])

    def test_wait_only_sequence_completes_both_waits_locally(self):
        started = time.monotonic()
        result = self.client().run_sequence([sdk.Stall(.01), sdk.Stall(.01)])
        self.assertGreaterEqual(time.monotonic() - started, .02)
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
        self.assertEqual([step.phase for step in result.trace], ['completed', 'completed'])
        self.assertEqual(self.endpoint.calls, [])

    def test_wait_rejects_invalid_durations(self):
        for duration in (0, -1, float('inf'), float('nan'), True, '1'):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                sdk.Stall(duration)

    def test_sequence_waits_between_dog_actions_with_one_lease(self):
        original_open = self.endpoint.open
        submitted = []

        def record_submissions(request, timeout):
            response = original_open(request, timeout)
            if request.full_url.endswith('/api/dog/action/sequence'):
                submitted.append(time.monotonic())
            return response

        self.endpoint.open = record_submissions
        result = self.client().run_sequence([
            sdk.DogAction('forward', timeout=1), sdk.Stall(.04, timeout=1), sdk.DogAction('backward', timeout=1)
        ])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results], ['completed'] * 3)
        self.assertEqual(len(submitted), 2)
        self.assertGreaterEqual(submitted[1] - submitted[0], .04)
        self.assertEqual(self.endpoint.count('control/acquire'), 1)
        self.assertEqual(self.endpoint.count('control/release'), 1)
        self.assertGreater(self.endpoint.count('control/heartbeat'), 0)

    def test_timeout_records_the_active_wait(self):
        with self.assertRaises(sdk.ExecutionError) as caught:
            self.client().run_sequence([sdk.Stall(.2, timeout=.02), sdk.Stall(.01)])
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
        self.assertEqual(result.trace[0].phase, 'timed_out')
        self.assertIsNone(result.trace[1])
        self.assertEqual(self.endpoint.calls, [])

    def test_stall_preserves_a_hold_without_restoring_stale_posture(self):
        client = self.client()
        self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
        self.endpoint.state['dog']['feedback']['fresh'] = False
        self.assertEqual(client.run(sdk.Stall(.02, timeout=.08)).phase, 'completed')
        self.assertIsNotNone(self.endpoint.lease)
        self.assertEqual(self.endpoint.count('dog/stand-up-if-not'), 1)
        self.assertEqual(self.endpoint.count('control/release'), 0)

    def test_stall_reports_a_held_lease_renewal_failure(self):
        client = self.client()
        self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
        original_open = self.endpoint.open

        def fail_heartbeat(request, timeout):
            if request.full_url.endswith('/api/control/heartbeat'):
                raise URLError('heartbeat unavailable')
            return original_open(request, timeout)

        self.endpoint.open = fail_heartbeat
        with self.assertRaises(sdk.ExecutionError) as caught:
            client.run(sdk.Stall(.2, timeout=.5))
        result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertIn('Lease renewal failed', result.reason)
        self.assertIsNone(self.endpoint.lease)

    def test_stall_reports_cleanup_failure_after_held_wait_times_out(self):
        client = self.client()
        self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
        original_open = self.endpoint.open

        def lose_release_reply(request, timeout):
            response = original_open(request, timeout)
            if request.full_url.endswith('/api/control/release'):
                raise URLError('release reply was lost')
            return response

        self.endpoint.open = lose_release_reply
        with self.assertRaisesRegex(sdk.CleanupError, 'release reply was lost') as caught:
            client.run(sdk.Stall(.2, timeout=.02))
        self.assertEqual(caught.exception.result.phase, 'timed_out')


class AsyncStallTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.endpoint = ManagedEndpoint()
        self.patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        self.patcher.start()
        self.client = sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002,
                                             heartbeat_interval=.01, startup_hook=None)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.patcher.stop()

    async def test_wait_yields_to_the_event_loop_and_client_cancel(self):
        pending = asyncio.create_task(self.client.run(sdk.Stall(.5)))
        await asyncio.sleep(.02)
        self.assertFalse(pending.done())
        self.client.cancel()
        result = await asyncio.wait_for(pending, .25)
        self.assertEqual(result.phase, 'cancelled')
        self.assertEqual(self.endpoint.calls, [])

    async def test_task_cancellation_interrupts_wait_and_client_remains_usable(self):
        pending = asyncio.create_task(self.client.run(sdk.Stall(.5)))
        await asyncio.sleep(.02)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(pending, .25)
        result = await self.client.run(sdk.Stall(.01))
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(self.endpoint.calls, [])

    async def test_cancelling_a_mixed_sequence_releases_its_lease(self):
        pending = asyncio.create_task(self.client.run_sequence([
            sdk.Stall(.5), sdk.DogAction('forward')
        ]))
        deadline = asyncio.get_running_loop().time() + 1
        while not self.endpoint.heartbeat_seen.is_set():
            self.assertLess(asyncio.get_running_loop().time(), deadline)
            await asyncio.sleep(.002)
        self.client.cancel()
        result = await asyncio.wait_for(pending, .25)
        self.assertEqual(result.status, sdk.SequenceStatus.INTERRUPTED)
        self.assertEqual(result.trace[0].phase, 'cancelled')
        self.assertIsNone(result.trace[1])
        self.assertIsNone(self.endpoint.lease)
        self.assertEqual(self.endpoint.count('dog/action/sequence'), 0)
