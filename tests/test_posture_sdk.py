"""Named posture APIs through real loopback HTTP, with simulated motion."""
import asyncio
import threading
import unittest

from src.camera import LatestFrame
from src.control import ControlService
from src.http_server import CameraHTTPServer
from src.lite3_dev_server import DevClient, DevClientError, ManagedClient, AsyncManagedClient
from test_control import Clock
from test_managed_integration import forbid_udp


class PostureSDKTests(unittest.TestCase):
    def setUp(self):
        forbid_udp(self)
        self.clock = Clock()
        self.control = ControlService(environment='dev', simulate=True, clock=self.clock)
        self.addCleanup(self.control.close)
        self.server = CameraHTTPServer(0, LatestFrame('none'), bind='127.0.0.1', control=self.control)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)
        self.url = 'http://127.0.0.1:{}'.format(self.server.server_port)
        self.client = DevClient(self.url, target='simulation')

    def settle(self):
        for _ in range(32):
            self.clock.advance(.2)
            self.client.heartbeat()
            self.control._tick()

    def test_direct_strict_and_conditional_round_trip(self):
        self.client.acquire()
        result = self.client.lieDownIfNot()
        self.assertEqual(result['dog']['posture_action']['phase'], 'completed')
        with self.assertRaisesRegex(DevClientError, 'lieDownIfNot'):
            self.client.lieDown()
        self.client.release()
        self.client.acquire()
        self.client.standUp()
        self.settle()
        self.assertEqual(self.client.status()['dog']['feedback']['posture'], 'standing')
        self.assertFalse(self.client.preflight('dog/stand-up')['ok'])
        self.assertTrue(self.client.preflight('dog/stand-up-if-not')['ok'])
        self.client.standUpIfNot()
        self.client.lieDown()
        self.settle()
        self.assertEqual(self.client.status()['dog']['feedback']['posture'], 'lying')
        self.assertTrue(self.client.preflight('dog/stand-up')['ok'])

    def test_managed_and_async_methods_preserve_conflict_reason_and_cleanup(self):
        # Drive the existing simulation with an accelerated clock and independent writer.
        stop = threading.Event()
        def drive():
            while not stop.wait(.01):
                self.clock.advance(.1)
                self.control._tick()
        worker = threading.Thread(target=drive, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(stop.set)
        with ManagedClient(self.url, heartbeat_interval=.02, poll_interval=.01) as managed:
            for method in (managed.standUp, managed.standUpIfNot, managed.lieDown, managed.lieDownIfNot):
                result = method(timeout=5)
                self.assertEqual(result.phase, 'completed', result)
                self.assertFalse(self.control.status()['lease_active'])
            result = managed.lieDown(timeout=5)
            self.assertEqual(result.phase, 'fault', result)
            self.assertIn('lieDownIfNot', result.reason)
        async def run():
            async with AsyncManagedClient(self.url, heartbeat_interval=.02, poll_interval=.01) as managed:
                for method in (managed.standUp, managed.standUpIfNot, managed.lieDown, managed.lieDownIfNot):
                    result = await method(timeout=5)
                    self.assertEqual(result.phase, 'completed', result)
                result = await managed.lieDown(timeout=5)
                self.assertEqual(result.phase, 'fault')
                self.assertIn('lieDownIfNot', result.reason)
        asyncio.run(run())

    def test_cleanup_conflict_observes_superseding_controller_before_success(self):
        original = self.control.dispatch
        replacement = []

        def dispatch(action, body):
            if action == 'control/release' and not replacement:
                original('dog/stop', {})
                lease = original('control/acquire', {'owner': 'racing-controller'})['lease']
                replacement.append(lease)
                original('dog/stand-up', {'lease': lease, 'seq': 1})
            return original(action, body)

        self.control.dispatch = dispatch
        with ManagedClient(self.url) as managed:
            result = managed.lieDownIfNot(timeout=2)
        self.assertEqual(result.phase, 'unknown', result)
        self.assertTrue(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['posture_action']['phase'], 'running')

    def test_async_cancellation_cleans_up_pending_posture(self):
        async def run():
            async with AsyncManagedClient(self.url, poll_interval=.01) as managed:
                pending = asyncio.create_task(managed.standUp(timeout=5))
                for _ in range(100):
                    operation = self.control.status()['dog']['posture_action']
                    if operation is not None and operation['phase'] == 'running':
                        break
                    await asyncio.sleep(.01)
                else:
                    self.fail('Posture was not submitted')
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
                self.assertFalse(self.control.status()['lease_active'])
                self.assertEqual(self.control.status()['dog']['posture_action']['phase'], 'cancelled')
        asyncio.run(run())

    def test_cleanup_fault_preserves_newer_observed_status(self):
        original = self.control.dispatch
        def dispatch(action, body):
            response = original(action, body)
            if action == 'control/release':
                # Emulate a hardware stop burst failing after its initial response.
                response['dog']['phase'] = 'stopping'
                self.control._failure_locked()
            return response
        self.control.dispatch = dispatch
        with ManagedClient(self.url, poll_interval=.01) as managed:
            result = managed.lieDownIfNot(timeout=2)
        self.assertEqual(result.phase, 'fault', result)
        self.assertEqual(result.status['dog']['error'], 'Dog UDP send failed')
        self.assertEqual(result.status['dog']['phase'], 'error')
