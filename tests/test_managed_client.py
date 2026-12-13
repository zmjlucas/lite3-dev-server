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
import lite3.sdk as sdk
from lite3.sdk import DogAction, ManagedClient
from tests.test_dev_client import HttpResponse, arm_operation, control_status, protocol_headers


class ManagedEndpoint:
    """A tiny protocol peer with inspectable requests and explicit race gates."""

    def __init__(self):
        self.calls = []
        self.lock = threading.RLock()
        self.state = control_status()
        self.state['dog']['posture_action'] = None
        self.lease = None
        self.acquisitions = 0
        self.submissions = 0
        self.postures = 0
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
                value = {'observed': True, 'position_deg': {'b': 1, 's': 2, 'e': 3, 'w': 4, 'h': -44.3},
                         'moving': False, 'motion_enabled': True, 'reason': None,
                         'sample_monotonic': 123.4}
            elif path == 'arm/operation':
                if body != {'id': 'operation-1'}:
                    raise self.error(path, 404, 'Unknown arm operation')
                value = arm_operation()
            elif path == 'dog/action/status':
                if body != {'id': 'action-1'}:
                    raise self.error(path, 404, 'Unknown dog action')
                value = dict(id='action-1', name='forward', speed=.15,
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
                self.postures += 1
                self.state['dog']['phase'] = 'ready'
                self.state['dog']['actions_enabled'] = True
                self.state['dog']['posture_action'] = dict(
                    id='posture-{}'.format(self.postures), name='standUpIfNot',
                    phase='completed', reason=None)
                value = self.state
            elif path == 'dog/action':
                self.submissions += 1
                self.state['dog'].update(phase='moving', actions_enabled=False)
                self.state['dog']['action'] = dict(
                    id='action-{}'.format(self.submissions), name=body['name'],
                    speed=body['speed'],
                    duration=body['duration'], phase='running',
                    reason=None, remaining_s=body['duration'])
                self.submitted.set()
                if self.lose_reply:
                    raise URLError('command reply was lost')
                value = self.state
            elif path == 'dog/action/sequence':
                self.submissions += 1
                actions = [dict(id='action-{}'.format(self.submissions + index), name=entry['name'],
                                speed=entry['speed'],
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
            return HttpResponse(copy.deepcopy(value))


class ManagedClientTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = ManagedEndpoint()
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self):
        client = ManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                               poll_interval=.002, heartbeat_interval=.01, startup_hook=None)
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

    def test_cancel_holding_release_waits_for_inflight_cleanup(self):
        client = self.client()
        self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
        started, allow_release = threading.Event(), threading.Event()
        original = self.endpoint.open

        def delayed_release(request, timeout):
            if request.full_url.endswith('/api/control/release'):
                started.set()
                allow_release.wait(1)
            return original(request, timeout)

        self.endpoint.open = delayed_release
        results = []
        worker = threading.Thread(target=lambda: results.append(client.run(sdk.SetHolding(False))))
        timer = threading.Timer(.3, allow_release.set)
        worker.start()
        timer.start()
        try:
            self.assertTrue(started.wait(1))
            client.cancel()
            allow_release.set()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results[0].phase, 'cancelled', results[0])
            self.assertIsNone(self.endpoint.lease)
        finally:
            allow_release.set()
            worker.join(1)
            timer.cancel()
            timer.join()

    def start_run(self, client):
        outcome = []

        def run():
            try:
                outcome.append(client.run_sequence(
                    [DogAction('forward', timeout=.5), DogAction('backward', timeout=.5)]))
            except BaseException as error:
                outcome.append(error)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(client.cancel)
        return worker, outcome

    def test_sync_observation_reads_state_and_operations_without_control(self):
        client = self.client()

        state = client.get_status()
        dog = client.get_dog_status()
        arm = client.get_arm_status()
        sample = client.get_arm_state()
        dog_action = client.get_dog_action_status('action-1')
        operation = client.get_arm_operation('operation-1')
        self.assertEqual((state.dog.phase, dog.phase), ('disarmed', 'disarmed'))
        self.assertIsNone(arm.position_deg)
        self.assertTrue(sample.observed)
        self.assertEqual(sample.position_deg.elbow, 3)
        self.assertEqual(sample.position_deg.hand, -44.3)
        self.assertEqual(dog_action.id, 'action-1')
        self.assertEqual(dog_action.speed, .15)
        self.assertEqual(operation.operation_id, 'operation-1')
        self.assertEqual(self.endpoint.acquisitions, 0)
        self.assertEqual(self.endpoint.bodies('arm/state'), [{}])
        self.assertEqual(self.endpoint.bodies('dog/action/status'), [{'id': 'action-1'}])
        self.assertEqual(self.endpoint.bodies('arm/operation'), [{'id': 'operation-1'}])

        client.close()
        with self.assertRaises(RuntimeError):
            client.get_status()

    def test_close_waits_for_inflight_sync_observation(self):
        client = self.client()
        original_open = self.endpoint.open
        read_started = threading.Event()
        release_read = threading.Event()
        close_started = threading.Event()
        close_waiting = threading.Event()
        close_finished = threading.Event()
        observations = []
        condition_wait = client._managed._condition.wait

        def blocking_open(request, timeout):
            if request.full_url.endswith('/api/status'):
                read_started.set()
                if not release_read.wait(1):
                    raise AssertionError('observation was not released')
            return original_open(request, timeout)

        def close_client():
            close_started.set()
            client.close()
            close_finished.set()

        def observe_close_wait(timeout=None):
            close_waiting.set()
            return condition_wait(timeout)

        reader = threading.Thread(target=lambda: observations.append(client.get_status()), daemon=True)
        closer = threading.Thread(target=close_client, daemon=True)
        with patch.object(self.endpoint, 'open', side_effect=blocking_open), \
                patch.object(client._managed._condition, 'wait', side_effect=observe_close_wait):
            reader.start()
            try:
                self.assertTrue(read_started.wait(.25))
                closer.start()
                self.assertTrue(close_started.wait(.25))
                self.assertTrue(close_waiting.wait(.25))
                self.assertFalse(close_finished.wait(.02))
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    client.get_status()
            finally:
                release_read.set()
                reader.join(1)
                if closer.ident is not None:
                    closer.join(1)

        self.assertTrue(close_finished.is_set())
        self.assertEqual(observations[0].dog.phase, 'disarmed')
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            client.get_status()

    def test_sequence_sends_and_acknowledges_each_action_speed(self):
        client = self.client()
        result = client.run_sequence(
            [DogAction('forward', speed=.75, timeout=1), DogAction('backward', speed=.25, timeout=1),
             DogAction('turn_left', timeout=1), DogAction('forward', timeout=1)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results], ['completed'] * 4)
        self.assertEqual([step.action_id for step in result.results],
                         ['action-1', 'action-2', 'action-3', 'action-4'])
        self.assertEqual([action.speed for action in result.results[-1].status.dog.sequence.actions],
                         [.75, .25, .2, .1])
        self.assertEqual(self.endpoint.count('dog/stand-up-if-not'), 1)
        self.assertEqual(self.endpoint.acquisitions, 1)
        entries = self.endpoint.bodies('dog/action/sequence')[0]['actions']
        self.assertTrue(all(0 < entry['preparation_timeout'] <= 30. for entry in entries))
        self.assertTrue(all(entry['timeout'] == 1. for entry in entries))
        self.assertEqual([{k: entry[k] for k in ('name', 'speed', 'duration')} for entry in entries], [
            {'name': 'forward', 'speed': .75, 'duration': 1.},
            {'name': 'backward', 'speed': .25, 'duration': 1.},
            {'name': 'turn_left', 'speed': .2, 'duration': 1.},
            {'name': 'forward', 'speed': .1, 'duration': 1.},
        ])
        self._check_noncompleted_sequence_stops()

    def test_reserved_control_fails_before_a_managed_acquisition(self):
        self.endpoint.state['deployment_reserved'] = True
        with self.assertRaises(sdk.ExecutionError) as caught:
            self.client().run(DogAction('forward'))
        result = caught.exception.result
        self.assertEqual(result.phase, 'fault')
        self.assertTrue(result.status.deployment_reserved)
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])

    def test_busy_lease_fails_sequence_without_recording_an_action(self):
        self.endpoint.lease = 'another-controller'
        self.endpoint.state['lease_active'] = True
        with self.assertRaises(sdk.ExecutionError) as caught:
            self.client().run(DogAction('forward'))
        result = caught.exception.result
        self.assertEqual(result.phase, 'fault')
        self.assertTrue(result.status.lease_active)
        self.assertIsNone(result.action_id)
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        for count in (1, 2):
            for strict in (True, False):
                with self.subTest(count=count, strict=strict):
                    sdk.set_default_strict(strict)
                    actions = [DogAction('forward')] * count
                    if strict:
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            self.client().run_sequence(actions)
                        result = caught.exception.result
                    else:
                        result = self.client().run_sequence(actions)
                    self.assertEqual(result.status, sdk.SequenceStatus.FAILED, result)
                    self.assertEqual(result.trace, (None,) * count)
                    self.assertTrue(result.reason)
                    self.assertIsInstance(result.reason_code, sdk.ReasonCode)
        self.assertEqual(self.endpoint.submissions, 0)

    def test_mismatched_action_speed_acknowledgement_is_uncertain(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                path = '/api/dog/action/sequence' if sequence else '/api/dog/action'

                def wrong_speed(request, timeout):
                    reply = original(request, timeout)
                    if request.full_url.endswith(path):
                        state = json.load(reply)
                        if sequence:
                            state['dog']['sequence']['actions'][1]['speed'] = .9
                        else:
                            state['dog']['action']['speed'] = .9
                        return HttpResponse(state)
                    return reply

                endpoint.open = wrong_speed
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with ManagedClient('http://127.0.0.1:8080', poll_interval=.002, startup_hook=None) as client:
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            if sequence:
                                client.run_sequence([DogAction('forward', speed=.6), DogAction('backward', speed=.4)])
                            else:
                                client.run(DogAction('forward', speed=.6))
                result = caught.exception.result
                if sequence:
                    self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE)
                else:
                    self.assertEqual(result.phase, 'unknown')
                self.assertIn('acknowledge', result.reason)
                self.assertEqual(endpoint.bodies('control/release'), [{'lease': 'lease-1'}])

    def _check_noncompleted_sequence_stops(self):
        for phase in ('fault', 'cancelled', 'unknown', 'timed_out'):
            with self.subTest(phase=phase):
                endpoint = ManagedEndpoint()
                endpoint.terminal_phase = phase
                endpoint.lose_reply = phase == 'unknown'
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with ManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                                       poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as client:
                        timeout = .03 if phase == 'timed_out' else 1
                        actions = [DogAction('forward', timeout=timeout), DogAction('backward', speed=.8, timeout=timeout)]
                        if phase == 'cancelled':
                            outcome = client.run_sequence(actions)
                        else:
                            with self.assertRaises(sdk.ExecutionError) as caught:
                                client.run_sequence(actions)
                            outcome = caught.exception.result
                expected = {'fault': sdk.SequenceStatus.FAILED,
                            'cancelled': sdk.SequenceStatus.INTERRUPTED,
                            'unknown': sdk.SequenceStatus.INDETERMINATE,
                            'timed_out': sdk.SequenceStatus.TIMED_OUT}[phase]
                self.assertEqual(outcome.status, expected)
                self.assertEqual(len(outcome.results), 1)
                self.assertEqual(outcome.trace[0].phase, phase)
                self.assertIsNone(outcome.trace[1])
                self.assertEqual(endpoint.submissions, 1)


    def test_sequence_preserves_evidence_for_lost_reply_and_cleanup_failures(self):
        self.endpoint.lose_reply = True
        with self.assertRaises(sdk.ExecutionError) as caught:
            self.client().run_sequence([DogAction('forward', timeout=.3), DogAction('backward', timeout=.3)])
        result = caught.exception.result
        self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE)
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(len(result.results), 1)
        self.assertEqual(self.endpoint.count('dog/action/sequence'), 1)
        self.assertEqual(self.endpoint.bodies('control/release'), [{'lease': 'lease-1'}])
        self.assert_scoped_cleanup()

        self._check_sequence_cleanup_failures()
        self._check_single_cleanup_evidence()
        self._check_cancelled_stop_status()
        self._check_cancelled_release_failure()
        self._check_finalization_evidence()
        self._check_worker_start_failure()

    def _check_sequence_cleanup_failures(self):
        for lose_reply in (False, True):
            with self.subTest(lose_reply=lose_reply):
                endpoint = ManagedEndpoint()
                endpoint.lose_reply = lose_reply
                original = endpoint.open

                def fail_release(request, timeout):
                    if request.full_url.endswith('/api/control/release'):
                        raise URLError('cleanup reply was lost')
                    return original(request, timeout)

                endpoint.open = fail_release
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with ManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                                       poll_interval=.002, heartbeat_interval=.01, startup_hook=None) as client:
                        with self.assertRaisesRegex(sdk.CleanupError, 'cleanup reply was lost') as caught:
                            client.run_sequence([DogAction('forward', timeout=1), DogAction('backward', timeout=1)])
                outcome = caught.exception.result
                self.assertEqual(outcome.status, sdk.SequenceStatus.INDETERMINATE)
                if lose_reply:
                    self.assertIn('command reply was lost', outcome.reason)
                    self.assertEqual(endpoint.count('dog/action/sequence'), 1)
                else:
                    self.assertEqual([step.phase for step in outcome.results], ['completed', 'completed'])

    def _check_single_cleanup_evidence(self):
        for sequence in (False, True):
            with self.subTest(singleton_sequence=sequence):
                endpoint = ManagedEndpoint()
                original = endpoint.open

                def fail_release(request, timeout):
                    if request.full_url.endswith('/api/control/release'):
                        raise URLError('cleanup reply was lost')
                    return original(request, timeout)

                endpoint.open = fail_release
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with ManagedClient('http://127.0.0.1:8080', request_timeout=.05,
                                       poll_interval=.002, heartbeat_interval=.01, startup_hook=None) as client:
                        with self.assertRaisesRegex(sdk.CleanupError, 'cleanup reply was lost') as caught:
                            if sequence:
                                client.run_sequence([sdk.DogPosture('standUpIfNot')])
                            else:
                                client.run(sdk.DogPosture('standUpIfNot'))
                outcome = caught.exception.result
                if sequence:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INDETERMINATE)
                    self.assertEqual(outcome.results[-1].phase, 'completed')
                else:
                    self.assertEqual(outcome.phase, 'completed')
                    self.assertEqual(outcome.action_id, 'posture-1')

    def _check_cancelled_stop_status(self):
        for sequence in (False, True):
            with self.subTest(singleton_sequence=sequence, cancel_during_stop_status=True):
                self.endpoint.__dict__.pop('open', None)
                self.endpoint.__init__()
                stopping, _ = self.stop_endpoint()
                original = self.endpoint.open
                status_started = threading.Event()
                allow_status = threading.Event()

                def gated_stop_status(request, timeout):
                    if request.full_url.endswith('/api/status') and stopping.is_set():
                        status_started.set()
                        if not allow_status.wait(2):
                            raise AssertionError('stop status was not released')
                        raise URLError('stop status reply was lost')
                    return original(request, timeout)

                self.endpoint.open = gated_stop_status
                client = self.client()
                outcomes = []
                def run_during_stop():
                    try:
                        action = DogAction('forward', timeout=1)
                        if sequence:
                            client.run_sequence([action])
                        else:
                            client.run(action)
                    except sdk.CleanupError as error:
                        outcomes.append(error)
                worker = threading.Thread(target=run_during_stop)
                worker.start()
                try:
                    self.assertTrue(status_started.wait(1))
                    client.cancel()
                finally:
                    allow_status.set()
                    worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(len(outcomes), 1)
                self.assertIn('stop status reply was lost', str(outcomes[0]))
                outcome = outcomes[0].result
                if sequence:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                    self.assertEqual(outcome.results[-1].phase, 'completed')
                else:
                    self.assertEqual(outcome.phase, 'completed')

    def _check_cancelled_release_failure(self):
        for mode in ('run', 'singleton', 'sequence'):
            with self.subTest(mode=mode, cancel_during_failed_release=True):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                release_started = threading.Event()
                allow_release = threading.Event()

                def gated_release(request, timeout):
                    if request.full_url.endswith('/api/control/release'):
                        release_started.set()
                        if not allow_release.wait(2):
                            raise AssertionError('release was not unblocked')
                        raise URLError('release reply was lost')
                    return original(request, timeout)

                endpoint.open = gated_release
                outcomes = []
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with ManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                       poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as client:
                        def run_with_release_failure():
                            try:
                                if mode == 'run':
                                    client.run(sdk.DogPosture('standUpIfNot'))
                                else:
                                    actions = [sdk.DogPosture('standUpIfNot')] * (1 if mode == 'singleton' else 2)
                                    client.run_sequence(actions)
                            except sdk.CleanupError as error:
                                outcomes.append(error)

                        worker = threading.Thread(target=run_with_release_failure)
                        worker.start()
                        try:
                            self.assertTrue(release_started.wait(1))
                            client.cancel()
                        finally:
                            allow_release.set()
                            worker.join(2)
                        self.assertFalse(worker.is_alive())
                self.assertEqual(len(outcomes), 1)
                self.assertIn('release reply was lost', str(outcomes[0]))
                outcome = outcomes[0].result
                if mode == 'run':
                    self.assertEqual(outcome.phase, 'completed')
                else:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                    self.assertIn('cancel', outcome.reason.lower())
                    self.assertTrue(all(step.phase == 'completed' for step in outcome.results))

    def _check_finalization_evidence(self):
        from lite3.sdk.managed._managed import _Execution
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        for length, finalization in ((1, 'cancel'), (2, 'cancel'), (1, 'renewal'), (2, 'renewal')):
            with self.subTest(length=length, finalization=finalization):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                heartbeat_started = threading.Event()
                allow_heartbeat = threading.Event()
                joining = threading.Event()

                def gated(request, timeout):
                    if request.full_url.endswith('/api/control/heartbeat'):
                        heartbeat_started.set()
                        if not allow_heartbeat.wait(2):
                            raise AssertionError('heartbeat was not released')
                        if finalization == 'renewal' and length == 2:
                            raise endpoint.error('control/heartbeat', 409, 'renewal failed')
                    elif request.full_url.endswith(('/api/dog/action', '/api/dog/action/sequence')):
                        reply = original(request, timeout)
                        if not heartbeat_started.wait(2):
                            raise AssertionError('heartbeat did not start')
                        return reply
                    return original(request, timeout)

                endpoint.open = gated
                original_wait = _Execution.wait_for_renewal

                def observe_join(execution):
                    joining.set()
                    return original_wait(execution)

                outcomes = []
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                        patch.object(_Execution, 'wait_for_renewal', observe_join):
                    with ManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                                       poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as client:
                        actions = [DogAction('forward')] * length
                        worker = threading.Thread(target=lambda: outcomes.append(client.run_sequence(actions)))
                        worker.start()
                        try:
                            self.assertTrue(joining.wait(1))
                            if finalization == 'cancel':
                                client.cancel()
                        finally:
                            allow_heartbeat.set()
                            worker.join(2)
                        self.assertFalse(worker.is_alive())
                expected = (sdk.SequenceStatus.INTERRUPTED if finalization == 'cancel' else
                            sdk.SequenceStatus.FINISHED if length == 1 else sdk.SequenceStatus.INDETERMINATE)
                self.assertEqual(outcomes[0].status, expected)
                self.assertEqual([step.phase for step in outcomes[0].results], ['completed'] * length)

    def _check_worker_start_failure(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        original_start = threading.Thread.start
        heartbeat_started = threading.Event()
        allow_heartbeat = threading.Event()
        released = threading.Event()

        def gated_heartbeat(request, timeout):
            if request.full_url.endswith('/api/control/heartbeat'):
                heartbeat_started.set()
                if not allow_heartbeat.wait(2):
                    raise AssertionError('heartbeat was not released')
            reply = original(request, timeout)
            if request.full_url.endswith('/api/control/release'):
                released.set()
            return reply

        def fail_interrupt_start(thread):
            if thread.name == 'lite3-managed-interrupt':
                if not heartbeat_started.wait(1):
                    raise AssertionError('heartbeat did not start')
                raise RuntimeError('interrupt worker could not start')
            return original_start(thread)

        endpoint.open = gated_heartbeat
        errors = []
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch.object(threading.Thread, 'start', fail_interrupt_start):
            with ManagedClient('http://127.0.0.1:8080', request_timeout=.2,
                               poll_interval=.002, heartbeat_interval=.005, startup_hook=None) as client:
                def run_with_failed_worker():
                    try:
                        client.run(sdk.DogPosture('standUpIfNot'))
                    except BaseException as error:
                        errors.append(error)

                worker = threading.Thread(target=run_with_failed_worker, name='test-managed-runner')
                worker.start()
                try:
                    self.assertTrue(released.wait(1))
                    self.assertTrue(worker.is_alive())
                finally:
                    allow_heartbeat.set()
                    worker.join(2)
                self.assertFalse(worker.is_alive())
        self.assertEqual(str(errors[0]), 'interrupt worker could not start')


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
                    return HttpResponse(state)
            return reply

        self.endpoint.open = open
        return stopping, stopped


    def test_stop_failure_cannot_report_completed(self):
        _, stopped = self.stop_endpoint(error='Dog UDP send failed')
        stopped.set()
        with self.assertRaisesRegex(sdk.CleanupError, 'Dog UDP send failed') as caught:
            self.client().run(DogAction('forward', timeout=.2))
        self.assertEqual(caught.exception.result.phase, 'completed')

        self.endpoint.__dict__.pop('open', None)
        self.endpoint.__init__()
        stopping, stopped = self.stop_endpoint(error='Dog UDP send failed')
        original = self.endpoint.open

        def fail_after_stopping(request, timeout):
            reply = original(request, timeout)
            if stopping.is_set():
                stopped.set()
            return reply

        self.endpoint.open = fail_after_stopping
        with self.assertRaisesRegex(sdk.CleanupError, 'Dog UDP send failed') as caught:
            self.client().run(DogAction('forward', timeout=.2))
        result = caught.exception.result
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(result.status.dog.phase, 'error')
        self.assertEqual(result.status.dog.error, 'Dog UDP send failed')

        self.endpoint.__dict__.pop('open', None)
        self.endpoint.__init__()
        _, stopped = self.stop_endpoint(error='Dog UDP send failed')
        stopped.set()
        with self.assertRaisesRegex(sdk.CleanupError, 'Dog UDP send failed') as caught:
            self.client().run_sequence([DogAction('forward', timeout=.2)])
        sequence = caught.exception.result
        self.assertEqual(sequence.status, sdk.SequenceStatus.FAILED)
        self.assertEqual(sequence.results[-1].phase, 'completed')

        for sequence in (False, True):
            with self.subTest(singleton_sequence=sequence, lost_stop_status=True):
                self.endpoint.__dict__.pop('open', None)
                self.endpoint.__init__()
                stopping, _ = self.stop_endpoint()
                original = self.endpoint.open

                def lose_stop_status(request, timeout):
                    if request.full_url.endswith('/api/status') and stopping.is_set():
                        raise URLError('stop status reply was lost')
                    return original(request, timeout)

                self.endpoint.open = lose_stop_status
                client = self.client()
                with self.assertRaisesRegex(sdk.CleanupError, 'stop status reply was lost') as caught:
                    if sequence:
                        client.run_sequence([DogAction('forward', timeout=.2)])
                    else:
                        client.run(DogAction('forward', timeout=.2))
                outcome = caught.exception.result
                if sequence:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INDETERMINATE)
                    self.assertEqual(outcome.results[-1].phase, 'completed')
                else:
                    self.assertEqual(outcome.phase, 'completed')


if __name__ == '__main__':
    unittest.main()
