"""Managed sequences against the real in-memory control engine, without sockets."""
import json
import asyncio
import socket
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import io

from lite3.server.control.service import ControlError, ControlService
from lite3.server.dog.state import DogStateReceiver
from tests.test_control import DatagramSink
from tests.test_dog_state import state_packet
from tests.test_dev_client import HttpResponse, protocol_headers
from tests.test_adaptive_elasticity import ElasticTransport
from lite3.sdk import DogAction, ManagedClient
from lite3.server.arm.gateway import ArmGatewayError
from lite3.server.arm.motion import ArmMotionGateway
import lite3.sdk as sdk


class ControlEndpoint:
    def __init__(self, control):
        self.control = control
        self.calls = []
        self.observations = []
        self.lock = threading.Lock()

    def open(self, request, timeout):
        path = request.full_url.split('/api/', 1)[1]
        body = json.loads(request.data) if request.data else None
        with self.lock:
            self.calls.append((path, body, time.monotonic()))
            if path in ('arm/jog', 'dog/lie-down'):
                self.observations.append((path, self.control.snapshot()))
        try:
            result = self.control.status() if path == 'status' else self.control.dispatch(path, body)
        except ControlError as error:
            status = {'invalid_request': 400, 'not_found': 404, 'conflict': 409,
                      'dog_unbalanced': 409, 'feedback_unavailable': 409,
                      'locked': 423, 'unavailable': 503}[error.code]
            payload = json.dumps({'error': str(error), 'code': error.code}).encode()
            raise HTTPError(request.full_url, status, str(error), protocol_headers(), io.BytesIO(payload))
        return HttpResponse(result)

    def bodies(self, path):
        with self.lock:
            return [body for name, body, _ in self.calls if name == path]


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

    def assert_shared_dog_sequence(self, result):
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([item.phase for item in result.results], ['completed', 'completed'])
        self.assertEqual(len({item.action_id for item in result.results}), 2)
        self.assertTrue(all(item.action_id for item in result.results))
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/action/sequence')), 1)
        self.assertEqual(self.endpoint.bodies('dog/action'), [])
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')

    def test_dog_timeout_ends_the_batch_after_stop_recovery(self):
        actions = [DogAction('forward', duration=.5, timeout=.05),
                   DogAction('backward', duration=.05, timeout=.5)]
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.003,
                           heartbeat_interval=.005, startup_hook=None) as client:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run_sequence(actions)
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT, result)
        self.assertEqual([step.phase for step in result.results], ['timed_out'])
        self.assertEqual(result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
        self.assertIsNone(result.trace[1])
        self.assertEqual(result.results[0].reason, 'action_timeout')
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        batches = self.endpoint.bodies('dog/action/sequence')
        self.assertEqual([[item['name'] for item in batch['actions']] for batch in batches],
                         [['forward', 'backward']])
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 1)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')

    def test_sync_sequence_uses_one_lease_and_one_preparation(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client.run_sequence([DogAction('forward', duration=.05, timeout=5),
                                          DogAction('backward', duration=.05, timeout=5)])
        self.assert_shared_dog_sequence(result)

    def test_relaxed_dog_timeout_leaves_the_next_action_unattempted(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client.run_sequence([DogAction('forward', duration=.5, timeout=.05),
                                          DogAction('backward', duration=.05, timeout=3)])
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT, result)
        self.assertEqual([step.phase for step in result.results], ['timed_out'])
        self.assertEqual(result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
        self.assertIsNone(result.trace[1])
        batches = self.endpoint.bodies('dog/action/sequence')
        self.assertEqual(len(batches), 1)
        self.assertIs(batches[0]['strict'], False)
        self.assertEqual([action['name'] for action in batches[0]['actions']], ['forward', 'backward'])
        self.assertFalse(self.control.status()['lease_active'])

    def test_held_batch_waits_for_fresh_stationary_feedback(self):
        original = self.endpoint.open
        terminal_seen, allow_fresh = threading.Event(), threading.Event()

        def delayed_feedback(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/status'):
                state = json.load(response)
                sequence = state['dog'].get('sequence')
                if sequence is not None and sequence['phase'] == 'completed' and not allow_fresh.is_set():
                    state['dog']['feedback']['sample_monotonic'] = sequence['zeroed_at']
                    terminal_seen.set()
                return HttpResponse(state)
            return response

        results = []
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            self.endpoint.open = delayed_feedback
            thread = threading.Thread(target=lambda: results.append(client.run_sequence(
                [DogAction('forward', duration=.05, timeout=3), DogAction('backward', duration=.05, timeout=3)])))
            thread.start()
            try:
                self.assertTrue(terminal_seen.wait(1))
                thread.join(.05)
                self.assertTrue(thread.is_alive(), 'held sequence returned before fresh stationary feedback')
            finally:
                allow_fresh.set()
                thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results[0].status, sdk.SequenceStatus.FINISHED)
            self.assertTrue(self.control.status()['lease_active'])

    def test_arm_write_fault_stops_the_sequence_even_when_dog_control_is_available(self):
        class FaultingElasticTransport(ElasticTransport):
            def set_adaptive_elasticity(self, enabled):
                raise ArmGatewayError('arm mode write failed')

        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        for strict in (True, False):
            sdk.set_default_strict(strict)
            for single in (True, False):
                with self.subTest(strict=strict, single=single):
                    gateway = ArmMotionGateway('/dev/testR5', transport=FaultingElasticTransport())
                    with self.control._lock:
                        self.control._arm_gateway = gateway
                        self.control._gateway_to_close = gateway
                    with ManagedClient('http://127.0.0.1:8080', poll_interval=.002,
                                       heartbeat_interval=.02, startup_hook=None) as client:
                        actions = [sdk.SetAdaptiveElasticity(True)]
                        if not single:
                            actions.append(sdk.SetAutonomous(True))
                        if strict:
                            with self.assertRaises(sdk.ExecutionError) as caught:
                                client.run_sequence(actions)
                            result = caught.exception.result
                        else:
                            result = client.run_sequence(actions)
                    self.assertEqual(result.status, sdk.SequenceStatus.FAILED, result)
                    self.assertEqual(result.trace[0].phase, 'fault')
                    self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
                    if not single:
                        self.assertIsNone(result.trace[1])
                        self.assertEqual(self.endpoint.bodies('dog/set-autonomous'), [])
                    gateway.close()

    def test_stand_still_keeps_the_dog_ready_for_the_requested_duration(self):
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                               heartbeat_interval=.02, startup_hook=None)
        self.addCleanup(client.close)
        results = []
        started = time.monotonic()
        action = sdk.StandStill(.12)
        worker = threading.Thread(target=lambda: results.append(client.run(action)))
        worker.start()
        self.addCleanup(worker.join, 1)
        deadline = time.monotonic() + 2
        while self.control.status()['dog']['phase'] != 'ready' and worker.is_alive():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.005)
        time.sleep(.03)
        self.assertTrue(worker.is_alive())
        self.assertTrue(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['velocity'], {'vx': 0., 'vy': 0., 'yaw': 0.})
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'completed', results[0])
        self.assertGreaterEqual(time.monotonic() - started, .12)
        self.assertTrue(self.endpoint.bodies('control/heartbeat'))
        self.assertFalse(any(value for code, value, _, _ in self.sink.packets
                             if code in (0x0140, 0x0145, 0x0141)))

    def test_stand_still_can_run_between_dog_actions(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client.run_sequence([DogAction('forward', duration=.05, timeout=5), sdk.StandStill(.03, timeout=5),
                                          DogAction('backward', duration=.05, timeout=5)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([item.phase for item in result.results], ['completed'] * 3)
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/action/sequence')), 2)

    def test_stand_still_rejects_invalid_durations(self):
        for duration in (0, -1, float('inf'), float('nan'), True):
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                sdk.StandStill(duration)

    def test_stand_still_reports_a_lost_release_response(self):
        original = self.endpoint.open

        def lose_release(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/control/release'):
                raise URLError('release response was lost')
            return response

        self.endpoint.open = lose_release
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            with self.assertRaisesRegex(sdk.CleanupError, 'release response was lost') as caught:
                client.run(sdk.StandStill(.03, timeout=3))
        self.assertEqual(caught.exception.result.phase, 'completed')

    def change_posture(self, code, value):
        if code == 0x21010202:
            self.basic = 1 if self.basic == 6 else 6

    def test_holding_keeps_one_lease_across_actions_until_disabled(self):
        self.sink.after_send = self.change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            time.sleep(.19)  # The service clock advances more than two seconds here.
            self.assertTrue(self.control.status()['lease_active'])
            self.assertEqual(client.run(DogAction('forward', duration=.05, timeout=3)).phase, 'completed')
            sequence = client.run_sequence([DogAction('backward', duration=.02, timeout=3), sdk.StandStill(.01, timeout=3)])
            self.assertEqual(sequence.status, sdk.SequenceStatus.FINISHED, sequence)
            self.assertEqual(client.run(sdk.ToggleCrawl(timeout=3)).phase, 'commanded_unverified')
            crawl_sequence = client.run_sequence([sdk.ToggleCrawl(timeout=3), sdk.DogPosture('lieDown', timeout=3)])
            self.assertEqual(crawl_sequence.status, sdk.SequenceStatus.FINISHED, crawl_sequence)
            self.assertEqual([step.phase for step in crawl_sequence.results], ['commanded_unverified', 'completed'])
            self.assertEqual(len(self.endpoint.bodies('dog/lie-down')), 1)
            self.assertTrue(self.control.status()['lease_active'])
            self.assertEqual(self.control.status()['dog']['phase'], 'ready')
            self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
            self.assertEqual(self.endpoint.bodies('control/release'), [])
            self.sink.packets.clear()
            time.sleep(.04)
            axes = [(code, value) for code, value, _, _ in self.sink.packets
                    if code in (0x0140, 0x0145, 0x0141)]
            self.assertTrue(axes)
            self.assertTrue(all(value == 0 for _, value in axes))
            self.assertEqual(client.run(sdk.SetHolding(False)).phase, 'completed')
            self.assertEqual(client.run(sdk.SetHolding(False)).phase, 'completed')
            self.assertFalse(self.control.status()['lease_active'])
            self.assertEqual(len(self.endpoint.bodies('control/release')), 1)

    def test_async_holding_survives_actions_and_close_releases_control(self):
        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                              heartbeat_interval=.02, startup_hook=None) as client:
                self.assertEqual((await client.run(sdk.SetHolding(True))).phase, 'completed')
                self.assertEqual((await client.run(sdk.StandStill(.03, timeout=3))).phase, 'completed')
                self.assertEqual((await client.run(DogAction('backward', duration=.05, timeout=3))).phase,
                                 'completed')
                self.assertTrue(self.control.status()['lease_active'])
                self.assertEqual(self.endpoint.bodies('control/release'), [])

        asyncio.run(exercise())
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)

    def test_holding_restores_standing_after_a_lie_down_action(self):
        self.sink.after_send = self.change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            result = client.run(sdk.DogPosture('lieDown', timeout=3))
            self.assertEqual(result.phase, 'completed', result)
            self.assertTrue(self.control.status()['lease_active'])
            self.assertEqual(self.control.status()['dog']['feedback']['posture'], 'standing')
            self.assertEqual(self.control.status()['dog']['phase'], 'ready')
            self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
            self.assertEqual(self.endpoint.bodies('control/release'), [])

    def test_cancelled_held_action_stops_renewal_and_releases_control(self):
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                               heartbeat_interval=.02, startup_hook=None)
        self.addCleanup(client.close)
        self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
        results = []
        worker = threading.Thread(target=lambda: results.append(
            client.run(DogAction('forward', duration=5, timeout=3))))
        worker.start()
        self.addCleanup(worker.join, 1)
        deadline = time.monotonic() + 2
        while self.control.status()['dog']['phase'] != 'moving':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.005)
        client.cancel()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled', results[0])
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(client.run(sdk.SetHolding(False)).phase, 'completed')

    def test_holding_requires_a_boolean_flag(self):
        with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as client:
            for flag in (None, 0, 1, 'true'):
                with self.subTest(flag=flag), self.assertRaises(ValueError):
                    client.run(sdk.SetHolding(flag))
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])

    def test_lost_holding_lease_is_not_reacquired_during_an_action(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            self.control.dispatch('dog/stop', {})
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run(DogAction('forward', duration=.05, timeout=3))
            result = caught.exception.result
            self.assertIn(result.phase, ('fault', 'unknown'))
            self.assertFalse(self.control.status()['lease_active'])
            self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
            self.assertEqual(self.endpoint.bodies('dog/action/sequence'), [])
        self.assertEqual(self.endpoint.bodies('control/release'), [])

    def test_restoration_failure_does_not_add_an_extra_sequence_result(self):
        original = self.endpoint.open

        self.sink.after_send = self.change_posture

        def fail_restoration(request, timeout):
            if (request.full_url.endswith('/api/dog/stand-up-if-not')
                    and self.endpoint.bodies('dog/lie-down')):
                raise URLError('standing restoration failed')
            return original(request, timeout)

        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            self.endpoint.open = fail_restoration
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run_sequence([DogAction('forward', duration=.05, timeout=3), sdk.DogPosture('lieDown', timeout=3)])
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE, result)
        self.assertEqual([item.phase for item in result.results], ['completed', 'completed'])

    def test_unverified_autonomous_mode_allows_the_next_posture(self):
        self.sink.after_send = self.change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client.run(sdk.SetAutonomous(True, timeout=3))
            self.assertEqual(result.phase, 'commanded_unverified', result)
            self.assertTrue(result.status.dog.autonomous_action.enabled)
            sequence = client.run_sequence([sdk.SetAutonomous(False, timeout=3), sdk.DogPosture('lieDown', timeout=3)])
        self.assertEqual(sequence.status, sdk.SequenceStatus.FINISHED, sequence)
        self.assertEqual([step.phase for step in sequence.results], ['commanded_unverified', 'completed'])
        self.assertFalse(sequence.results[0].status.dog.autonomous_action.enabled)
        self.assertEqual(len(self.endpoint.bodies('dog/lie-down')), 1)
        self.assertFalse(self.control.status()['lease_active'])

    def test_crawl_toggle_allows_the_next_posture(self):
        self.sink.after_send = self.change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            sequence = client.run_sequence([sdk.StandStill(.02, timeout=3), sdk.ToggleCrawl(timeout=3),
                                            sdk.DogPosture('lieDown', timeout=3)])
        self.assertEqual(sequence.status, sdk.SequenceStatus.FINISHED, sequence)
        self.assertEqual([step.phase for step in sequence.results], ['completed', 'commanded_unverified', 'completed'])
        crawl = sequence.results[1]
        self.assertEqual(crawl.action_id, crawl.status.dog.crawl_action.id)
        self.assertFalse(crawl.status.dog.crawl_action.verified)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/lie-down')), 1)
        self.assertFalse(self.control.status()['lease_active'])

    def test_async_sequence_sends_each_requested_crawl_toggle_once(self):
        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                              heartbeat_interval=.02, startup_hook=None) as client:
                return await client.run_sequence([sdk.ToggleCrawl(timeout=3), sdk.ToggleCrawl(timeout=3)])

        sequence = asyncio.run(exercise())
        self.assertEqual(sequence.status, sdk.SequenceStatus.FINISHED, sequence)
        self.assertEqual([step.phase for step in sequence.results], ['commanded_unverified'] * 2)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 2)

    def test_holding_status_failure_preserves_one_crawl_step(self):
        original = self.endpoint.open
        dispatched = False
        failed = 0

        def fail_holding_status(request, timeout):
            nonlocal dispatched, failed
            path = request.full_url.split('/api/', 1)[1]
            if path == 'status' and dispatched and failed < 2:
                failed += 1
                raise URLError('holding status response lost')
            response = original(request, timeout)
            if path in ('status', 'dog/toggle-crawl'):
                state = json.loads(response.getvalue())
                crawl = state['dog'].get('crawl_action')
                if crawl is not None and crawl['phase'] == 'completed':
                    dispatched = True
            return response

        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
            self.endpoint.open = fail_holding_status
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run_sequence([sdk.ToggleCrawl(timeout=3), sdk.DogPosture('lieDown', timeout=3)])
        sequence = caught.exception.result
        self.assertEqual(failed, 2)
        self.assertEqual(sequence.status, sdk.SequenceStatus.INDETERMINATE)
        self.assertIn('holding status response lost', sequence.reason)
        self.assertEqual([step.phase for step in sequence.results], ['commanded_unverified'])
        self.assertIsNone(sequence.trace[1])
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)
        self.assertEqual(self.endpoint.bodies('dog/lie-down'), [])

    def test_crawl_lost_response_is_not_retried(self):
        original = self.endpoint.open

        def lose_toggle_response(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/dog/toggle-crawl'):
                raise URLError('toggle response was lost')
            return response

        self.endpoint.open = lose_toggle_response
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run(sdk.ToggleCrawl(timeout=3))
            result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)

    def test_holding_cannot_be_a_sequence_step(self):
        with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as client:
            with self.assertRaisesRegex(ValueError, 'SetHolding.*run'):
                client.run_sequence([sdk.SetHolding(True), sdk.DogAction('forward')])
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])

    def test_posture_actions_run_on_both_managed_clients(self):
        self.sink.after_send = self.change_posture
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005, heartbeat_interval=.02, startup_hook=None) as client:
            for name in ('standUpIfNot', 'lieDownIfNot'):
                result = client.run(sdk.DogPosture(name, timeout=3))
                self.assertEqual(result.phase, 'completed', result)
                self.assertEqual(result.status.dog.posture_action.name, name)

        async def strict_postures():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                              heartbeat_interval=.02, startup_hook=None) as client:
                for name in ('standUp', 'lieDown'):
                    result = await client.run(sdk.DogPosture(name, timeout=3))
                    self.assertEqual(result.phase, 'completed', result)
                    self.assertEqual(result.status.dog.posture_action.name, name)

        asyncio.run(strict_postures())
        for route in ('stand-up-if-not', 'lie-down-if-not', 'stand-up', 'lie-down'):
            self.assertEqual(len(self.endpoint.bodies('dog/' + route)), 1)

    def test_holding_keeps_a_requested_manual_mode(self):
        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                              heartbeat_interval=.02, startup_hook=None) as client:
                self.assertEqual((await client.run(sdk.SetHolding(True))).phase, 'completed')
                self.sink.packets.clear()
                result = await client.run(sdk.SetAutonomous(False, timeout=3))
                self.assertEqual(result.phase, 'commanded_unverified', result)
                self.assertTrue(self.control.status()['lease_active'])
                self.assertTrue(self.control._dog.manual_output)
                modes = [code for code, _, _, _ in self.sink.packets if code in (0x21010C02, 0x21010C03)]
                self.assertEqual(modes[-1], 0x21010C02)

        asyncio.run(exercise())

    def test_adaptive_elasticity_keeps_the_holding_lease(self):
        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot

        def fresh_feedback():
            receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            return snapshot()

        transport = ElasticTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        with patch.object(receiver, 'snapshot', side_effect=fresh_feedback), patch.object(receiver, 'start'):
            control = ControlService(environment='dev', dog_host='127.0.0.1', dog_state=receiver,
                                     arm_gateway=gateway, clock=clock)
            self.addCleanup(control.close)
            control.start()
            endpoint = ControlEndpoint(control)
            with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                                   heartbeat_interval=.02, startup_hook=None) as client:
                    self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
                    result = client.run(sdk.SetAdaptiveElasticity(True))
                    self.assertEqual(result.phase, 'commanded_unverified', result)
                    self.assertTrue(result.operation.enabled)
                    self.assertTrue(control.status()['lease_active'])
                    self.assertEqual(len(endpoint.bodies('control/acquire')), 1)
                    self.assertEqual(endpoint.bodies('control/release'), [])
        self.assertEqual(transport.port.writes[0]['mode'], 1)

    def test_sync_crawl_reports_unverified_dispatch(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02, startup_hook=None) as client:
            result = client.run(sdk.ToggleCrawl(timeout=5))
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertFalse(result.status.dog.crawl_action.verified)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)
        self.assertFalse(self.control.status()['lease_active'])


if __name__ == '__main__':
    unittest.main()
