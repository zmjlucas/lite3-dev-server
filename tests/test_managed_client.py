"""Managed execution contracts at the validated HTTP boundary; no robot I/O."""
import copy
import asyncio
import io
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from lite3_dev_server import DogAction, ManagedClient
from tests.test_dev_client import Response, arm_operation, control_status, protocol_headers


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
            elif path == 'arm/state':
                value = {'observed': True, 'position_deg': {'b': 1, 's': 2, 'e': 3, 'w': 4},
                         'gripper_position_deg': None, 'motion_enabled': True, 'reason': None,
                         'sample_monotonic': 123.4}
            elif path == 'arm/operation':
                if body != {'id': 'operation-1'}:
                    raise self.error(path, 404, 'Unknown arm operation')
                value = arm_operation()
            elif path == 'dog/action/status':
                if body != {'id': 'action-1'}:
                    raise self.error(path, 404, 'Unknown dog action')
                value = dict(id='action-1', name='forward', speed=1.3, speed_level='medium',
                             duration=1., phase='completed', reason=None, remaining_s=0.)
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

    def test_awaitable_observation_reads_state_and_operations_without_control(self):
        client = self.client()
        self.endpoint.state['dog']['speed_level'] = 'medium'

        async def observe():
            state = await client.get_status()
            dog = await client.get_dog_status()
            speed = await client.get_speed()
            arm = await client.get_arm_status()
            sample = await client.get_arm_state()
            dog_action = await client.get_dog_action_status('action-1')
            operation = await client.get_arm_operation('operation-1')
            return state, dog, speed, arm, sample, dog_action, operation

        state, dog, speed, arm, sample, dog_action, operation = asyncio.run(observe())
        self.assertEqual((state['dog']['speed_level'], dog['speed_level'], speed),
                         ('medium', 'medium', 'medium'))
        self.assertEqual(arm['position_deg']['e'], 0)
        self.assertTrue(sample['observed'])
        self.assertEqual(sample['position_deg']['e'], 3)
        self.assertIsNone(sample['gripper_position_deg'])
        self.assertEqual(dog_action['id'], 'action-1')
        self.assertEqual(operation['operation_id'], 'operation-1')
        self.assertEqual(self.endpoint.acquisitions, 0)
        self.assertEqual(self.endpoint.bodies('arm/state'), [{}])
        self.assertEqual(self.endpoint.bodies('dog/action/status'), [{'id': 'action-1'}])
        self.assertEqual(self.endpoint.bodies('arm/operation'), [{'id': 'operation-1'}])

        client.close()
        with self.assertRaises(RuntimeError):
            asyncio.run(client.get_speed())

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


    def test_lost_command_reply_never_replays_and_releases_saved_token(self):
        self.endpoint.lose_reply = True
        result = self.client().run_sequence([DogAction('forward'), DogAction('backward')],
                                            policy='completed_only', timeout=.3)
        self.assertEqual(result.phase, 'unknown')
        self.assertEqual(len(result.results), 1)
        self.assertEqual(self.endpoint.count('dog/action/sequence'), 1)
        self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        self.assert_scoped_cleanup()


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


    def test_stop_failure_cannot_report_completed(self):
        _, stopped = self.stop_endpoint(error='Dog UDP send failed')
        stopped.set()
        result = self.client().run(DogAction('forward'), timeout=.2)
        self.assertEqual(result.phase, 'fault')
        self.assertIn('Dog UDP send failed', result.reason)


if __name__ == '__main__':
    unittest.main()
