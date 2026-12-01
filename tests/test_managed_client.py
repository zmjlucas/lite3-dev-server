"""Managed execution contracts at the validated HTTP boundary; no robot I/O."""
import copy
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from src.dog_actions import action_capabilities

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from lite3_dev_server import DogAction, ManagedClient
from tests.test_dev_client import Response, control_status, protocol_headers


class ManagedEndpoint:
    """A tiny protocol peer with inspectable requests and explicit race gates."""

    def __init__(self):
        self.calls = []
        self.lock = threading.RLock()
        self.state = control_status()
        self.lease = None
        self.acquisitions = 0
        self.submissions = 0
        self.terminal_phase = 'completed'
        self.complete = True
        self.submitted = threading.Event()
        self.heartbeat_seen = threading.Event()
        self.lose_reply = False

    def count(self, path):
        with self.lock:
            return sum(call[0] == path for call in self.calls)

    def bodies(self, path):
        with self.lock:
            return [call[1] for call in self.calls if call[0] == path]

    def error(self, path, status, message='injected rejection'):
        return HTTPError('http://127.0.0.1/api/' + path, status, message,
                         protocol_headers(), io.BytesIO(json.dumps({'error': message}).encode()))

    def open(self, request, timeout):
        path = request.full_url.split('/api/', 1)[1]
        body = json.loads(request.data) if request.data else None
        with self.lock:
            self.calls.append((path, body, threading.current_thread()))
            dog = self.state['dog']
            self.state['server_monotonic'] = time.monotonic()
            if dog['feedback']['fresh']:
                dog['feedback']['sample_monotonic'] = time.monotonic()
            if path == 'status':
                action = dog['action']
                if self.complete and action is not None and action['phase'] == 'running':
                    action.update(phase=self.terminal_phase, remaining_s=0.0, reason='injected terminal state')
                    sequence = dog.get('sequence')
                    if sequence is not None and sequence['phase'] == 'running':
                        current = next(item for item in sequence['actions'] if item['id'] == action['id'])
                        current.update(action)
                        queued = next((item for item in sequence['actions'] if item['phase'] == 'queued'), None)
                        if self.terminal_phase == 'completed' and queued is not None:
                            queued['phase'] = 'running'
                            dog['action'] = dict(queued)
                            self.submissions += 1
                        elif self.terminal_phase == 'completed':
                            sequence['phase'] = 'completed'
                            sequence['zeroed_at'] = time.monotonic()
                            dog.update(phase='ready', actions_enabled=True)
                        else:
                            sequence['phase'] = self.terminal_phase
                            dog['phase'] = 'disarmed'
                            self.state['lease_active'] = False
                            self.lease = None
                    else:
                        dog['phase'] = 'disarmed'
                        self.state['lease_active'] = False
                        self.lease = None
                value = self.state
            elif path == 'control/acquire':
                if self.lease is not None:
                    raise self.error(path, 409, 'Control is owned')
                self.acquisitions += 1
                self.lease = 'lease-{}'.format(self.acquisitions)
                self.state['lease_active'] = True
                value = dict(lease=self.lease, status=self.state)
            elif path in ('control/heartbeat', 'control/release'):
                if body.get('lease') != self.lease or self.lease is None:
                    raise self.error(path, 409, 'A current control lease is required')
                if path == 'control/heartbeat':
                    self.heartbeat_seen.set()
                else:
                    self.lease = None
                    self.state['lease_active'] = False
                    self.state['dog']['phase'] = 'disarmed'
                value = self.state
            elif path == 'dog/stand-up-if-not':
                self.state['dog']['phase'] = 'ready'
                self.state['dog']['actions_enabled'] = True
                value = self.state
            elif path == 'dog/set-speed':
                self.state['dog']['speed_level'] = body['level']
                for name in ('forward', 'backward'):
                    self.state['dog']['capabilities']['actions'][name]['max_speed'] = {
                        'low': .5, 'medium': 1.3, 'high': 2.5}[body['level']]
                value = self.state
            elif path == 'dog/action':
                self.submissions += 1
                self.state['dog'].update(phase='moving', actions_enabled=False)
                self.state['dog']['action'] = dict(
                    id='action-{}'.format(self.submissions), name=body['name'],
                    speed=(body.get('speed', {'low': .5, 'medium': 1.3, 'high': 2.5}[
                        self.state['dog']['speed_level']])),
                    speed_level=(self.state['dog']['speed_level']
                                 if body['name'] in ('forward', 'backward') else None),
                    duration=body['duration'], phase='running',
                    reason=None, remaining_s=body['duration'])
                self.submitted.set()
                if self.lose_reply:
                    raise URLError('command reply was lost')
                value = self.state
            elif path == 'dog/action/sequence':
                self.submissions += 1
                actions = [dict(id='action-{}'.format(self.submissions + index), name=entry['name'],
                                speed=entry.get('speed', {'low': .5, 'medium': 1.3, 'high': 2.5}[dog['speed_level']]),
                                speed_level=dog['speed_level'] if entry['name'] in ('forward', 'backward') else None,
                                duration=entry['duration'],
                                phase='running' if index == 0 else 'queued', reason=None,
                                remaining_s=entry['duration'])
                           for index, entry in enumerate(body['actions'])]
                dog.update(phase='moving', actions_enabled=False, action=dict(actions[0]),
                           sequence=dict(id='sequence-{}'.format(self.submissions), phase='running',
                                         actions=actions, zeroed_at=None))
                self.submitted.set()
                if self.lose_reply:
                    raise URLError('command reply was lost')
                value = self.state
            else:
                raise AssertionError('Unexpected endpoint: ' + path)
            return Response(copy.deepcopy(value))


class ManagedClientTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = ManagedEndpoint()
        patcher = patch('lite3_dev_server.client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self):
        client = ManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                               poll_interval=.002, heartbeat_interval=.01)
        self.addCleanup(client.close)
        return client

    def assert_scoped_cleanup(self):
        for path, body, _ in self.endpoint.calls:
            if path in ('control/release', 'dog/stop', 'arm/stop'):
                self.assertIn(body, [{'lease': 'lease-{}'.format(n)}
                                     for n in range(1, self.endpoint.acquisitions + 1)])
            self.assertNotIn(path, ('control/reset', 'control/estop', 'arm/reconnect', 'dog/velocity'))

    def assert_renewal_stopped(self):
        workers = {worker for path, _, worker in self.endpoint.calls if path == 'control/heartbeat'}
        self.assertTrue(workers, 'test must exercise at least one background heartbeat')
        self.assertTrue(all(not worker.is_alive() for worker in workers))

    def start_run(self, client):
        outcome = []

        def run():
            try:
                outcome.append(client.run_sequence(
                    [DogAction('forward'), DogAction('backward')],
                    policy='completed_only', timeout=.5))
            except BaseException as error:
                outcome.append(error)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(client.cancel)
        return worker, outcome

    def test_set_speed_sequence_uses_confirmed_level_without_standing_for_setter(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        result = self.client().run_sequence(
            [sdk.SetSpeed('medium'), DogAction('forward'), sdk.SetSpeed(), DogAction('backward')],
            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([step.status['dog']['speed_level'] for step in result.results],
                         ['medium', 'medium', 'low', 'low'])
        self.assertEqual(self.endpoint.count('dog/stand-up-if-not'), 1)
        self.assertEqual(self.endpoint.bodies('dog/set-speed'), [
            {'lease': 'lease-1', 'seq': 1, 'level': 'medium'},
            {'lease': 'lease-1', 'seq': 4, 'level': 'low'}])
        self.assertEqual(self.endpoint.acquisitions, 1)
        self.assertTrue(all('speed' not in action for body in self.endpoint.bodies('dog/action/sequence')
                            for action in body['actions']))

    def test_set_speed_changed_before_batch_faults_before_any_motion(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        original = self.endpoint.open
        def changed(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/status') and self.endpoint.count('dog/set-speed'):
                state = json.loads(reply.getvalue())
                state['dog']['speed_level'] = 'high'
                reply.close()
                return Response(state)
            return reply
        self.endpoint.open = changed
        result = self.client().run_sequence([sdk.SetSpeed('medium'), DogAction('forward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'fault', result)
        self.assertIn('speed level conflict', result.reason.lower())
        self.assertEqual(self.endpoint.count('dog/action'), 0)
        self.assertEqual(self.endpoint.count('dog/stand-up-if-not'), 0)
        self.assertEqual(self.endpoint.count('control/release'), 1)

    def test_speed_change_during_preparation_faults_before_submission(self):
        original = self.endpoint.open
        def changed(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/dog/stand-up-if-not'):
                self.endpoint.state['dog']['speed_level'] = 'low'
            return reply
        self.endpoint.open = changed
        result = self.client().run_sequence([sdk.SetSpeed('high'), DogAction('forward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'fault', result)
        self.assertIn('speed level conflict', result.reason.lower())
        self.assertEqual(self.endpoint.count('dog/action'), 0)

    def test_protocol_one_or_missing_gear_mapping_never_acquires(self):
        original = self.endpoint.open
        for invalid in ('protocol', 'capability'):
            self.endpoint.calls.clear()
            def old_server(request, timeout):
                reply = original(request, timeout)
                state = json.loads(reply.getvalue())
                reply.close()
                if invalid == 'capability':
                    del state['dog']['capabilities']['speed_levels']
                return Response(state, ('1',) if invalid == 'protocol' else ('2',))
            self.endpoint.open = old_server
            result = self.client().setSpeed('medium')
            self.assertEqual(result.phase, 'unknown', result)
            self.assertEqual(self.endpoint.count('control/acquire'), 0)

    def test_set_speed_mismatched_ack_stops_sequence(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        original = self.endpoint.open
        def stale(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/dog/set-speed'):
                state = json.loads(reply.getvalue())
                state['dog']['speed_level'] = 'low'
                reply.close()
                return Response(state)
            return reply
        self.endpoint.open = stale
        result = self.client().run_sequence([sdk.SetSpeed('medium'), DogAction('forward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'unknown', result)
        self.assertIn('acknowledge', result.reason)
        self.assertEqual(self.endpoint.count('dog/action'), 0)

    def test_set_speed_requires_capability_before_acquiring(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        del self.endpoint.state['dog']['capabilities']
        result = self.client().setSpeed('high')
        self.assertEqual(result.phase, 'fault', result)
        self.assertEqual(self.endpoint.count('control/acquire'), 0)

    def test_speed_arguments_fail_offline(self):
        self.assertTrue(hasattr(sdk, 'SetSpeed'), 'SetSpeed action is required')
        for action in [sdk.SetSpeed(.5), sdk.SetSpeed('HIGH'), DogAction('forward', speed=.1)]:
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.client().run(action)
        self.assertEqual(self.endpoint.calls, [])

    def test_lost_command_reply_never_replays_and_releases_saved_token(self):
        self.endpoint.lose_reply = True
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=.3)
        self.assertEqual(result.phase, 'unknown')
        self.assertEqual(len(result.results), 1)
        self.assertEqual(self.endpoint.count('dog/action/sequence'), 1)
        self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        self.assert_scoped_cleanup()

    def test_cancelled_and_fault_results_stop_sequence(self):
        for phase in ('cancelled', 'fault'):
            with self.subTest(phase=phase):
                self.endpoint.state = control_status()
                self.endpoint.calls.clear()
                self.endpoint.terminal_phase = phase
                result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                                    policy='completed_only', timeout=.2)
                self.assertEqual(result.phase, phase)
                self.assertEqual(len(result.results), 1)
                self.assertEqual(self.endpoint.count('dog/action/sequence'), 1)
                self.assertTrue(result.results[0].reason)

    def test_cancel_signals_running_sequence_and_joins_renewal_worker(self):
        self.endpoint.complete = False
        client = self.client()
        worker, outcome = self.start_run(client)
        self.assertTrue(self.endpoint.submitted.wait(.3))
        self.assertTrue(self.endpoint.heartbeat_seen.wait(.3))
        client.cancel()
        worker.join(.5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome[0].phase, 'cancelled')
        self.assertEqual(len(outcome[0].results), 1)
        self.assertEqual(self.endpoint.count('dog/action/sequence'), 1)
        self.assert_renewal_stopped()
        self.assert_scoped_cleanup()

    def test_sequence_does_not_report_success_after_late_heartbeat_failure(self):
        heartbeat_started = threading.Event()
        allow_failure = threading.Event()
        heartbeat_failed = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            path = request.full_url.split('/api/', 1)[1]
            if path == 'control/heartbeat':
                heartbeat_started.set()
                if not allow_failure.wait(.5):
                    raise AssertionError('test did not unblock the heartbeat')
                heartbeat_failed.set()
                raise URLError('late heartbeat failure')
            if path == 'status' and self.endpoint.submitted.is_set():
                if not heartbeat_started.wait(.5):
                    raise AssertionError('test did not start the heartbeat')
                reply = original(request, timeout)
                state = json.loads(reply.getvalue())
                if state['dog'].get('sequence', {}).get('phase') == 'completed':
                    allow_failure.set()
                    if not heartbeat_failed.wait(.5):
                        raise AssertionError('heartbeat failure did not occur')
                return reply
            return original(request, timeout)

        self.endpoint.open = open
        self.addCleanup(allow_failure.set)
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'unknown')
        self.assertIn('heartbeat', result.reason.lower())
        self.assertIsNone(self.endpoint.lease)

    def test_sequence_cancellation_preserves_phase_when_release_reply_fails(self):
        self.endpoint.complete = False
        original = self.endpoint.open

        def open(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                raise URLError('release unavailable')
            return original(request, timeout)

        self.endpoint.open = open
        client = self.client()
        worker, outcomes = self.start_run(client)
        self.assertTrue(self.endpoint.submitted.wait(.3))
        client.cancel()
        worker.join(.5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0].phase, 'cancelled')
        self.assertIn('release unavailable', outcomes[0].results[-1].cleanup_error)

    def test_superseded_batch_evidence_never_publishes_foreign_action_ids(self):
        self.endpoint.complete = False
        original = self.endpoint.open

        def open(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/status') and self.endpoint.submitted.is_set():
                state = json.loads(reply.getvalue())
                sequence = state['dog']['sequence']
                sequence.update(id='foreign-sequence', phase='completed', zeroed_at=time.monotonic())
                for index, action in enumerate(sequence['actions']):
                    action.update(id='foreign-{}'.format(index), phase='completed', remaining_s=0)
                state['dog'].update(action=dict(sequence['actions'][-1]), phase='ready')
                return Response(state)
            return reply

        self.endpoint.open = open
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'unknown')
        self.assertEqual(len(result.results), 1)
        self.assertEqual(result.results[0].phase, 'unknown')
        self.assertEqual(result.results[0].action_id, 'action-1')

    def test_stop_wait_rejects_a_superseding_sequence(self):
        original = self.endpoint.open
        released = threading.Event()

        def open(request, timeout):
            reply = original(request, timeout)
            path = request.full_url.split('/api/', 1)[1]
            if path == 'control/release':
                state = json.loads(reply.getvalue())
                state['dog'].update(phase='stopping', stop_revision='first-stop')
                released.set()
                return Response(state)
            if path == 'status' and released.is_set():
                state = json.loads(reply.getvalue())
                state['dog']['sequence']['id'] = 'foreign-sequence'
                state['dog']['stop_revision'] = 'foreign-stop'
                return Response(state)
            return reply

        self.endpoint.open = open
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'unknown')
        self.assertNotEqual(result.results[-1].status['dog']['sequence']['id'], 'foreign-sequence')

    def test_stop_wait_rejects_changed_action_ids_under_the_same_sequence(self):
        original = self.endpoint.open
        released = threading.Event()

        def open(request, timeout):
            reply = original(request, timeout)
            path = request.full_url.split('/api/', 1)[1]
            if path == 'control/release':
                state = json.loads(reply.getvalue())
                state['dog'].update(phase='stopping', stop_revision='first-stop')
                released.set()
                return Response(state)
            if path == 'status' and released.is_set():
                state = json.loads(reply.getvalue())
                state['dog']['sequence']['actions'][-1]['id'] = 'foreign-action'
                state['dog']['stop_revision'] = 'first-stop'
                return Response(state)
            return reply

        self.endpoint.open = open
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=1)
        self.assertEqual(result.phase, 'unknown')
        self.assertNotEqual(result.results[-1].status['dog']['sequence']['actions'][-1]['id'], 'foreign-action')

    def stop_endpoint(self, error=None):
        """Expose the server's completed action while its stop writer is active."""
        stopping = threading.Event()
        stopped = threading.Event()
        original = self.endpoint.open

        def open(request, timeout):
            reply = original(request, timeout)
            if request.full_url.endswith('/api/status'):
                state = json.loads(reply.getvalue())
                action = state['dog']['action']
                if action and action['phase'] == 'completed':
                    stopping.set()
                    state['dog']['phase'] = 'disarmed' if stopped.is_set() else 'stopping'
                    if stopped.is_set() and error:
                        state['dog'].update(phase='error', error=error)
                    reply.close()
                    return Response(state)
            return reply

        self.endpoint.open = open
        return stopping, stopped

    def test_completed_dog_waits_for_stop_recovery(self):
        stopping, stopped = self.stop_endpoint()
        client = self.client()
        outcomes = []
        worker = threading.Thread(target=lambda: outcomes.append(client.run(DogAction('forward'), timeout=1)))
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(client.cancel)
        self.assertTrue(stopping.wait(.3))
        worker.join(.03)
        self.assertTrue(worker.is_alive(), 'completed action returned during stop recovery')
        stopped.set()
        worker.join(.5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0].phase, 'completed')
        self.assertEqual(outcomes[0].status['dog']['phase'], 'disarmed')

    def test_stop_recovery_uses_execution_deadline(self):
        self.stop_endpoint()
        result = self.client().run(DogAction('forward'), timeout=.05)
        self.assertEqual(result.phase, 'timed_out')
        self.assertEqual(result.status['dog']['phase'], 'stopping')
        self.assertEqual(self.endpoint.count('control/release'), 0)

    def test_stop_failure_cannot_report_completed(self):
        _, stopped = self.stop_endpoint(error='Dog UDP send failed')
        stopped.set()
        result = self.client().run(DogAction('forward'), timeout=.2)
        self.assertEqual(result.phase, 'fault')
        self.assertIn('Dog UDP send failed', result.reason)


if __name__ == '__main__':
    unittest.main()
