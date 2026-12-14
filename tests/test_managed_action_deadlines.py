"""Managed action budgets, acknowledgement, and recovery at the HTTP boundary."""
import asyncio
from itertools import product
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import lite3.sdk as sdk
from tests.test_dev_client import HttpResponse
from tests.test_managed_client import ManagedEndpoint


URL = 'http://127.0.0.1:8080'


class ArmEndpoint(ManagedEndpoint):
    def __init__(self, clock, *, slow_start=False, lose_ack=False):
        super().__init__()
        self.state['arm']['capabilities'] = dict(joints=['b'], asynchronous=True,
                                                stop_verified=False, gripper_feedback=True, adaptive_elasticity_supported=True)
        self.clock = clock
        self.slow_start = slow_start
        self.lose_ack = lose_ack
        self.observed = []
        self.position = dict(b=2., s=0., e=0., w=0., h=0.)

    def open(self, request, timeout):
        path = request.full_url.split('/api/')[1]
        if path == 'arm/action':
            body = json.loads(request.data)
            self.op = dict(operation_id='target-1', kind='hardware_targets',
                           phase='preflight', reason=None, interpolation=None, requested_targets={'b': 2.},
                           acceleration_deg_s2=10., target_position_deg=None, commanded_position_deg=None,
                           tolerance_deg=body['tolerance'], observed_position_deg=None, observed_moving=None,
                           writes=0, hold_status='not_needed', stop_verified=False, action_started=False,
                           timeout_s=body['timeout'])
            self.state['arm']['hardware_operation'] = self.op
            if self.lose_ack:
                self.clock[0] += 3
                raise URLError('reply lost')
            return HttpResponse(self.state)
        if path == 'arm/operation':
            self.observed.append(self.clock[0])
            if not self.slow_start and self.clock[0] >= .02:
                self.op.update(phase='moving', action_started=True, target_position_deg=self.position,
                               observed_position_deg=self.position, observed_moving=True)
                if self.clock[0] >= 1.:
                    self.heartbeat_seen.wait(.2)
                    self.op.update(phase='completed')
            return HttpResponse(self.op)
        if path == 'control/release' and hasattr(self, 'op') and self.op['phase'] not in ('completed', 'failed'):
            self.op.update(phase='cancelled', reason='lease released')
        return super().open(request, timeout)


class ManagedDeadlineTests(unittest.TestCase):
    def check_cleanup(self, operation, failure):
        if failure is None:
            return operation()
        with self.assertRaisesRegex(sdk.CleanupError, failure) as caught:
            operation()
        return caught.exception.result

    def test_stalls_have_independent_budgets_on_both_clients(self):
        actions = [sdk.Stall(.002, timeout=.002), sdk.Stall(.01, timeout=.002), sdk.Stall(.002, timeout=.002)]
        async def run():
            client = sdk.AsyncManagedClient(URL, startup_hook=None)
            try:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    await client.run_sequence(actions)
                return caught.exception.result
            finally:
                await client.aclose()
        client = sdk.ManagedClient(URL, startup_hook=None)
        try:
            with self.assertRaises(sdk.ExecutionError) as caught:
                client.run_sequence(actions)
            sync = caught.exception.result
        finally:
            client.close()
        for result in (sync, asyncio.run(run())):
            self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
            self.assertEqual([step.phase for step in result.results], ['completed', 'timed_out'])
            self.assertEqual(result.trace[1].reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
            self.assertIsNone(result.trace[2])

    def test_batch_conflict_retries_only_status_and_requires_matching_terminal_evidence(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        cases = ('matched', 'missing', 'batch', 'order', 'cancelled', 'exhausted', 'deadline')
        for asynchronous, evidence in product((False, True), cases):
            with self.subTest(asynchronous=asynchronous, evidence=evidence):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                conflict = threading.Event()
                polls = []
                attempts = []
                offset = [0.]
                actions = [sdk.DogAction('forward', timeout=.2), sdk.DogAction('backward', timeout=.3),
                           sdk.DogAction('forward', timeout=.4)]

                def peer(request, timeout):
                    path = request.full_url.split('/api/')[1]
                    if path == 'control/heartbeat' and endpoint.submitted.is_set() and endpoint.acquisitions == 1:
                        conflict.set()
                        raise endpoint.error(path, 409, 'Timed-out batch revoked its lease')
                    response = original(request, timeout)
                    if path == 'dog/action/sequence' and endpoint.acquisitions == 1:
                        self.assertTrue(conflict.wait(.3))
                    if path == 'status' and endpoint.acquisitions == 1 and endpoint.submitted.is_set():
                        attempts.append(timeout)
                        if len(attempts) == 1:
                            if evidence == 'deadline':
                                offset[0] += .3
                            endpoint.terminal_phase = 'cancelled' if evidence == 'cancelled' else 'timed_out'
                            raise URLError('first status lost')
                        state = json.loads(response.read())
                        batch = state['dog']['sequence']
                        if evidence == 'missing':
                            state['dog']['sequence'] = None
                        elif evidence == 'batch':
                            batch['id'] = 'other'
                        elif evidence == 'order':
                            first, last = batch['actions'][0], batch['actions'][2]
                            first['id'], last['id'] = last['id'], first['id']
                        phase = 'stopping' if len(polls) < 2 else 'disarmed'
                        state['dog']['phase'] = phase
                        polls.append(phase)
                        return HttpResponse(state)
                    return response

                endpoint.open = peer
                options = dict(startup_hook=None, heartbeat_interval=.002, poll_interval=.001,
                               read_retries=0 if evidence == 'exhausted' else 1, cleanup_timeout=.2)

                async def run():
                    async with sdk.AsyncManagedClient(URL, **options) as client:
                        return await client.run_sequence(actions)

                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                        patch('lite3.sdk.managed._managed.time') as timing:
                    timing.monotonic.side_effect = lambda: time.monotonic() + offset[0]
                    if asynchronous:
                        result = asyncio.run(run())
                    else:
                        with sdk.ManagedClient(URL, **options) as client:
                            result = client.run_sequence(actions)
                self.assertTrue(conflict.is_set())
                batches = endpoint.bodies('dog/action/sequence')
                self.assertIsNone(result.trace[-1])
                self.assertEqual(endpoint.acquisitions, 1)
                self.assertEqual(len(batches), 1)
                if evidence in ('matched', 'cancelled'):
                    interrupted = evidence == 'cancelled'
                    status = sdk.SequenceStatus.INTERRUPTED if interrupted else sdk.SequenceStatus.TIMED_OUT
                    self.assertEqual(result.status, status, result)
                    self.assertEqual([step.phase for step in result.results],
                                     ['completed', 'cancelled' if interrupted else 'timed_out'])
                    self.assertEqual([step.action_id for step in result.results], ['action-1', 'action-2'])
                    self.assertEqual(polls[:3], ['stopping', 'stopping', 'disarmed'])
                    self.assertEqual([item['timeout'] for item in batches[0]['actions']], [.2, .3, .4])
                    self.assertEqual(endpoint.bodies('control/release'), [])
                else:
                    self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE)
                    self.assertEqual(len(attempts), 1 if evidence in ('exhausted', 'deadline') else 2)

    def test_preparation_expiry_stops_before_dispatch_in_both_modes(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        actions = [sdk.DogAction('forward'), sdk.Stall(.001)]
        for strict in (True, False):
            sdk.set_default_strict(strict)
            endpoint = ManagedEndpoint()
            endpoint.state['lease_active'] = True
            endpoint.lease = 'other'
            with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                with sdk.ManagedClient(URL, startup_hook=None, lease_policy='wait', preparation_timeout=.01,
                                       cleanup_timeout=.1, poll_interval=.002) as client:
                    if strict:
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            client.run_sequence(actions)
                        result = caught.exception.result
                    else:
                        result = client.run_sequence(actions)
            self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
            self.assertEqual(result.reason_code, sdk.ReasonCode.PREPARATION_TIMEOUT)
            self.assertEqual(result.trace[0].phase, 'timed_out')
            self.assertIsNone(result.trace[0].action_id)
            self.assertIn('preparation', result.trace[0].reason.lower())
            self.assertIsNone(result.trace[1])
            self.assertEqual(endpoint.submissions, 0)

    def test_cleanup_timeout_preserves_step_and_blocks_continuation(self):
        clock = [0.]
        endpoint = ArmEndpoint(clock, slow_start=True)
        original = endpoint.open

        def slow_release(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/control/release'):
                clock[0] += .5
            elif request.full_url.endswith('/arm/operation'):
                clock[0] += .05
            return response

        endpoint.open = slow_release
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
             patch('lite3.sdk.managed._managed.time') as timing:
            timing.monotonic.side_effect = lambda: clock[0]
            with sdk.ManagedClient(URL, startup_hook=None, preparation_timeout=.025, cleanup_timeout=.1,
                                   poll_interval=.001) as client:
                steps = [sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))), sdk.Stall(.001)]
                result = self.check_cleanup(lambda: client.run_sequence(steps), 'cleanup timeout')
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
        self.assertEqual(result.trace[0].action_id, 'target-1')
        self.assertEqual(result.trace[0].phase, 'timed_out')
        self.assertIsNone(result.trace[1])

    def test_release_conflict_at_cleanup_deadline_blocks_next_step(self):
        clock = [0.]
        endpoint = ArmEndpoint(clock, slow_start=True)
        original = endpoint.open

        def conflict(request, timeout):
            if request.full_url.endswith('/control/release'):
                clock[0] += .3
                raise endpoint.error('control/release', 409, 'lease conflict')
            response = original(request, timeout)
            if request.full_url.endswith('/arm/operation'):
                clock[0] += .1
            return response

        endpoint.open = conflict
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
             patch('lite3.sdk.managed._managed.time') as timing:
            timing.monotonic.side_effect = lambda: time.monotonic() + clock[0]
            with sdk.ManagedClient(URL, startup_hook=None, preparation_timeout=.05, cleanup_timeout=.1,
                                   poll_interval=.001) as client:
                steps = [sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))), sdk.Stall(.001)]
                result = self.check_cleanup(lambda: client.run_sequence(steps), 'lease conflict')
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT)
        self.assertEqual(result.trace[0].operation.phase, 'preflight')
        self.assertEqual(result.trace[0].action_id, 'target-1')
        self.assertIsNone(result.trace[1])

    def test_single_arm_step_waits_for_stop_and_preserves_terminal_evidence(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        for phase in ('completed', 'failed'):
            for dog_stops in (False, True):
                with self.subTest(phase=phase, dog_stops=dog_stops):
                    endpoint = ArmEndpoint([0.])
                    original = endpoint.open
                    stop_polls = []

                    def peer(request, timeout):
                        path = request.full_url.split('/api/')[1]
                        response = original(request, timeout)
                        if path == 'arm/action':
                            endpoint.op.update(phase=phase, action_started=True, target_position_deg=endpoint.position,
                                               writes=1, commanded_position_deg=endpoint.position,
                                               observed_position_deg=dict(endpoint.position, b=2. if phase == 'completed' else 30.),
                                               observed_moving=False, reason='outside tolerance' if phase == 'failed' else None)
                            if phase == 'failed':
                                endpoint.op['reason_code'] = 'target_outside_tolerance'
                            return HttpResponse(endpoint.state)
                        if path == 'control/release' or (path == 'status' and endpoint.acquisitions and not endpoint.lease):
                            if path == 'status':
                                stop_polls.append(path)
                            state = json.loads(response.read())
                            state['dog']['phase'] = 'disarmed' if dog_stops and stop_polls else 'stopping'
                            return HttpResponse(state)
                        return response

                    endpoint.open = peer
                    with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                        with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.02, poll_interval=.001) as client:
                            steps = [sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2)))]
                            result = self.check_cleanup(lambda: client.run_sequence(steps),
                                                        None if dog_stops else 'cleanup timeout')
                    self.assertTrue(stop_polls)
                    self.assertEqual(result.trace[0].operation.phase, phase)
                    self.assertEqual(result.trace[0].phase, phase)
                    if phase == 'failed':
                        self.assertEqual(result.trace[0].reason_code, sdk.ReasonCode.TARGET_OUTSIDE_TOLERANCE)
                    self.assertEqual(result.status, sdk.SequenceStatus.FINISHED if dog_stops else sdk.SequenceStatus.TIMED_OUT)

    def test_cancelled_arm_waits_for_required_stop_recovery(self):
        cases = [('disarmed', False), ('delayed', False), ('delayed', True), ('stuck', False), ('lost', False)]
        for (stop, delayed_arm), sequence in product(cases, (False, True)):
            with self.subTest(stop=stop, delayed_arm=delayed_arm, sequence=sequence):
                endpoint = ArmEndpoint([0.], slow_start=True)
                original = endpoint.open
                released = []
                stop_polls = []

                def cancel_after_ack(request, timeout):
                    path = request.full_url.split('/api/')[1]
                    if path == 'arm/operation':
                        if released:
                            endpoint.op.update(phase='cancelled', reason='lease released')
                        else:
                            client.cancel()
                    response = original(request, timeout)
                    if path == 'control/release':
                        released.append(path)
                        if delayed_arm:
                            endpoint.op.update(phase='stopping')
                        state = json.loads(response.read())
                        state['arm']['hardware_operation'] = endpoint.op
                        state['dog']['phase'] = 'disarmed' if stop == 'disarmed' else 'stopping'
                        return HttpResponse(state)
                    if path == 'status' and released:
                        stop_polls.append(path)
                        if stop == 'lost':
                            raise URLError('stop status unavailable')
                        if stop == 'stuck':
                            state = json.loads(response.read())
                            state['dog']['phase'] = 'stopping'
                            return HttpResponse(state)
                    return response

                endpoint.open = cancel_after_ack
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.03, poll_interval=.001) as client:
                        action = sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2)))
                        failure = {'stuck': 'cleanup timeout', 'lost': 'stop status unavailable'}.get(stop)
                        if sequence:
                            outcome = self.check_cleanup(lambda: client.run_sequence([action]), failure)
                            self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                            result = outcome.trace[0]
                        else:
                            result = self.check_cleanup(lambda: client.run(action), failure)
                self.assertEqual(result.phase, 'cancelled', result)
                self.assertIn('cancelled', result.reason)
                self.assertEqual(result.action_id, 'target-1')
                self.assertEqual(result.operation.operation_id, result.action_id)
                self.assertEqual(result.operation.phase, 'cancelled')
                self.assertEqual(bool(stop_polls), stop != 'disarmed')
                if stop in ('disarmed', 'delayed'):
                    self.assertEqual(result.status.dog.phase, 'disarmed')

    def test_shared_interruption_observes_stop_and_retains_the_arm_trace(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        cases = list(product((False, True), (False, True), ('disarmed', 'stopping', 'lost')))
        cases.append((False, True, 'release_lost'))
        for prior_stall, lose_ack, stop in cases:
            with self.subTest(prior_stall=prior_stall, lose_ack=lose_ack, stop=stop):
                endpoint = ArmEndpoint([0.], slow_start=True, lose_ack=lose_ack)
                original = endpoint.open
                polls = []

                def peer(request, timeout):
                    path = request.full_url.split('/api/')[1]
                    if path == 'arm/operation':
                        client.cancel()
                    response = original(request, timeout)
                    if path == 'control/release':
                        if stop == 'release_lost':
                            endpoint.clock[0] += 1.
                            raise URLError('release unavailable')
                        state = json.loads(response.read())
                        state['dog']['phase'] = 'stopping'
                        return HttpResponse(state)
                    if path == 'status' and endpoint.acquisitions and endpoint.lease is None:
                        polls.append(path)
                        if stop == 'lost':
                            raise URLError('stop status unavailable')
                        state = json.loads(response.read())
                        state['dog']['phase'] = stop
                        return HttpResponse(state)
                    return response

                endpoint.open = peer
                steps = [sdk.Stall(.001)] if prior_stall else []
                steps.extend([sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))), sdk.Stall(.001)])
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                     patch('lite3.sdk.managed._managed.time') as timing:
                    timing.monotonic.side_effect = lambda: time.monotonic() + endpoint.clock[0]
                    with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.02, poll_interval=.001) as client:
                        failure = {'lost': 'stop status unavailable', 'stopping': 'cleanup timeout',
                                   'release_lost': 'release unavailable'}.get(stop)
                        outcome = self.check_cleanup(lambda: client.run_sequence(steps), failure)
                self.assertEqual(bool(polls), stop != 'release_lost')
                self.assertIsNone(outcome.trace[-1])
                if prior_stall:
                    self.assertEqual(outcome.trace[0].phase, 'completed')
                    self.assertIsNone(outcome.trace[0].operation)
                arm = outcome.trace[-2]
                self.assertEqual(arm.reason, outcome.reason)
                if lose_ack:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INDETERMINATE)
                    self.assertEqual(arm.phase, 'unknown')
                    self.assertIn('reply lost', arm.reason)
                    self.assertIsNone(arm.action_id)
                    self.assertIsNone(arm.operation)
                else:
                    self.assertEqual(outcome.status, sdk.SequenceStatus.INTERRUPTED)
                    self.assertEqual(arm.phase, 'cancelled')
                    self.assertIn('cancelled', arm.reason)
                    self.assertEqual(arm.action_id, 'target-1')
                    self.assertEqual(arm.operation.operation_id, arm.action_id)
                    self.assertEqual(arm.operation.phase, 'cancelled')

    def test_shared_cancel_reconciles_conflicting_release(self):
        for prior_stall, recovery in product((False, True), ('confirmed', 'arm_pending', 'dog_stuck', 'status_lost', 'superseded')):
            with self.subTest(prior_stall=prior_stall, recovery=recovery):
                endpoint = ArmEndpoint([0.], slow_start=True)
                original = endpoint.open
                conflicts = []
                status_polls = []

                def peer(request, timeout):
                    path = request.full_url.split('/api/')[1]
                    if path == 'control/release':
                        if not conflicts and recovery != 'arm_pending':
                            original(request, timeout)
                        if recovery == 'arm_pending':
                            endpoint.op.update(phase='moving', action_started=True, target_position_deg=endpoint.position,
                                               observed_position_deg=endpoint.position, observed_moving=True)
                        conflicts.append(path)
                        raise endpoint.error(path, 409, 'release conflict')
                    if path == 'arm/operation':
                        if not conflicts:
                            client.cancel()
                        elif recovery == 'superseded':
                            raise endpoint.error(path, 404, 'acknowledged arm unavailable')
                    response = original(request, timeout)
                    if path == 'status' and conflicts:
                        status_polls.append(path)
                        if recovery == 'status_lost':
                            raise URLError('stop status unavailable')
                        state = json.loads(response.read())
                        if recovery == 'superseded':
                            state['arm']['hardware_operation']['operation_id'] = 'another-arm'
                        if recovery == 'dog_stuck' or recovery == 'confirmed' and len(status_polls) == 1:
                            state['dog']['phase'] = 'stopping'
                        return HttpResponse(state)
                    return response

                endpoint.open = peer
                steps = [sdk.Stall(.001)] if prior_stall else []
                steps.extend([sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))), sdk.Stall(.001)])
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.025, poll_interval=.001) as client:
                        failure = None if recovery == 'confirmed' else 'release conflict'
                        result = self.check_cleanup(lambda: client.run_sequence(steps), failure)
                self.assertTrue(status_polls)
                self.assertEqual(result.status, sdk.SequenceStatus.INTERRUPTED)
                self.assertIsNone(result.trace[-1])
                if prior_stall:
                    self.assertEqual(result.trace[0].phase, 'completed')
                    self.assertIsNone(result.trace[0].operation)
                arm = result.trace[-2]
                self.assertEqual(arm.phase, 'cancelled')
                self.assertIn('cancelled', arm.reason)
                self.assertEqual(result.reason, arm.reason)
                self.assertEqual(arm.action_id, 'target-1')
                self.assertEqual(arm.operation.operation_id, arm.action_id)
                terminal = recovery in ('confirmed', 'dog_stuck')
                expected_phase = 'moving' if recovery == 'arm_pending' else 'preflight'
                self.assertEqual(arm.operation.phase, 'cancelled' if terminal else expected_phase)
                if recovery == 'confirmed':
                    self.assertEqual(arm.status.dog.phase, 'disarmed')
                    self.assertGreaterEqual(len(status_polls), 2)

    def test_gateway_timeout_after_dispatch_keeps_unknown_outcome(self):
        for count in (1, 2):
            with self.subTest(action_count=count):
                clock = [0.]
                endpoint = ArmEndpoint(clock)
                original = endpoint.open

                def lost_ack(request, timeout):
                    response = original(request, timeout)
                    if request.full_url.endswith('/arm/action'):
                        clock[0] += .2
                        raise endpoint.error('arm/action', 504, 'gateway timeout')
                    return response

                endpoint.open = lost_ack
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                     patch('lite3.sdk.managed._managed.time') as timing:
                    timing.monotonic.side_effect = lambda: time.monotonic() + clock[0]
                    with sdk.ManagedClient(URL, startup_hook=None, preparation_timeout=.15, poll_interval=.001) as client:
                        actions = [sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))), sdk.Stall(.001)]
                        with self.assertRaises(sdk.ExecutionError) as caught:
                            client.run_sequence(actions[:count])
                        result = caught.exception.result
                self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE)
                self.assertEqual(result.trace[0].phase, 'unknown')
                self.assertIsNone(result.trace[0].action_id)
                self.assertIn('gateway timeout', result.trace[0].reason)
                if count == 2:
                    self.assertIsNone(result.trace[1])
                self.assertIsNone(endpoint.lease)

    def test_single_step_preparation_timeout_waits_for_dog_stop(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        preparing = [False]
        def delayed(request, timeout):
            response = original(request, timeout)
            path = request.full_url.split('/api/')[1]
            if path == 'dog/stand-up-if-not':
                preparing[0] = True
            if path in ('status', 'dog/stand-up-if-not', 'control/release') and preparing[0]:
                state = json.loads(response.read())
                state['dog']['phase'] = 'preparing' if endpoint.lease else 'stopping'
                state['dog']['actions_enabled'] = False
                return HttpResponse(state)
            return response
        endpoint.open = delayed
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, startup_hook=None, preparation_timeout=.012, cleanup_timeout=.012,
                                   poll_interval=.001) as client:
                result = self.check_cleanup(lambda: client.run_sequence([sdk.DogAction('forward')]), 'cleanup timeout')
        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT, result)
        self.assertEqual(result.trace[0].phase, 'timed_out')
        self.assertIn('preparation', result.trace[0].reason.lower())
        self.assertIsNone(result.trace[0].action_id)

    def test_managed_cleanup_sets_absolute_transport_deadline(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        release_deadlines = []
        def capture(request, timeout):
            if request.full_url.endswith('/control/release'):
                release_deadlines.append(getattr(request, '_lite3_deadline', float('inf')) - time.monotonic())
            return original(request, timeout)
        endpoint.open = capture
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.1) as client:
                result = client.run(sdk.DogPosture('standUpIfNot'))
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(len(release_deadlines), 1)
        self.assertGreater(release_deadlines[0], 0)
        self.assertLessEqual(release_deadlines[0], .1)

    def test_holding_release_waits_for_stop_recovery_with_its_cleanup_budget(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        def stopping(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith(('/control/release', '/status')) and endpoint.acquisitions and endpoint.lease is None:
                status = json.loads(response.read())
                status['dog']['phase'] = 'stopping'
                return HttpResponse(status)
            return response
        endpoint.open = stopping
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, startup_hook=None, cleanup_timeout=.015, poll_interval=.001) as client:
                self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
                result = self.check_cleanup(lambda: client.run(sdk.SetHolding(False, timeout=1.)), 'cleanup timeout')
        self.assertEqual(result.phase, 'timed_out', result)

    def test_arm_preparation_and_final_feedback_have_separate_budgets(self):
        from lite3.sdk.managed._managed_execution import _Execution
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        for slow_start, lose_ack in ((False, False), (True, False), (False, True)):
            with self.subTest(slow_start=slow_start, lose_ack=lose_ack):
                clock = [0.]
                endpoint = ArmEndpoint(clock, slow_start=slow_start, lose_ack=lose_ack)
                def pause(execution, interval):
                    clock[0] += min(interval, max(0., execution.deadline - clock[0]))
                    execution.check()
                with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                     patch('lite3.sdk.managed._managed.time') as timing, patch.object(_Execution, 'pause', pause), \
                     patch('lite3.sdk.managed._managed_execution.get_default_completion_frequency', return_value=1.):
                    timing.monotonic.side_effect = lambda: clock[0]
                    with sdk.ManagedClient(URL, startup_hook=None, preparation_timeout=.15, cleanup_timeout=.5,
                                           heartbeat_interval=.002) as client:
                        result = client.run_sequence([sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2)), timeout=.1),
                                                      sdk.Stall(.001)])
                step = result.trace[0]
                if lose_ack:
                    self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE, result)
                    self.assertEqual(step.phase, 'unknown')
                    self.assertIsNone(step.action_id)
                    self.assertIsNone(result.trace[1])
                else:
                    self.assertEqual(step.phase, 'timed_out' if slow_start else 'completed')
                    self.assertEqual(step.action_id, 'target-1')
                    if slow_start:
                        self.assertEqual(result.status, sdk.SequenceStatus.TIMED_OUT, result)
                        self.assertIsNone(result.trace[1])
                        self.assertIn('preparation', step.reason.lower())
                        self.assertEqual(step.operation.phase, 'cancelled')
                    else:
                        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
                        self.assertEqual(result.trace[1].phase, 'completed')
                        self.assertTrue(endpoint.heartbeat_seen.is_set())
                        self.assertTrue(step.operation.observed_moving)
                        self.assertGreater(endpoint.observed[-1], .1)
                self.assertIsNone(endpoint.lease)
