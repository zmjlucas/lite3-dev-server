"""Cleanup failures through the public managed clients."""
import asyncio
import json
import threading
import unittest
from unittest.mock import patch
from urllib.error import URLError

import lite3.sdk as sdk
from tests.test_dev_client import HttpResponse
from tests.test_managed_client import ManagedEndpoint


URL = 'http://127.0.0.1:8080'


class CleanupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.endpoint = ManagedEndpoint()
        self.failed_release = threading.Event()
        self.allow_release = threading.Event()
        self.allow_release.set()
        original = self.endpoint.open

        def lose_release(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/control/release'):
                self.failed_release.set()
                if not self.allow_release.wait(1):
                    raise AssertionError('Release gate timed out')
                raise URLError('release reply lost')
            return response

        self.endpoint.open = lose_release
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_context_exit_reports_held_release_once_and_preserves_body_error(self):
        for asynchronous in (False, True):
            for fail_body in (False, True):
                with self.subTest(asynchronous=asynchronous, fail_body=fail_body):
                    before = self.endpoint.count('control/release')
                    primary = ValueError('body failed')
                    with self.assertRaises(ValueError if fail_body else sdk.CleanupError) as caught:
                        if asynchronous:
                            async with sdk.AsyncManagedClient(URL, startup_hook=None) as client:
                                await client.run(sdk.SetHolding(True))
                                if fail_body:
                                    raise primary
                        else:
                            with sdk.ManagedClient(URL, startup_hook=None) as client:
                                client.run(sdk.SetHolding(True))
                                if fail_body:
                                    raise primary
                    if fail_body:
                        self.assertIs(caught.exception, primary)
                    cleanup = caught.exception.__cause__ if fail_body else caught.exception
                    self.assertIsInstance(cleanup, sdk.CleanupError)
                    self.assertIn('release reply lost', str(cleanup))
                    self.assertIsInstance(cleanup.result, sdk.ActionResult)
                    if asynchronous:
                        await client.aclose()
                    else:
                        client.close()
                    self.assertEqual(self.endpoint.count('control/release'), before + 1)

    async def test_stop_recovery_timeout_on_context_exit_retains_status(self):
        for asynchronous in (False, True):
            with self.subTest(asynchronous=asynchronous):
                endpoint = ManagedEndpoint()
                original = endpoint.open

                def stopping(request, timeout):
                    response = original(request, timeout)
                    if endpoint.acquisitions and endpoint.lease is None:
                        state = json.loads(response.read())
                        state['dog']['phase'] = 'stopping'
                        return HttpResponse(state)
                    return response

                endpoint.open = stopping
                options = dict(startup_hook=None, poll_interval=.001, cleanup_timeout=.015)
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                        self.assertRaisesRegex(sdk.CleanupError, 'cleanup timeout') as caught:
                    if asynchronous:
                        async with sdk.AsyncManagedClient(URL, **options) as client:
                            await client.run(sdk.SetHolding(True))
                    else:
                        with sdk.ManagedClient(URL, **options) as client:
                            client.run(sdk.SetHolding(True))
                self.assertEqual(caught.exception.result.status.dog.phase, 'stopping')

    async def test_cancel_waits_for_stop_after_the_server_accepts_release(self):
        endpoint = ManagedEndpoint()
        endpoint.complete = False
        original = endpoint.open
        stop_reads = []

        def stopping(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/control/release'):
                state = json.loads(response.read())
                state['dog']['phase'] = 'stopping'
                return HttpResponse(state)
            if request.full_url.endswith('/status') and endpoint.acquisitions and endpoint.lease is None:
                stop_reads.append(timeout)
                raise URLError('stop status unavailable')
            return response

        endpoint.open = stopping
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient(URL, poll_interval=.001, startup_hook=None) as client:
                task = asyncio.create_task(client.run(sdk.DogAction('forward')))
                await asyncio.wait_for(self.wait_event(endpoint.submitted), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError) as caught:
                    await task
        self.assertTrue(stop_reads)
        cleanup = caught.exception.__cause__
        self.assertIsInstance(cleanup, sdk.CleanupError)
        self.assertIn('stop status unavailable', str(cleanup))
        self.assertEqual(cleanup.result.status.dog.phase, 'stopping')

    async def test_task_cancel_waits_for_release_and_chains_the_typed_cleanup_failure(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence):
                self.endpoint.complete = False
                self.endpoint.submitted.clear()
                self.failed_release.clear()
                self.allow_release.clear()
                async with sdk.AsyncManagedClient(URL, poll_interval=.001, startup_hook=None) as client:
                    action = sdk.DogAction('forward')
                    task = asyncio.create_task(client.run_sequence([action, sdk.Stall(.01)])
                                               if sequence else client.run(action))
                    try:
                        await asyncio.wait_for(self.wait_event(self.endpoint.submitted), 1)
                        task.cancel()
                        await asyncio.wait_for(self.wait_event(self.failed_release), 1)
                        self.assertFalse(task.done())
                    finally:
                        self.allow_release.set()
                    with self.assertRaises(asyncio.CancelledError) as caught:
                        await task
                    cleanup = caught.exception.__cause__
                    self.assertIsInstance(cleanup, sdk.CleanupError)
                    self.assertIn('release reply lost', str(cleanup))
                    if sequence:
                        self.assertIsInstance(cleanup.result, sdk.SequenceResult)
                        self.assertIsNone(cleanup.result.trace[1])
                        result = cleanup.result.trace[0]
                    else:
                        result = cleanup.result
                    self.assertIsInstance(result, sdk.ActionResult)
                    self.assertEqual(result.phase, 'cancelled')
                    self.assertIsNotNone(result.action_id)

    async def test_cancel_during_close_preserves_cancellation_and_cleanup_failure(self):
        client = sdk.AsyncManagedClient(URL, startup_hook=None)
        await client.run(sdk.SetHolding(True))
        self.allow_release.clear()
        task = asyncio.create_task(client.aclose())
        try:
            await asyncio.wait_for(self.wait_event(self.failed_release), 1)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
        finally:
            self.allow_release.set()
        with self.assertRaises(asyncio.CancelledError) as caught:
            await task
        self.assertIsInstance(caught.exception.__cause__, sdk.CleanupError)
        self.assertEqual(self.endpoint.count('control/release'), 1)

    async def wait_event(self, event):
        while not event.is_set():
            await asyncio.sleep(.001)

    def test_execution_error_remains_primary_if_release_fails(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence):
                original = self.endpoint.open
                primary = RuntimeError('poll failed')

                def fail_poll(request, timeout):
                    if request.full_url.endswith('/status') and self.endpoint.submitted.is_set():
                        raise primary
                    return original(request, timeout)

                self.endpoint.submitted.clear()
                with patch.object(self.endpoint, 'open', side_effect=fail_poll), \
                        sdk.ManagedClient(URL, startup_hook=None) as client, self.assertRaises(RuntimeError) as caught:
                    if sequence:
                        client.run_sequence([sdk.DogAction('forward'), sdk.Stall(.01)])
                    else:
                        client.run(sdk.DogAction('forward'))
                self.assertIs(caught.exception, primary)
                cleanup = primary.__cause__
                self.assertIsInstance(cleanup, sdk.CleanupError)
                self.assertIsInstance(cleanup.result, sdk.SequenceResult if sequence else sdk.ActionResult)
                result = cleanup.result.trace[0] if sequence else cleanup.result
                self.assertIsNotNone(result.action_id)
