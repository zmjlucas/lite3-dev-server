"""Managed sequences against the real in-memory control engine, without sockets."""
import asyncio
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import lite3.sdk as sdk
from lite3.sdk import _public_types as steps
from lite3.sdk._public_types import DogAction
from lite3.sdk import ManagedClient
from lite3.connection import Profile
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from tests.fixtures.control import DatagramSink, state_packet
from tests.fixtures.http_connection import ControlEndpoint


class ContinuousManagedTests(unittest.TestCase):
    def setUp(self):
        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot
        self.basic = 6

        def fresh_feedback():
            receiver._accept_datagram(state_packet(self.basic), ('127.0.0.1', 50000))
            return snapshot()

        self.sink = DatagramSink()
        real_socket = socket.socket

        def socket_factory(*args, **kwargs):
            if args[:2] == (socket.AF_INET, socket.SOCK_DGRAM):
                return self.sink
            return real_socket(*args, **kwargs)

        for patcher in (patch.object(receiver, 'snapshot', side_effect=fresh_feedback),
                        patch.object(receiver, 'start'),
                        patch('lite3.server.control.service.socket.socket', side_effect=socket_factory),
                        patch('lite3.server.control.service.STOP_BURSTS', 1)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = ControlService(environment='dev', dog_host='127.0.0.1',
                                      dog_state=receiver, clock=clock)
        self.assertTrue(self.control.status()['dog']['feedback']['standing'])
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_dog_timeout_ends_a_full_batch_after_stop_recovery(self):
        limit = self.control.status()['dog']['capabilities']['max_sequence_actions']
        # Exercise the full HTTP request with long JSON representations of valid speeds and durations.
        actions = [DogAction('move_forward', duration=.5, timeout=.05)]
        actions.extend([DogAction('turn_right', speed=1 / 7, duration=1 / 3)] * (limit - 1))
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.003,
                           heartbeat_interval=.005, startup_hook=None) as client:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client._run_sequence(actions)
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT, result)
        self.assertEqual([step.phase for step in result.results], ['timed_out'])
        self.assertEqual(result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
        self.assertEqual(result.trace[1:], (None,) * (limit - 1))
        self.assertEqual(result.results[0].reason, 'action_timeout')
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        batches = self.endpoint.bodies('dog/action/sequence')
        self.assertEqual([[item['name'] for item in batch['actions']] for batch in batches],
                         [[action.name for action in actions]])
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 0)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')

    def test_sync_sequence_uses_one_lease_and_one_preparation(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client._run_sequence([DogAction('move_forward', duration=.05, timeout=5),
                                          DogAction('move_left', speed=.5, duration=.05),
                                          DogAction('move_right', duration=.05),
                                          DogAction('move_backward', duration=.05, timeout=5)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([item.phase for item in result.results], ['completed'] * 4)
        self.assertEqual(len({item.action_id for item in result.results}), 4)
        self.assertIn((0x0145, .5), [p[:2] for p in self.sink.packets])
        self.assertIn((0x0145, -.1), [p[:2] for p in self.sink.packets])
        self.assertTrue(all(item.action_id for item in result.results))
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 0)
        self.assertEqual(len(self.endpoint.bodies('dog/action/sequence')), 1)
        self.assertEqual(self.endpoint.bodies('dog/action'), [])
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')

    def test_task_cancel_waits_for_cleanup_and_client_can_be_reused(self):
        moving = threading.Event()

        def observe(code, value):
            if code == 0x0140 and value:
                moving.set()

        self.sink.after_send = observe

        async def run():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                              heartbeat_interval=.02, startup_hook=None) as client:
                task = asyncio.create_task(client.dog.move_forward(duration=5))
                loop = asyncio.get_running_loop()
                self.assertTrue(await loop.run_in_executor(None, moving.wait, 1))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                status = self.control.status()
                self.assertFalse(status['lease_active'])
                self.assertEqual(status['dog']['phase'], 'disarmed')
                self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
                result = await client.dog.move_right(duration=.05)
                self.assertEqual(result.phase, 'completed')
                self.assertIn((0x0145, -.1), [p[:2] for p in self.sink.packets])

        asyncio.run(run())

    def test_preparation_timeout_leaves_the_current_owner_in_control(self):
        lease = self.control.dispatch('control/acquire', {'owner': 'other'})['lease']
        with ManagedClient('http://127.0.0.1:8080', lease_policy='wait', preparation_timeout=.02,
                           poll_interval=.002, startup_hook=None) as client:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client._run_sequence([DogAction('move_forward'), steps.Stall(.01)])
        outcome = caught.exception.result
        self.assertEqual(outcome.status, sdk.SequenceStatus.TIMED_OUT)
        self.assertEqual(outcome.reason_code, sdk.ReasonCode.PREPARATION_TIMEOUT)
        self.assertIsNone(outcome.trace[0].action_id)
        self.assertIsNone(outcome.trace[1])
        self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])
        self.assertEqual(self.endpoint.bodies('control/release'), [])
        self.control.dispatch('control/release', {'lease': lease})

    def test_holding_keeps_one_lease_across_actions_until_disabled(self):
        def change_posture(code, value):
            if code == 0x21010202:
                self.basic = 1 if self.basic == 6 else 6

        self.sink.after_send = change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            with client.control() as control:
                time.sleep(.19)
                self.assertTrue(self.control.status()['lease_active'])
                self.assertEqual(control.dog.move_forward(duration=.05, timeout=3).phase, 'completed')
                self.assertEqual(control.dog.lie_down(timeout=3).phase, 'completed')
                self.assertEqual(len(self.endpoint.bodies('dog/lie-down-if-not')), 1)
                self.assertTrue(self.control.status()['lease_active'])
                self.assertFalse(self.control.status()['dog']['feedback']['standing'])
                self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
                self.assertEqual(self.endpoint.bodies('control/release'), [])
            self.assertFalse(self.control.status()['lease_active'])
            self.assertEqual(len(self.endpoint.bodies('control/release')), 1)

    def test_viewer_emergency_revokes_session_without_reacquisition(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            with client.control() as control:
                with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as viewer:
                    self.assertTrue(viewer.emergency_stop().estop)
                with self.assertRaises((sdk.ExecutionError, sdk.CleanupError, RuntimeError)):
                    control.dog.move_forward(duration=.05, timeout=3)
                self.assertFalse(self.control.status()['lease_active'])
                self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
                self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])

    def test_crawl_lost_response_is_not_retried(self):
        original = self.endpoint.open

        def lose_toggle_response(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/dog/toggle-crawl'):
                response.close()
                raise URLError('toggle response was lost')
            return response

        self.endpoint.open = lose_toggle_response
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.dog.toggle_crawl(timeout=3)
            result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)

    def test_task_interrupted_during_session_checks_prevents_submission(self):
        from lite3.sdk.settings import readiness

        async def run():
            ready = threading.Event()
            proceed = threading.Event()

            def slow_check(*args):
                ready.set()
                proceed.wait(1)
                return readiness(*args)

            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', startup_hook=None,
                                              heartbeat_interval=.02, poll_interval=.003) as robot:
                async with robot.control() as owner:
                    with patch('lite3.sdk.managed.session.readiness', side_effect=slow_check):
                        task = asyncio.create_task(owner.dog.move_forward(duration=.1))
                        self.assertTrue(await asyncio.get_running_loop().run_in_executor(None, ready.wait, 1))
                        task.cancel()
                        await asyncio.sleep(0)
                        task.cancel()
                        await asyncio.sleep(0)
                        self.assertFalse(task.done())
                        proceed.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    self.assertFalse(self.control.status()['lease_active'])
                    self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])
                    self.assertEqual(self.endpoint.bodies('dog/action'), [])
        asyncio.run(run())

    def test_session_limits_apply_to_held_input_and_timed_movement_defaults(self):
        profile = Profile(url='http://127.0.0.1:8080', constraints={'max_duration': .1, 'max_speed': .1})
        with ManagedClient.connect(profile, startup_hook=None, poll_interval=.005, heartbeat_interval=.02) as client:
            with client.control() as control:
                for ttl in (.03, .3):
                    with self.assertRaisesRegex(ValueError, 'timed movement'):
                        control.dog.velocity(vx=.1, ttl=ttl)
                self.assertEqual(self.endpoint.bodies('dog/velocity'), [])
                with self.assertRaisesRegex(ValueError, 'Exceeded duration'):
                    control.continuous([('dog.move_forward', {})])
                with self.assertRaisesRegex(ValueError, 'Exceeded speed'):
                    control.continuous([('dog.move_forward', {'duration': .05}),
                                        ('dog.turn_left', {'duration': .05, 'speed': None})])
                self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])
                self.assertEqual(self.endpoint.bodies('dog/action'), [])
                self.assertEqual(control.dog.move_forward(duration=.05).phase, 'completed')

    def test_lying_walk_is_blocked_without_standing(self):
        self.basic = 1
        with ManagedClient('http://127.0.0.1:8080', startup_hook=None, poll_interval=.005) as client:
            with client.control() as owner:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    owner.dog.move_right()
            self.assertEqual(caught.exception.result.reason_code, sdk.ReasonCode.DOG_NOT_STANDING)
            self.assertEqual(self.endpoint.bodies('dog/stand-up-if-not'), [])
            self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])
