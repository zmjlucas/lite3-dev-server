"""Managed sequences against the real in-memory control engine, without sockets."""
import asyncio
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
import io

from src.control import ControlError, ControlService
from tests.test_dev_client import Response, protocol_headers
from lite3_dev_server import ArmJog, AsyncManagedClient, DogAction, DogPosture, ManagedClient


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
                      'locked': 423, 'unavailable': 503}[error.code]
            payload = json.dumps({'error': str(error), 'code': error.code}).encode()
            raise HTTPError(request.full_url, status, str(error), protocol_headers(), io.BytesIO(payload))
        return Response(result)

    def bodies(self, path):
        with self.lock:
            return [body for name, body, _ in self.calls if name == path]


class ControlledStandingFeedback:
    """Measured standing feedback whose last arrival can be held in place."""
    def __init__(self):
        self.lock = threading.Lock()
        self.frozen_at = None

    def start(self):
        return self

    def close(self):
        pass

    def freeze(self):
        with self.lock:
            self.frozen_at = time.monotonic()

    def resume(self):
        with self.lock:
            self.frozen_at = None

    def snapshot(self):
        now = time.monotonic()
        with self.lock:
            sampled = self.frozen_at if self.frozen_at is not None else now
        fresh = now - sampled <= .5
        return {'observed': True, 'simulated': False, 'fresh': fresh,
                'age_s': now - sampled, 'basic_state': 6, 'gait_state': 0,
                'motion_state': 0, 'standing': fresh, 'motion_ready': fresh,
                'posture': 'standing' if fresh else 'unknown',
                'sample_monotonic': sampled, 'reason': None if fresh else 'stale'}


class ContinuousManagedTests(unittest.TestCase):
    def setUp(self):
        self.control = ControlService(environment='dev', simulate=True, dog_host='127.0.0.1')
        self.control._simulated_posture = 'standing'
        self.control._simulated_sample_at = time.monotonic()
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3_dev_server.client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_shared_dog_sequence(self, result):
        self.assertEqual(result.phase, 'completed', result)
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

    def test_sync_sequence_uses_one_lease_and_one_preparation(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            result = client.run_sequence([DogAction('forward', duration=.05),
                                          DogAction('turn_left', duration=.05)],
                                         policy='completed_only', timeout=5)
        self.assert_shared_dog_sequence(result)

    def test_async_sequence_uses_one_lease_and_one_preparation(self):
        async def run():
            async with AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                                          heartbeat_interval=.1) as client:
                return await client.run_sequence([DogAction('forward', duration=.05),
                                                  DogAction('turn_left', duration=.05)],
                                                 policy='completed_only', timeout=5)
        self.assert_shared_dog_sequence(asyncio.run(run()))

    def test_mixed_sequence_holds_lease_between_dog_and_arm_steps(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            result = client.run_sequence([DogAction('forward', duration=.05),
                                          ArmJog('e', 2),
                                          DogAction('backward', duration=.05)],
                                         policy='completed_only', timeout=5)
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([item.phase for item in result.results], ['completed'] * 3)
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 1)
        batches = self.endpoint.bodies('dog/action/sequence')
        self.assertEqual(len(batches), 2)
        self.assertEqual(len({batch['lease'] for batch in batches}), 1)
        self.assertEqual(len(self.endpoint.bodies('arm/jog')), 1)
        before_arm = next(state for path, state in self.endpoint.observations if path == 'arm/jog')
        self.assertEqual(before_arm['dog']['velocity'], {'vx': 0.0, 'vy': 0.0, 'yaw': 0.0})
        self.assertFalse(self.control.status()['lease_active'])

    def test_posture_change_reprepares_under_the_same_lease(self):
        original = self.control._posture_tick

        def fast_simulated_transition(generation):
            transition = self.control._simulated_transition
            if transition is not None:
                self.control._simulated_transition = (transition[0], self.control._clock())
            return original(generation)

        self.control._posture_tick = fast_simulated_transition
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            result = client.run_sequence([DogAction('forward', duration=.05),
                                          DogPosture('lieDown'),
                                          DogAction('backward', duration=.05)],
                                         policy='completed_only', timeout=5)
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([item.phase for item in result.results], ['completed'] * 3)
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 2)
        before_lying = next(state for path, state in self.endpoint.observations if path == 'dog/lie-down')
        self.assertEqual(before_lying['dog']['velocity'], {'vx': 0.0, 'vy': 0.0, 'yaw': 0.0})

    def test_old_server_is_rejected_before_acquiring_control(self):
        original = self.endpoint.open

        def old_server(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/status'):
                state = json.loads(reply.getvalue())
                state['dog']['capabilities'].pop('max_sequence_actions')
                return Response(state)
            return reply

        self.endpoint.open = old_server
        with ManagedClient('http://127.0.0.1:8080') as client:
            result = client.run_sequence([DogAction('forward'), DogAction('backward')],
                                         policy='completed_only', timeout=5)
        self.assertEqual(result.phase, 'fault')
        self.assertIn('does not support', result.reason)
        self.assertEqual(result.results, ())
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])

    def test_cancel_stops_active_batch_without_starting_queued_action(self):
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.1)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=1), DogAction('backward', duration=1)],
            policy='completed_only', timeout=5)))
        worker.start()
        self.addCleanup(worker.join, 2)
        deadline = time.monotonic() + 3
        while not self.endpoint.bodies('dog/action/sequence'):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
        client.cancel()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled')
        sequence = self.control.status()['dog']['sequence']
        self.assertEqual(sequence['phase'], 'cancelled')
        self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        self.assertFalse(self.control.status()['lease_active'])

    def test_long_sequence_uses_bounded_batches_with_one_lease(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            result = client.run_sequence([DogAction('forward', duration=.001)] * 129,
                                         policy='completed_only', timeout=5)
        self.assertEqual(result.phase, 'completed', result.reason)
        self.assertEqual(len(result.results), 129)
        self.assertEqual(len({item.action_id for item in result.results}), 129)
        batches = self.endpoint.bodies('dog/action/sequence')
        self.assertEqual([len(batch['actions']) for batch in batches], [128, 1])
        self.assertEqual(len({batch['lease'] for batch in batches}), 1)
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 1)

    def test_async_task_cancel_cleans_up_running_sequence(self):
        async def run():
            async with AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                                          heartbeat_interval=.1) as client:
                pending = asyncio.create_task(client.run_sequence(
                    [DogAction('forward', duration=1), DogAction('backward', duration=1)],
                    policy='completed_only', timeout=5))
                deadline = asyncio.get_running_loop().time() + 3
                while not self.endpoint.bodies('dog/action/sequence'):
                    self.assertLess(asyncio.get_running_loop().time(), deadline)
                    await asyncio.sleep(.01)
                pending.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await pending

        asyncio.run(run())
        sequence = self.control.status()['dog']['sequence']
        self.assertEqual(sequence['phase'], 'cancelled')
        self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        self.assertFalse(self.control.status()['lease_active'])

    def test_cancel_releases_lease_before_waiting_for_an_inflight_heartbeat(self):
        heartbeat_entered = threading.Event()
        heartbeat_allowed = threading.Event()
        release_entered = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            if path == 'control/heartbeat' and self.endpoint.bodies('dog/action/sequence'):
                heartbeat_entered.set()
                if not heartbeat_allowed.wait(1):
                    raise AssertionError('test did not unblock heartbeat')
            if path == 'control/release':
                result = original(request, timeout)
                release_entered.set()
                return result
            return original(request, timeout)

        self.endpoint.open = open
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.05)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=.3), DogAction('backward', duration=.3)],
            policy='completed_only', timeout=5)))
        worker.start()
        try:
            self.assertTrue(heartbeat_entered.wait(3))
            client.cancel()
            self.assertTrue(release_entered.wait(.2), 'release waited for the heartbeat response')
            sequence = self.control.status()['dog']['sequence']
            self.assertEqual(sequence['phase'], 'cancelled')
            self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        finally:
            heartbeat_allowed.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled')

    def test_cancel_releases_lease_while_a_status_request_is_blocked(self):
        poll_entered = threading.Event()
        poll_allowed = threading.Event()
        released = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            if path == 'status' and self.endpoint.bodies('dog/action/sequence'):
                poll_entered.set()
                if not poll_allowed.wait(1):
                    raise AssertionError('test did not unblock status')
            result = original(request, timeout)
            if path == 'control/release':
                released.set()
            return result

        self.endpoint.open = open
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.1)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=.4), DogAction('backward', duration=.4)],
            policy='completed_only', timeout=5)))
        worker.start()
        try:
            self.assertTrue(poll_entered.wait(3))
            client.cancel()
            self.assertTrue(released.wait(.2), 'release waited for the blocked status request')
            sequence = self.control.status()['dog']['sequence']
            self.assertEqual(sequence['phase'], 'cancelled')
            self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        finally:
            poll_allowed.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled')

    def test_heartbeat_failure_releases_lease_while_status_is_blocked(self):
        poll_entered = threading.Event()
        poll_allowed = threading.Event()
        released = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            if path == 'status' and self.endpoint.bodies('dog/action/sequence'):
                poll_entered.set()
                if not poll_allowed.wait(1):
                    raise AssertionError('test did not unblock status')
            if path == 'control/heartbeat' and self.endpoint.bodies('dog/action/sequence'):
                raise URLError('heartbeat unavailable')
            result = original(request, timeout)
            if path == 'control/release':
                released.set()
            return result

        self.endpoint.open = open
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.05)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=.4), DogAction('backward', duration=.4)],
            policy='completed_only', timeout=5)))
        worker.start()
        try:
            self.assertTrue(poll_entered.wait(3))
            self.assertTrue(released.wait(.2), 'heartbeat failure did not trigger scoped release')
            sequence = self.control.status()['dog']['sequence']
            self.assertEqual(sequence['phase'], 'cancelled')
            self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        finally:
            poll_allowed.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'unknown')

    def test_cancel_releases_accepted_batch_while_its_reply_is_blocked(self):
        submitted = threading.Event()
        reply_allowed = threading.Event()
        released = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            result = original(request, timeout)
            if path == 'dog/action/sequence':
                submitted.set()
                if not reply_allowed.wait(1):
                    raise AssertionError('test did not unblock submission reply')
            elif path == 'control/release':
                released.set()
            return result

        self.endpoint.open = open
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.1)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=.4), DogAction('backward', duration=.4)],
            policy='completed_only', timeout=5)))
        worker.start()
        try:
            self.assertTrue(submitted.wait(3))
            client.cancel()
            self.assertTrue(released.wait(.2), 'release waited for the submission response')
            sequence = self.control.status()['dog']['sequence']
            self.assertEqual(sequence['phase'], 'cancelled')
            self.assertEqual([action['phase'] for action in sequence['actions']], ['cancelled', 'queued'])
        finally:
            reply_allowed.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled')

    def test_cancel_keeps_interrupt_release_evidence_after_another_owner_starts(self):
        poll_entered = threading.Event()
        poll_allowed = threading.Event()
        released = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            result = original(request, timeout)
            if path == 'status' and self.endpoint.bodies('dog/action/sequence') and not poll_entered.is_set():
                poll_entered.set()
                if not poll_allowed.wait(3):
                    raise AssertionError('test did not unblock status')
            elif path == 'control/release':
                released.set()
            return result

        self.endpoint.open = open
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.1)
        self.addCleanup(client.close)
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run_sequence(
            [DogAction('forward', duration=.05), DogAction('backward', duration=1)],
            policy='completed_only', timeout=5)))
        worker.start()
        other_lease = None
        try:
            self.assertTrue(poll_entered.wait(3))
            deadline = time.monotonic() + 2
            while self.control.status()['dog']['sequence']['actions'][1]['phase'] != 'running':
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.005)
            client.cancel()
            self.assertTrue(released.wait(.2))
            original_ids = [action['id'] for action in self.control.status()['dog']['sequence']['actions']]
            other_lease = self.control.dispatch('control/acquire', {'owner': 'other-controller'})['lease']
            self.control.dispatch('dog/stand-up-if-not', {'lease': other_lease, 'seq': 1})
            deadline = time.monotonic() + 2
            while not self.control.status()['dog']['actions_enabled']:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
            self.control.dispatch('dog/action/sequence', {
                'lease': other_lease, 'seq': 2, 'deadline_monotonic': time.monotonic() + 2,
                'actions': [{'name': 'forward', 'speed': .1, 'duration': .05},
                            {'name': 'backward', 'speed': .1, 'duration': 1}],
            })
        finally:
            poll_allowed.set()
            worker.join(2)
            if other_lease is not None:
                try:
                    self.control.dispatch('control/release', {'lease': other_lease})
                except ControlError:
                    pass
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].phase, 'cancelled')
        self.assertEqual([item.phase for item in results[0].results], ['completed', 'cancelled'])
        self.assertEqual([item.action_id for item in results[0].results], original_ids)

    def test_expired_execution_never_starts_a_successor_if_release_fails(self):
        original = self.endpoint.open

        def open(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                raise URLError('release unavailable')
            return original(request, timeout)

        self.endpoint.open = open
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            result = client.run_sequence([DogAction('forward', duration=.6),
                                          DogAction('backward', duration=.2)],
                                         policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'timed_out', result)
        time.sleep(.45)
        sequence = self.control.status()['dog']['sequence']
        self.assertIn(sequence['phase'], ('fault', 'cancelled'))
        self.assertEqual(sequence['actions'][1]['phase'], 'queued')
        self.assertFalse(self.control.status()['lease_active'])

    def test_posture_waits_for_a_standing_sample_after_zero_velocity(self):
        feedback = ControlledStandingFeedback()
        control = ControlService(dog_host='127.0.0.1', dog_state=feedback)
        control._send = lambda *args, **kwargs: True
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(control)
        original = endpoint.open

        def freeze_on_batch(request, timeout):
            if request.full_url.endswith('/api/dog/action/sequence'):
                feedback.freeze()
            return original(request, timeout)

        endpoint.open = freeze_on_batch
        outcomes = []
        with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
            client = ManagedClient('http://127.0.0.1:8080', poll_interval=.01, heartbeat_interval=.1)
            worker = threading.Thread(target=lambda: outcomes.append(client.run_sequence(
                [DogAction('forward', duration=.05), DogPosture('standUpIfNot')],
                policy='completed_only', timeout=4)))
            worker.start()
            try:
                deadline = time.monotonic() + 2
                while True:
                    sequence = control.status()['dog']['sequence']
                    if sequence is not None and sequence['phase'] == 'completed':
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.01)
                time.sleep(.08)
                self.assertEqual(len(endpoint.bodies('dog/stand-up-if-not')), 1)
            finally:
                feedback.resume()
                worker.join(2)
                client.close()
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0].phase, 'completed', outcomes[0])
        self.assertEqual(len(endpoint.bodies('dog/stand-up-if-not')), 2)

    def test_cancel_reports_completed_and_active_segments_from_release(self):
        client = ManagedClient('http://127.0.0.1:8080', poll_interval=.45, heartbeat_interval=.1)
        self.addCleanup(client.close)
        outcomes = []
        worker = threading.Thread(target=lambda: outcomes.append(client.run_sequence(
            [DogAction('forward', duration=.05), DogAction('backward', duration=1)],
            policy='completed_only', timeout=5)))
        worker.start()
        try:
            deadline = time.monotonic() + 3
            while True:
                sequence = self.control.status()['dog']['sequence']
                if sequence is not None and sequence['actions'][1]['phase'] == 'running':
                    break
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.005)
            client.cancel()
        finally:
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0].phase, 'cancelled')
        self.assertEqual([item.phase for item in outcomes[0].results], ['completed', 'cancelled'])
        self.assertEqual([item.action_id for item in outcomes[0].results],
                         [action['id'] for action in self.control.status()['dog']['sequence']['actions']])

    def test_keyboard_interrupt_releases_the_shared_lease(self):
        original = self.endpoint.open

        def interrupt(request, timeout):
            if (request.full_url.endswith('/api/status') and
                    self.endpoint.bodies('dog/action/sequence')):
                raise KeyboardInterrupt()
            return original(request, timeout)

        self.endpoint.open = interrupt
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01,
                           heartbeat_interval=.1) as client:
            with self.assertRaises(KeyboardInterrupt):
                client.run_sequence([DogAction('forward', duration=1), DogAction('backward', duration=1)],
                                    policy='completed_only', timeout=5)
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
        self.assertFalse(self.control.status()['lease_active'])

    def test_unavailable_later_action_fails_before_acquiring_control(self):
        original = self.endpoint.open

        def limited_server(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/status'):
                state = json.loads(reply.getvalue())
                del state['dog']['capabilities']['actions']['backward']
                return Response(state)
            return reply

        self.endpoint.open = limited_server
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.01) as client:
            result = client.run_sequence([DogAction('forward', duration=.05),
                                          DogAction('backward', duration=.05)],
                                         policy='completed_only', timeout=5)
        self.assertEqual(result.phase, 'fault')
        self.assertEqual(result.results, ())
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])


if __name__ == '__main__':
    unittest.main()
