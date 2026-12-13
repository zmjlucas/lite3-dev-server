"""Async lifecycle at the real SDK's HTTP boundary; no robot I/O."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

from tests.test_managed_client import ManagedEndpoint
from tests.test_continuous_managed import ControlEndpoint
from tests.test_control import DatagramSink
from tests.test_dev_client import HttpResponse
from tests.test_dog_state import state_packet
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
import lite3.sdk as sdk


class OffsetClock:
    def __init__(self):
        self.offset = 0.0

    def monotonic(self):
        return time.monotonic() + self.offset

    def advance(self, seconds):
        self.offset += seconds


class AsyncManagedClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertTrue(hasattr(sdk, 'AsyncManagedClient'), 'SDK must export AsyncManagedClient')
        self.endpoint = ManagedEndpoint()
        self.patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        self.patcher.start()
        self.client = sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                                             poll_interval=.002, heartbeat_interval=.01, startup_hook=None)

    async def asyncTearDown(self):
        await self.client.aclose()
        self.patcher.stop()

    async def wait_event(self, event):
        deadline = asyncio.get_running_loop().time() + 1
        while not event.is_set():
            self.assertLess(asyncio.get_running_loop().time(), deadline, 'worker event did not arrive')
            await asyncio.sleep(.001)

    def start(self, timeout=1):
        return asyncio.create_task(self.client.run(sdk.DogAction('forward', timeout=timeout)))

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
        self.assertEqual(result.status.dog.phase, 'disarmed')

    async def test_cancelled_queued_action_releases_existing_holding(self):
        self.assertEqual((await self.client.run(sdk.SetHolding(True))).phase, 'completed')
        loop = asyncio.get_running_loop()
        occupied = threading.Event()
        allow_executor = threading.Event()
        executor = ThreadPoolExecutor(max_workers=1)

        def occupy_executor():
            occupied.set()
            allow_executor.wait(2)

        loop.set_default_executor(executor)
        occupied_future = loop.run_in_executor(None, occupy_executor)
        try:
            await self.wait_event(occupied)
            pending = asyncio.create_task(self.client.run(sdk.StandStill(.1)))
            await asyncio.sleep(0)
            pending.cancel()
            allow_executor.set()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertIsNone(self.endpoint.lease)
            self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        finally:
            allow_executor.set()
            await occupied_future
            await self.client.aclose()
            executor.shutdown(wait=True)

    async def test_closing_during_holding_disable_does_not_block_the_event_loop(self):
        self.assertEqual((await self.client.run(sdk.SetHolding(True))).phase, 'completed')
        original = self.endpoint.open
        release_started = threading.Event()
        allow_release = threading.Event()

        def delayed_release(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                release_started.set()
                allow_release.wait(1)
            return original(request, timeout)

        self.endpoint.open = delayed_release
        disabling = asyncio.create_task(self.client.run(sdk.SetHolding(False)))
        timer = threading.Timer(.15, allow_release.set)
        try:
            await self.wait_event(release_started)
            timer.start()
            with self.assertRaises(RuntimeError):
                await self.client.run(sdk.StandStill(.01))
            closing = asyncio.create_task(self.client.aclose())
            started = asyncio.get_running_loop().time()
            await asyncio.sleep(.005)
            self.assertLess(asyncio.get_running_loop().time() - started, .1)
            self.assertFalse(closing.done())
        finally:
            allow_release.set()
            await disabling
            await self.client.aclose()
            if timer.ident is not None:
                timer.cancel()
                timer.join()

    async def test_holding_release_action_timeout_starts_after_executor_wait(self):
        self.assertEqual((await self.client.run(sdk.SetHolding(True))).phase, 'completed')
        loop = asyncio.get_running_loop()
        occupied, allow_executor = threading.Event(), threading.Event()
        executor = ThreadPoolExecutor(max_workers=1)

        def occupy_executor():
            occupied.set()
            allow_executor.wait(2)

        loop.set_default_executor(executor)
        occupied_future = loop.run_in_executor(None, occupy_executor)
        try:
            await self.wait_event(occupied)
            pending = asyncio.create_task(self.client.run(sdk.SetHolding(False, timeout=.01)))
            await asyncio.sleep(.03)
            allow_executor.set()
            result = await pending
            self.assertEqual(result.phase, 'completed', result)
            self.assertIsNone(self.endpoint.lease)
            self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        finally:
            allow_executor.set()
            await occupied_future
            await self.client.aclose()
            executor.shutdown(wait=True)

    async def test_cancelled_queued_holding_release_keeps_the_lease(self):
        self.assertEqual((await self.client.run(sdk.SetHolding(True))).phase, 'completed')
        loop = asyncio.get_running_loop()
        occupied, allow_executor = threading.Event(), threading.Event()
        executor = ThreadPoolExecutor(max_workers=1)

        def occupy_executor():
            occupied.set()
            allow_executor.wait(2)

        loop.set_default_executor(executor)
        occupied_future = loop.run_in_executor(None, occupy_executor)
        try:
            await self.wait_event(occupied)
            pending = asyncio.create_task(self.client.run(sdk.SetHolding(False)))
            await asyncio.sleep(0)
            self.client.cancel()
            allow_executor.set()
            result = await pending
            self.assertEqual(result.phase, 'cancelled', result)

            allow_executor.clear()
            occupied.clear()
            occupied_future = loop.run_in_executor(None, occupy_executor)
            await self.wait_event(occupied)
            pending = asyncio.create_task(self.client.run(sdk.SetHolding(False)))
            await asyncio.sleep(0)
            worker_finished = executor.submit(lambda: None)
            pending.cancel()
            allow_executor.set()
            # Run the queued holding worker before the event loop handles CancelledError.
            worker_finished.result(timeout=1)
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertIsNotNone(self.endpoint.lease)
            self.assertEqual(self.endpoint.bodies('control/release'), [])
            self.assertEqual((await self.client.run(sdk.SetHolding(False))).phase, 'completed')
        finally:
            allow_executor.set()
            await occupied_future
            await self.client.aclose()
            executor.shutdown(wait=True)

    async def test_holding_release_timeout_reports_cleanup_error(self):
        self.assertEqual((await self.client.run(sdk.SetHolding(True))).phase, 'completed')
        original = self.endpoint.open

        def timeout_release(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                time.sleep(.03)
                raise URLError('release timed out')
            return original(request, timeout)

        self.endpoint.open = timeout_release
        with self.assertRaisesRegex(sdk.CleanupError, 'timed out') as caught:
            await self.client.run(sdk.SetHolding(False, timeout=.01))
        self.assertEqual(caught.exception.result.phase, 'timed_out')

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

        await self._check_inflight_heartbeats()
        await self._check_inflight_submissions()
        await self._check_lost_interrupt_release()
        await self._check_stale_submissions()
        await self._check_release_coordination()
        await self._check_preflight_cancellation()
        await self._check_acquisition_cancellation()
        await self._check_queued_cancellation()

    async def _check_inflight_heartbeats(self):
        for sequence in (False, True):
            for interruption in ('task', 'cancel', 'timeout'):
                with self.subTest(sequence=sequence, interruption=interruption):
                    endpoint = ManagedEndpoint()
                    endpoint.complete = False
                    original = endpoint.open
                    heartbeat_started = threading.Event()
                    allow_heartbeat = threading.Event()
                    release_started = threading.Event()
                    clock = OffsetClock()

                    def gated(request, timeout):
                        if request.full_url.endswith('/api/control/heartbeat'):
                            heartbeat_started.set()
                            if not allow_heartbeat.wait(2):
                                raise AssertionError('heartbeat was not released')
                        elif request.full_url.endswith('/api/control/release'):
                            release_started.set()
                        return original(request, timeout)

                    endpoint.open = gated
                    with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                            patch('lite3.sdk.managed._managed.time', clock):
                        async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                                          poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as robot:
                            deadline = 1
                            operation = (robot.run_sequence([sdk.DogAction('forward', timeout=deadline),
                                                             sdk.DogAction('backward', timeout=deadline)])
                                         if sequence else robot.run(sdk.DogAction('forward', timeout=deadline)))
                            pending = asyncio.create_task(operation)
                            try:
                                await self.wait_event(endpoint.submitted)
                                await self.wait_event(heartbeat_started)
                                if interruption == 'task':
                                    pending.cancel()
                                elif interruption == 'cancel':
                                    robot.cancel()
                                else:
                                    endpoint.terminal_phase = 'timed_out'
                                    endpoint.complete = True
                                if interruption == 'timeout':
                                    async def revoked():
                                        while endpoint.lease is not None:
                                            await asyncio.sleep(.001)
                                    await asyncio.wait_for(revoked(), 1.)
                                else:
                                    await self.wait_event(release_started)
                                self.assertFalse(pending.done())
                            finally:
                                allow_heartbeat.set()
                            if interruption == 'task':
                                with self.assertRaises(asyncio.CancelledError):
                                    await pending
                            else:
                                if interruption == 'timeout':
                                    with self.assertRaises(sdk.ExecutionError) as caught:
                                        await pending
                                    outcome = caught.exception.result
                                else:
                                    outcome = await pending
                                if sequence:
                                    expected = (sdk.SequenceStatus.TIMED_OUT if interruption == 'timeout'
                                                else sdk.SequenceStatus.INTERRUPTED)
                                    self.assertEqual(outcome.status, expected)
                                    self.assertIsNone(outcome.trace[1])
                                else:
                                    self.assertEqual(outcome.phase, 'timed_out' if interruption == 'timeout' else 'cancelled')
                            self.assertIsNone(endpoint.lease)
                            self.assertTrue(all(body == {'lease': 'lease-1'}
                                                for body in endpoint.bodies('control/release')))

    async def _check_inflight_submissions(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence, blocked_submission=True):
                endpoint = ManagedEndpoint()
                endpoint.complete = False
                original = endpoint.open
                submission_started = threading.Event()
                allow_submission = threading.Event()
                release_started = threading.Event()
                path = '/api/dog/action/sequence' if sequence else '/api/dog/action'

                def gated_submission(request, timeout):
                    if request.full_url.endswith(path):
                        reply = original(request, timeout)
                        submission_started.set()
                        if not allow_submission.wait(2):
                            raise AssertionError('submission was not released')
                        return reply
                    if request.full_url.endswith('/api/control/release'):
                        release_started.set()
                    return original(request, timeout)

                endpoint.open = gated_submission
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                                      poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as robot:
                        operation = (robot.run_sequence([sdk.DogAction('forward', timeout=1),
                                                         sdk.DogAction('backward', timeout=1)])
                                     if sequence else robot.run(sdk.DogAction('forward', timeout=1)))
                        pending = asyncio.create_task(operation)
                        try:
                            await self.wait_event(submission_started)
                            pending.cancel()
                            await self.wait_event(release_started)
                            self.assertFalse(pending.done())
                        finally:
                            allow_submission.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await pending
                        self.assertIsNone(endpoint.lease)

    async def _check_lost_interrupt_release(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence, lost_interrupt_release_reply=True):
                endpoint = ManagedEndpoint()
                endpoint.complete = False
                original = endpoint.open
                submission_started = threading.Event()
                allow_submission = threading.Event()
                release_attempted = threading.Event()
                path = '/api/dog/action/sequence' if sequence else '/api/dog/action'

                def lose_release_reply(request, timeout):
                    if request.full_url.endswith(path):
                        reply = original(request, timeout)
                        submission_started.set()
                        if not allow_submission.wait(2):
                            raise AssertionError('submission was not released')
                        return reply
                    if request.full_url.endswith('/api/control/release') and not release_attempted.is_set():
                        original(request, timeout)
                        release_attempted.set()
                        raise URLError('interrupt release reply was lost')
                    return original(request, timeout)

                endpoint.open = lose_release_reply
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                                      poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as robot:
                        operation = (robot.run_sequence([sdk.DogAction('forward', timeout=1),
                                                         sdk.DogAction('backward', timeout=1)])
                                     if sequence else robot.run(sdk.DogAction('forward', timeout=1)))
                        pending = asyncio.create_task(operation)
                        try:
                            await self.wait_event(submission_started)
                            robot.cancel()
                            await self.wait_event(release_attempted)
                        finally:
                            allow_submission.set()
                        with self.assertRaisesRegex(sdk.CleanupError, 'interrupt release reply was lost') as caught:
                            await pending
                        outcome = caught.exception.result
                        if sequence:
                            self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                        else:
                            self.assertEqual(outcome.phase, 'cancelled')

    async def _check_stale_submissions(self):
        for sequence in (False, True):
            for interruption in ('cancel', 'timeout'):
                with self.subTest(sequence=sequence, interruption=interruption, stale_submission=True):
                    endpoint = ManagedEndpoint()
                    original = endpoint.open
                    submission_started = threading.Event()
                    allow_submission = threading.Event()
                    released = threading.Event()
                    clock = OffsetClock()
                    path = '/api/dog/action/sequence' if sequence else '/api/dog/action'

                    def reject_stale(request, timeout):
                        if request.full_url.endswith(path):
                            submission_started.set()
                            if not allow_submission.wait(2):
                                raise AssertionError('submission was not released')
                            if interruption == 'timeout':
                                raise URLError('acknowledgement timed out')
                            if endpoint.lease is None:
                                raise endpoint.error('dog/action', 409, 'A current control lease is required')
                        reply = original(request, timeout)
                        if request.full_url.endswith('/api/control/release'):
                            released.set()
                        return reply

                    endpoint.open = reject_stale
                    with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                            patch('lite3.sdk.managed._managed.time', clock):
                        async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                                          poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as robot:
                            timeout = 1
                            operation = (robot.run_sequence([sdk.DogAction('forward', timeout=timeout),
                                                             sdk.DogAction('backward', timeout=timeout)])
                                         if sequence else robot.run(sdk.DogAction('forward', timeout=timeout)))
                            pending = asyncio.create_task(operation)
                            try:
                                await self.wait_event(submission_started)
                                if interruption == 'cancel':
                                    robot.cancel()
                                else:
                                    clock.advance(2)
                                if interruption == 'cancel':
                                    await self.wait_event(released)
                            finally:
                                allow_submission.set()
                            if interruption == 'timeout':
                                with self.assertRaises(sdk.ExecutionError) as caught:
                                    await pending
                                outcome = caught.exception.result
                            else:
                                outcome = await pending
                            if sequence:
                                expected = (sdk.SequenceStatus.INDETERMINATE if interruption == 'timeout'
                                            else sdk.SequenceStatus.INTERRUPTED)
                                self.assertEqual(outcome.status, expected)
                                self.assertIsNone(outcome.trace[1])
                            else:
                                self.assertEqual(outcome.phase, 'unknown' if interruption == 'timeout' else 'cancelled')
                            self.assertEqual(endpoint.count('dog/action'), 0)
                            self.assertEqual(endpoint.count('dog/action/sequence'), 0)

    async def _check_release_coordination(self):
        from lite3.sdk.managed._managed import _Execution
        endpoint = ManagedEndpoint()
        endpoint.complete = False
        original = endpoint.open
        submission_started = threading.Event()
        allow_submission = threading.Event()
        interrupt_started = threading.Event()
        allow_interrupt = threading.Event()
        cleanup_started = threading.Event()
        duplicate_release = threading.Event()

        def gated_interrupt(request, timeout):
            if request.full_url.endswith('/api/dog/action/sequence'):
                reply = original(request, timeout)
                submission_started.set()
                if not allow_submission.wait(2):
                    raise AssertionError('submission was not released')
                return reply
            if request.full_url.endswith('/api/control/release'):
                if threading.current_thread().name == 'lite3-managed-interrupt':
                    interrupt_started.set()
                    if not allow_interrupt.wait(2):
                        raise AssertionError('interrupt release was not released')
                    return original(request, timeout)
                duplicate_release.set()
                raise URLError('redundant release failed')
            return original(request, timeout)

        endpoint.open = gated_interrupt
        original_release = _Execution.release

        def observe_release(execution, **kwargs):
            cleanup_started.set()
            return original_release(execution, **kwargs)

        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch.object(_Execution, 'release', observe_release):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                              poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as robot:
                pending = asyncio.create_task(robot.run_sequence(
                    [sdk.DogAction('forward', timeout=1), sdk.DogAction('backward', timeout=1)]))
                try:
                    await self.wait_event(submission_started)
                    robot.cancel()
                    await self.wait_event(interrupt_started)
                    allow_submission.set()
                    await self.wait_event(cleanup_started)
                finally:
                    allow_submission.set()
                    allow_interrupt.set()
                outcome = await pending
                self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                self.assertFalse(duplicate_release.is_set())
                self.assertEqual(endpoint.count('control/release'), 1)

    async def _check_preflight_cancellation(self):
        endpoint = ManagedEndpoint()
        status_started = threading.Event()
        allow_status = threading.Event()

        def fail_initial_status(request, timeout):
            status_started.set()
            if not allow_status.wait(2):
                raise AssertionError('initial status was not released')
            raise URLError('initial status reply was lost')

        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', request_timeout=.2, startup_hook=None) as robot:
                endpoint.open = fail_initial_status
                pending = asyncio.create_task(robot.run(sdk.DogAction('forward')))
                try:
                    await self.wait_event(status_started)
                    robot.cancel()
                finally:
                    allow_status.set()
                outcome = await pending
                self.assertEqual(outcome.phase, 'cancelled')
                self.assertEqual(endpoint.acquisitions, 0)

    async def _check_acquisition_cancellation(self):
        endpoint = ManagedEndpoint()
        acquired = threading.Event()
        allow_acquire_reply = threading.Event()
        original = endpoint.open

        def gated_acquire(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/control/acquire'):
                acquired.set()
                if not allow_acquire_reply.wait(2):
                    raise AssertionError('acquisition reply was not released')
            return reply

        endpoint.open = gated_acquire
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as robot:
                pending = asyncio.create_task(robot.run(sdk.DogAction('forward')))
                try:
                    await self.wait_event(acquired)
                    robot.cancel()
                finally:
                    allow_acquire_reply.set()
                outcome = await pending
                self.assertEqual(outcome.phase, 'cancelled')
                self.assertEqual(endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
                self.assertEqual(endpoint.count('dog/action'), 0)

    async def _check_queued_cancellation(self):
        endpoint = ManagedEndpoint()
        loop = asyncio.get_running_loop()
        occupied = threading.Event()
        allow_executor = threading.Event()
        executor = ThreadPoolExecutor(max_workers=1)

        def occupy_executor():
            occupied.set()
            if not allow_executor.wait(2):
                raise AssertionError('executor was not released')

        loop.set_default_executor(executor)
        occupied_future = None
        try:
            with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as robot:
                    endpoint.calls.clear()
                    occupied_future = loop.run_in_executor(None, occupy_executor)
                    await self.wait_event(occupied)
                    pending = asyncio.create_task(robot.run(sdk.DogAction('forward')))
                    await asyncio.sleep(0)
                    pending.cancel()
                    allow_executor.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await pending
                    self.assertEqual(endpoint.calls, [])
                    with patch.object(loop, 'run_in_executor', side_effect=RuntimeError('executor rejected work')):
                        with self.assertRaisesRegex(RuntimeError, 'executor rejected work'):
                            await robot.run(sdk.DogAction('forward'))
                    self.assertEqual(endpoint.calls, [])
                    self.assertEqual((await robot.run(sdk.DogAction('forward'))).phase, 'completed')
        finally:
            allow_executor.set()
            if occupied_future is not None:
                await occupied_future
            executor.shutdown(wait=True)

    async def test_observations_are_awaitable_and_preserve_feedback_and_lookup_errors(self):
        status, dog, arm, sample, action, operation = await asyncio.gather(
            self.client.get_status(), self.client.get_dog_status(),
            self.client.get_arm_status(), self.client.get_arm_state(),
            self.client.get_dog_action_status('action-1'), self.client.get_arm_operation('operation-1'))
        self.assertEqual((status.dog.phase, dog.phase), ('disarmed', 'disarmed'))
        self.assertIsNone(arm.position_deg)
        self.assertEqual(sample.position_deg.elbow, 3)
        self.assertEqual(sample.position_deg.hand, -44.3)
        self.assertTrue(sample.observed)
        self.assertEqual(action.id, 'action-1')
        self.assertEqual(action.speed, .15)
        self.assertEqual(operation.operation_id, 'operation-1')
        with self.assertRaises(sdk.DevClientError) as error:
            await self.client.get_dog_action_status('missing')
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(self.endpoint.acquisitions, 0)

    async def test_autonomous_mode_rejects_older_server_before_acquiring_control(self):
        with self.assertRaises(sdk.ExecutionError) as caught:
            await self.client.run(sdk.SetAutonomous(True))
        result = caught.exception.result
        self.assertEqual(result.phase, 'fault')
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
        self.assertEqual((await self.client.get_dog_status()).phase, 'moving')
        self.assertFalse(read.done())
        self.endpoint.complete = True
        self.assertEqual((await run).phase, 'completed')
        release.set()
        self.assertEqual((await read).position_deg.wrist, 4)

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
            await self.client.get_status()
        release.set()
        with self.assertRaises(asyncio.CancelledError):
            await read
        await close


class AsyncAutonomousModeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.receiver = DogStateReceiver('127.0.0.1')
        self.receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        self.sink = DatagramSink()
        for patcher in (patch.object(self.receiver, 'start'),
                        patch('lite3.server.control.service.socket.socket', return_value=self.sink),
                        patch('lite3.server.control.service.STOP_BURSTS', 1)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=self.receiver)
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_true_and_false_wait_for_the_matching_mode_command(self):
        results = [await self.client.run(sdk.SetAutonomous(enabled, timeout=2)) for enabled in (True, False)]
        for result, enabled in zip(results, (True, False)):
            self.assertEqual(result.phase, 'commanded_unverified', result)
            operation = result.status.dog.autonomous_action
            self.assertEqual(operation.id, result.action_id)
            self.assertIs(operation.enabled, enabled)
            self.assertEqual(operation.phase, 'completed')
        self.assertNotEqual(results[0].action_id, results[1].action_id)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.endpoint.bodies('dog/stand-up-if-not'), [])

    async def test_non_booleans_fail_before_any_network_request(self):
        for value in (0, 1, None, 'true'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await self.client.run(sdk.SetAutonomous(value))
        self.assertEqual(self.endpoint.calls, [])

    async def test_cancel_releases_a_queued_mode_switch(self):
        receiver = DogStateReceiver('127.0.0.1')
        receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        service = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=receiver)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as client:
                pending = asyncio.create_task(client.run(sdk.SetAutonomous(True, timeout=2)))
                deadline = asyncio.get_running_loop().time() + 1
                while service.status()['dog']['autonomous_action'] is None:
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(.001)
                pending.cancel()
                while service.status()['lease_active']:
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(.001)
                service._tick()
                with self.assertRaises(asyncio.CancelledError) as caught:
                    await pending
                self.assertIsNone(caught.exception.__cause__)
        status = service.status()
        self.assertFalse(status['lease_active'])
        self.assertEqual(status['dog']['autonomous_action']['phase'], 'cancelled')

    async def test_mismatched_mode_acknowledgement_is_uncertain(self):
        original = self.endpoint.open

        def wrong_acknowledgement(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/dog/set-autonomous'):
                value = json.load(response)
                value['dog']['autonomous_action']['enabled'] = False
                return HttpResponse(value)
            return response

        self.endpoint.open = wrong_acknowledgement
        with self.assertRaises(sdk.ExecutionError) as caught:
            await self.client.run(sdk.SetAutonomous(True, timeout=2))
        result = caught.exception.result
        self.assertEqual(result.phase, 'unknown')
        self.assertFalse(self.control.status()['lease_active'])

    async def test_hardware_command_reports_unverified_physical_mode(self):
        receiver = DogStateReceiver('127.0.0.1')
        receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        sink = DatagramSink()
        with patch.object(receiver, 'start'), patch('lite3.server.control.service.socket.socket', return_value=sink), \
                patch('lite3.server.control.service.STOP_BURSTS', 1):
            service = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=receiver)
            service.start()
            try:
                with patch('lite3.sdk._client.build_opener', return_value=ControlEndpoint(service)):
                    async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                        result = await client.run(sdk.SetAutonomous(True, timeout=2))
            finally:
                service.close()
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual(result.status.dog.autonomous_action.phase, 'completed')
        self.assertIn(0x21010C03, [packet[0] for packet in sink.packets])


if __name__ == '__main__':
    unittest.main()
