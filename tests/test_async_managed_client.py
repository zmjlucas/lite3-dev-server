"""Async lifecycle at the real SDK's HTTP boundary; no robot I/O."""
import asyncio
import json
import threading
import unittest
from unittest.mock import patch

from tests.test_managed_client import ManagedEndpoint
from tests.test_continuous_managed import ControlEndpoint
from tests.test_control import DatagramSink
from tests.test_dev_client import Response
from tests.test_dog_state import state_packet
from src.control import ControlService
from src.dog_state import DogStateReceiver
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

    async def test_autonomous_mode_rejects_older_server_before_acquiring_control(self):
        result = await self.client.setAutonomous(True)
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


class AsyncAutonomousModeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.control = ControlService(environment='dev', simulate=True)
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3_dev_server.client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_true_and_false_wait_for_the_matching_mode_command(self):
        results = [await self.client.setAutonomous(enabled, timeout=2) for enabled in (True, False)]
        for result, enabled in zip(results, (True, False)):
            self.assertEqual(result.phase, 'completed', result)
            operation = result.status['dog']['autonomous_action']
            self.assertEqual(operation['id'], result.action_id)
            self.assertIs(operation['enabled'], enabled)
            self.assertEqual(operation['phase'], 'completed')
        self.assertNotEqual(results[0].action_id, results[1].action_id)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.endpoint.bodies('dog/stand-up-if-not'), [])

    async def test_non_booleans_fail_before_any_network_request(self):
        for value in (0, 1, None, 'true'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                await self.client.setAutonomous(value)
        self.assertEqual(self.endpoint.calls, [])

    async def test_cancel_releases_a_queued_mode_switch(self):
        service = ControlService(environment='dev', simulate=True)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service)
        with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.002) as client:
                pending = asyncio.create_task(client.setAutonomous(True, timeout=2))
                deadline = asyncio.get_running_loop().time() + 1
                while service.status()['dog']['autonomous_action'] is None:
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(.001)
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
        service._tick()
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
                return Response(value)
            return response

        self.endpoint.open = wrong_acknowledgement
        result = await self.client.setAutonomous(True, timeout=2)
        self.assertEqual(result.phase, 'unknown')
        self.assertFalse(self.control.status()['lease_active'])

    async def test_hardware_command_reports_unverified_physical_mode(self):
        receiver = DogStateReceiver('127.0.0.1')
        receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        sink = DatagramSink()
        with patch.object(receiver, 'start'), patch('src.control.socket.socket', return_value=sink), \
                patch('src.control.STOP_BURSTS', 1):
            service = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=receiver)
            service.start()
            try:
                with patch('lite3_dev_server.client.build_opener', return_value=ControlEndpoint(service)):
                    async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005) as client:
                        result = await client.setAutonomous(True, timeout=2)
            finally:
                service.close()
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual(result.status['dog']['autonomous_action']['phase'], 'completed')
        self.assertIn(0x21010C03, [packet[0] for packet in sink.packets])


if __name__ == '__main__':
    unittest.main()
