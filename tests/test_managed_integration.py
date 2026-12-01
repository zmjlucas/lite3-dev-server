"""Exercise managed execution through loopback HTTP and synthetic controllers."""
import asyncio
import os
import socket
import threading
import unittest
from unittest.mock import patch

import test_arm_integration as arm_integration
from src.camera import LatestFrame
from src.control import ControlService
from src.http_server import CameraHTTPServer
from src.lite3_dev_server import ArmAction, ArmJog, AsyncManagedClient, DogAction, ManagedClient, SetSpeed


class DispatchAudit:
    def __init__(self, control):
        self._lock = threading.Lock()
        self._calls = []
        self.leases = []
        original = control.dispatch

        def dispatch(action, body):
            with self._lock:
                self._calls.append((action, dict(body)))
            result = original(action, body)
            if action == 'control/acquire':
                with self._lock:
                    self.leases.append(result['lease'])
            return result

        control.dispatch = dispatch

    def calls(self, action=None):
        with self._lock:
            return [(name, dict(body)) for name, body in self._calls
                    if action is None or name == action]


def forbid_udp(test):
    """Allow the loopback HTTP transport while rejecting robot UDP sockets."""
    original = socket.socket
    attempts = []

    def create(*args, **kwargs):
        kind = kwargs.get('type', args[1] if len(args) > 1 else socket.SOCK_STREAM)
        if kind == socket.SOCK_DGRAM:
            attempts.append(kind)
            raise AssertionError('Offline managed tests must never open robot UDP sockets')
        return original(*args, **kwargs)

    guard = patch('socket.socket', side_effect=create)
    guard.start()
    test.addCleanup(guard.stop)
    test.addCleanup(lambda: test.assertEqual(attempts, []))


class ManagedDogIntegrationTests(unittest.TestCase):
    def setUp(self):
        forbid_udp(self)
        self.control = ControlService(environment='dev', simulate=True, dog_host='127.0.0.1')
        self.addCleanup(self.control.close)
        self.audit = DispatchAudit(self.control)
        self.server = CameraHTTPServer(0, LatestFrame('none'), bind='127.0.0.1', control=self.control)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever,
                                  kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)
        self.control.start()
        self.url = 'http://127.0.0.1:{}'.format(self.server.server_port)
        self.managed = ManagedClient(self.url)
        self.addCleanup(self.managed.close)

    def test_two_dog_actions_share_a_lease_and_preparation_through_http(self):
        result = self.managed.run_sequence(
            [DogAction('forward', duration=.1),
             DogAction('turn_left', speed=.2, duration=.1)],
            policy='completed_only', timeout=30)

        self.assertEqual(result.phase, 'completed', result)
        self.assertIsInstance(result.results, tuple)
        self.assertEqual(len(result.results), 2)
        self.assertEqual([item.phase for item in result.results], ['completed', 'completed'])
        self.assertEqual(len({item.action_id for item in result.results}), 2)
        for item in result.results:
            self.assertTrue(item.action_id)
            evidence = item.status['dog']['sequence']['actions']
            self.assertEqual(next(action['phase'] for action in evidence if action['id'] == item.action_id),
                             'completed')
            self.assertFalse(item.status['dog']['stop_verified'])
        self.assertFalse(result.results[-1].status['lease_active'])

        self.assertEqual(len(self.audit.leases), 1)
        stands = self.audit.calls('dog/stand-up-if-not')
        submissions = self.audit.calls('dog/action/sequence')
        self.assertEqual(len(stands), 1)
        self.assertEqual(len(submissions), 1)
        lease = self.audit.leases[0]
        stand, action = stands[0][1], submissions[0][1]
        self.assertEqual(stand['lease'], lease)
        self.assertEqual(action['lease'], lease)
        self.assertLess(stand['seq'], action['seq'])
        self.assertEqual([entry['name'] for entry in action['actions']], ['forward', 'turn_left'])
        renewed = [body for _, body in self.audit.calls('control/heartbeat') if body['lease'] == lease]
        self.assertGreaterEqual(len(renewed), 1)
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')
        self.assertFalse(self.control.status()['lease_active'])
        self.assertIsNone(self.control._socket)

    def test_speed_levels_persist_between_managed_steps_through_http(self):
        result = self.managed.run_sequence(
            [SetSpeed('medium'), DogAction('forward', duration=.05),
             SetSpeed('high'), DogAction('backward', duration=.05), SetSpeed()],
            policy='completed_only', timeout=30)
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([step.status['dog']['speed_level'] for step in result.results],
                         ['medium', 'medium', 'high', 'high', 'low'])
        self.assertEqual([result.results[i].status['dog']['action']['speed'] for i in (1, 3)],
                         [1.3, 2.5])
        self.assertEqual(len(self.audit.calls('dog/stand-up-if-not')), 1)
        self.assertEqual(len(self.audit.calls('dog/set-speed')), 3)
        batches = self.audit.calls('dog/action/sequence')
        self.assertEqual(len(batches), 2)
        self.assertEqual(len(self.audit.calls('control/acquire')), 1)
        self.assertTrue(all('speed' not in action for _, body in batches for action in body['actions']))
        self.assertEqual(self.control.status()['dog']['speed_level'], 'low')
        self.assertFalse(self.control.status()['lease_active'])

    def test_async_dog_completion_through_http(self):
        async def run():
            async with AsyncManagedClient(self.url) as managed:
                return await managed.run(DogAction('forward', duration=.1), timeout=15)

        result = asyncio.run(run())
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(result.status['dog']['phase'], 'disarmed')
        self.assertEqual(result.status['dog']['action']['id'], result.action_id)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertFalse(result.status['dog']['stop_verified'])
        self.assertGreaterEqual(len(self.audit.calls('control/heartbeat')), 2)

    def test_async_sequence_cancel_releases_the_http_lease(self):
        with self.control._lock:
            self.control._simulated_posture = 'standing'

        async def run():
            async with AsyncManagedClient(self.url, poll_interval=.01, heartbeat_interval=.1) as managed:
                pending = asyncio.create_task(managed.run_sequence(
                    [DogAction('forward', duration=1), DogAction('backward', duration=1)],
                    policy='completed_only', timeout=5))
                deadline = asyncio.get_running_loop().time() + 3
                while True:
                    sequence = self.control.status()['dog']['sequence']
                    if sequence is not None and sequence['phase'] == 'running':
                        break
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(.01)
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending

        asyncio.run(run())
        state = self.control.status()
        self.assertFalse(state['lease_active'])
        self.assertEqual(state['dog']['sequence']['phase'], 'cancelled')
        self.assertEqual([entry['phase'] for entry in state['dog']['sequence']['actions']],
                         ['cancelled', 'queued'])

    def test_managed_absolute_targets_work_in_simulation(self):
        result = self.managed.run(ArmAction({'e': 20}, duration=.05), timeout=5)
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(result.operation['target_position_deg']['e'], 20)


@unittest.skipUnless(os.name == 'posix', 'Bounded synthetic serial writes require POSIX')
class ManagedArmIntegrationTests(unittest.TestCase):
    def setUp(self):
        forbid_udp(self)
        # Reuse the loopback/pipe setup without inheriting the low-level SDK tests.
        arm_integration.ArmIntegrationTests.setUp(self)
        arm_integration.ArmIntegrationTests.initialize_gripper(self)
        self.audit = DispatchAudit(self.control)
        self.managed = ManagedClient('http://127.0.0.1:{}'.format(self.server.server_port))
        self.addCleanup(self.managed.close)

    def test_arm_submission_is_unverified_and_stops_sequence(self):
        result = self.managed.run_sequence(
            [ArmJog('e', 2., speed=20.), ArmJog('h', .5, speed=1.)],
            policy='completed_only', timeout=20)

        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual([item.phase for item in result.results], ['commanded_unverified'])
        for item in result.results:
            self.assertEqual(item.operation['operation_id'], item.action_id)
            self.assertEqual(item.operation['phase'], item.phase)
            self.assertFalse(item.operation['stop_verified'])
            self.assertIsNone(item.operation['gripper_position_deg'])
        self.assertEqual([body['joint'] for _, body in self.audit.calls('arm/jog')], ['e'])
        self.assertEqual(len(self.audit.leases), 1)
        self.assertEqual(self.transport.targets[-1][0]['e'], 32.)
        self.assertEqual(self.transport.targets[-1][0]['h'], -16.)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertIsNone(self.control._socket)

    def test_managed_absolute_action_initializes_hardware_targets(self):
        self.gateway.reconnect()
        result = self.managed.run(ArmAction(dict(b=10, s=20, e=30, w=40, h=-16), duration=.05,
                                            speed=55, acceleration=23), timeout=5)
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual(result.operation['commanded_position_deg']['h'], -16)
        self.assertEqual(self.transport.targets[-1][1:], (55, 23))
        self.assertTrue(self.control.status()['arm']['targets_initialized'])

    def test_async_arm_preserves_unverified_result(self):
        async def run():
            url = 'http://127.0.0.1:{}'.format(self.server.server_port)
            async with AsyncManagedClient(url) as managed:
                return await managed.run_sequence(
                    [ArmJog('e', 2., speed=20.), ArmJog('h', .5, speed=1.)],
                    policy='completed_only', timeout=20)

        result = asyncio.run(run())
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual([item.phase for item in result.results], ['commanded_unverified'])
        for item in result.results:
            self.assertFalse(item.operation['stop_verified'])
        self.assertEqual([body['joint'] for _, body in self.audit.calls('arm/jog')], ['e'])
        self.assertFalse(self.control.status()['lease_active'])


if __name__ == '__main__':
    unittest.main()
