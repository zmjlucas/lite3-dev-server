"""Control-read retries and single-send command behavior."""
import asyncio
import io
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import lite3.sdk as sdk
from tests.test_dev_client import HttpResponse, protocol_headers
from tests.test_managed_action_deadlines import ArmEndpoint
from tests.test_managed_client import ManagedEndpoint


URL = 'http://127.0.0.1:8080'


class ReadRetryTests(unittest.TestCase):
    def test_control_read_routes_retry_transport_failures(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        attempts = {}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            attempts[path] = attempts.get(path, 0) + 1
            if attempts[path] == 1:
                raise URLError('transient read failure')
            if path == 'speaker/status':
                return HttpResponse({'enabled': True, 'age_s': 0.})
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            self.assertEqual(client.status().mode, 'hardware')
            self.assertTrue(client.arm_state().observed)
            self.assertEqual(client.arm_operation('operation-1').operation_id, 'operation-1')
            self.assertEqual(client.dog_action_status('action-1').id, 'action-1')
            self.assertTrue(client.speaker_status().enabled)
        self.assertEqual(set(attempts), {'status', 'arm/state', 'arm/operation', 'dog/action/status', 'speaker/status'})
        self.assertTrue(all(count == 2 for count in attempts.values()))

    def test_managed_arm_poll_recovers_from_one_timeout_without_resubmitting(self):
        for asynchronous in (False, True):
            with self.subTest(asynchronous=asynchronous):
                endpoint = ArmEndpoint([0.])
                original = endpoint.open
                attempts = {'action': 0, 'operation': 0}

                def peer(request, timeout):
                    path = request.full_url.split('/api/')[1]
                    if path == 'arm/action':
                        attempts['action'] += 1
                    if path == 'arm/operation':
                        attempts['operation'] += 1
                        endpoint.op.update(phase='completed', action_started=True,
                                           target_position_deg=endpoint.position,
                                           commanded_position_deg=endpoint.position,
                                           observed_position_deg=endpoint.position,
                                           observed_moving=False, writes=1)
                        if attempts['operation'] == 1:
                            time.sleep(timeout + .002)
                            raise TimeoutError('operation reply delayed')
                        return HttpResponse(endpoint.op)
                    return original(request, timeout)

                endpoint.open = peer
                action = sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2)), timeout=1)
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    if asynchronous:
                        async def run():
                            async with sdk.AsyncManagedClient(URL, request_timeout=.02,
                                                              poll_interval=.001, startup_hook=None) as client:
                                return await client.run(action)
                        result = asyncio.run(run())
                    else:
                        with sdk.ManagedClient(URL, request_timeout=.02,
                                               poll_interval=.001, startup_hook=None) as client:
                            result = client.run(action)
                self.assertEqual(result.phase, 'completed', result)
                self.assertEqual(attempts, {'action': 1, 'operation': 2})
                self.assertEqual(result.operation.writes, 1)

    def test_read_retry_count_is_configurable(self):
        for retries, failures, expected_attempts in ((0, 1, 1), (1, 1, 2), (2, 2, 3)):
            with self.subTest(retries=retries):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                attempts = []

                def peer(request, timeout):
                    if request.full_url.endswith('/api/status'):
                        attempts.append(1)
                        if len(attempts) <= failures:
                            raise URLError('transient read failure')
                    return original(request, timeout)

                endpoint.open = peer
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    client = sdk.DevClient(URL, read_retries=retries)
                    if retries == 0:
                        with self.assertRaises(sdk.DevClientError):
                            client.status()
                    else:
                        self.assertEqual(client.status().mode, 'hardware')
                self.assertEqual(len(attempts), expected_attempts)

    def test_managed_read_retries_can_be_disabled(self):
        for asynchronous in (False, True):
            with self.subTest(asynchronous=asynchronous):
                endpoint = ManagedEndpoint()
                original = endpoint.open
                attempts = []

                def peer(request, timeout):
                    if request.full_url.endswith('/api/arm/state'):
                        attempts.append(1)
                        raise URLError('arm feedback unavailable')
                    return original(request, timeout)

                endpoint.open = peer
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    if asynchronous:
                        async def read():
                            async with sdk.AsyncManagedClient(URL, read_retries=0, startup_hook=None) as client:
                                with self.assertRaises(sdk.DevClientError):
                                    await client.get_arm_state()
                        asyncio.run(read())
                    else:
                        with sdk.ManagedClient(URL, read_retries=0, startup_hook=None) as client:
                            with self.assertRaises(sdk.DevClientError):
                                client.get_arm_state()
                self.assertEqual(len(attempts), 1)

    def test_invalid_retry_counts_are_rejected_by_all_clients(self):
        for client_type in (sdk.DevClient, sdk.ManagedClient, sdk.AsyncManagedClient):
            for invalid in (-1, True, 1.5, '1'):
                with self.subTest(client=client_type.__name__, value=invalid):
                    with self.assertRaises(ValueError):
                        client_type(URL, read_retries=invalid)

    def test_http_rejections_are_not_retried(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        attempts = []

        def peer(request, timeout):
            attempts.append(request.full_url.split('/api/')[1])
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            with self.assertRaises(sdk.DevClientError) as error:
                client.arm_operation('unknown')
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(attempts, ['arm/operation'])

    def test_http_error_named_transport_error_is_not_retried(self):
        endpoint = ManagedEndpoint()
        attempts = []

        def peer(request, timeout):
            attempts.append(request.full_url.split('/api/')[1])
            raise HTTPError(request.full_url, 503, 'unavailable', protocol_headers(),
                            io.BytesIO(b'{"error":"server unavailable","code":"transport_error"}'))

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            with self.assertRaises(sdk.DevClientError) as error:
                client.status()
        self.assertEqual(error.exception.status, 503)
        self.assertEqual(attempts, ['status'])

    def test_read_retry_preserves_owned_lease_until_attempts_are_exhausted(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        failures = [0]

        def peer(request, timeout):
            if request.full_url.endswith('/api/status') and failures[0]:
                failures[0] -= 1
                raise URLError('status reply lost')
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            client.acquire()
            lease = client.lease
            failures[0] = 1
            self.assertTrue(client.status().lease_active)
            self.assertEqual(client.lease, lease)
            failures[0] = 2
            with self.assertRaises(sdk.DevClientError):
                client.status()
            self.assertIsNone(client.lease)

    def test_managed_action_respects_disabled_read_retries(self):
        endpoint = ArmEndpoint([0.])
        original = endpoint.open
        attempts = {'action': 0, 'operation': 0}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            if path == 'arm/action':
                attempts['action'] += 1
            if path == 'arm/operation':
                attempts['operation'] += 1
                raise URLError('operation reply lost')
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.02, poll_interval=.001,
                                   read_retries=0, startup_hook=None) as client:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
                result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertEqual(result.action_id, 'target-1')
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(attempts, {'action': 1, 'operation': 1})

    def test_persistent_arm_poll_failure_stays_unknown(self):
        endpoint = ArmEndpoint([0.])
        original = endpoint.open
        attempts = {'action': 0, 'operation': 0}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            if path == 'arm/action':
                attempts['action'] += 1
            if path == 'arm/operation':
                attempts['operation'] += 1
                raise URLError('operation reply lost')
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.02, poll_interval=.001,
                                   startup_hook=None) as client:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
                result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertEqual(result.action_id, 'target-1')
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(attempts, {'action': 1, 'operation': 2})

    def test_direct_wait_renews_lease_before_retrying_an_arm_read(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        clock = [0.]
        calls = []
        timeouts = []
        position = dict(b=2., s=0., e=0., w=0., h=0.)
        operation = dict(operation_id='operation-1', kind='hardware_targets', simulated=False,
                         phase='completed', reason=None, interpolation=None, requested_targets={'b': 2.},
                         acceleration_deg_s2=10., target_position_deg=position, commanded_position_deg=None,
                         tolerance_deg=1., observed_position_deg=position, observed_moving=False,
                         writes=0, hold_status='not_needed', stop_verified=False, action_started=True, timeout_s=30.)

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            calls.append(path)
            if path == 'arm/operation':
                timeouts.append(timeout)
                if len(timeouts) == 1:
                    clock[0] += .2
                    raise URLError('operation reply lost')
                return HttpResponse(operation)
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            client.acquire()
            calls.clear()
            with patch('lite3.sdk._client.time.monotonic', side_effect=lambda: clock[0]):
                result = client.wait_arm_operation('operation-1', timeout=2., heartbeat_interval=.2)
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(calls, ['arm/operation', 'control/heartbeat', 'arm/operation'])
        self.assertTrue(all(timeout <= .2 for timeout in timeouts))

    def test_expired_wait_does_not_retry(self):
        endpoint = ManagedEndpoint()
        attempts = []

        def peer(request, timeout):
            attempts.append(request.full_url.split('/api/')[1])
            time.sleep(timeout + .002)
            raise TimeoutError('operation reply delayed')

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient(URL)
            with self.assertRaises(sdk.DevClientTimeout):
                client.wait_arm_operation('operation-1', timeout=.01, renew_lease=False)
        self.assertEqual(attempts, ['arm/operation'])

    def test_preparation_deadline_stops_read_retry_before_submission(self):
        endpoint = ManagedEndpoint()
        original = endpoint.open
        attempts = []

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            attempts.append(path)
            if path == 'status':
                time.sleep(timeout + .002)
                raise TimeoutError('status reply delayed')
            return original(request, timeout)

        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.05, preparation_timeout=.01,
                                   startup_hook=None) as client:
                endpoint.open = peer
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
                result = caught.exception.result
        self.assertEqual(result.phase, 'timed_out', result)
        self.assertIsNone(result.action_id)
        self.assertEqual(result.reason_code, sdk.ReasonCode.PREPARATION_TIMEOUT)
        self.assertEqual(attempts, ['status'])

    def test_cancellation_during_read_stops_retry(self):
        endpoint = ArmEndpoint([0.])
        original = endpoint.open
        attempts = {'action': 0, 'operation': 0}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            if path == 'arm/action':
                attempts['action'] += 1
            if path == 'arm/operation':
                attempts['operation'] += 1
                client.cancel()
                raise URLError('operation reply lost')
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.05, poll_interval=.001,
                                   startup_hook=None) as client:
                result = client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
        self.assertEqual(result.phase, 'cancelled', result)
        self.assertEqual(attempts, {'action': 1, 'operation': 1})

    def test_heartbeat_failure_stops_an_inflight_read_retry(self):
        endpoint = ArmEndpoint([0.])
        original = endpoint.open
        reading = threading.Event()
        attempts = {'action': 0, 'operation': 0}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            if path == 'arm/action':
                attempts['action'] += 1
            if path == 'control/heartbeat':
                if not reading.wait(.3):
                    raise AssertionError('arm poll did not start')
                raise URLError('heartbeat unavailable')
            if path == 'arm/operation':
                attempts['operation'] += 1
                reading.set()
                deadline = time.monotonic() + .3
                while client._managed._active.lease.error is None and time.monotonic() < deadline:
                    time.sleep(.001)
                if client._managed._active.lease.error is None:
                    raise AssertionError('heartbeat failure was not recorded')
                raise URLError('operation reply lost')
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.05, poll_interval=.001,
                                   heartbeat_interval=.002, startup_hook=None) as client:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
                result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertEqual(result.action_id, 'target-1')
        self.assertIn('Lease renewal failed', result.reason)
        self.assertEqual(attempts, {'action': 1, 'operation': 1})

    def test_conflicting_heartbeat_allows_reconciliation_read_retry(self):
        endpoint = ArmEndpoint([0.])
        original = endpoint.open
        attempts = {'action': 0, 'operation': 0}

        def peer(request, timeout):
            path = request.full_url.split('/api/')[1]
            if path == 'control/heartbeat':
                raise endpoint.error(path, 409, 'lease expired')
            if path == 'arm/action':
                attempts['action'] += 1
                response = original(request, timeout)
                deadline = time.monotonic() + .3
                while client._managed._active.lease.error is None and time.monotonic() < deadline:
                    time.sleep(.001)
                if client._managed._active.lease.error is None:
                    raise AssertionError('heartbeat conflict was not recorded')
                return response
            if path == 'arm/operation':
                attempts['operation'] += 1
                if attempts['operation'] == 1:
                    raise URLError('operation reply lost')
                endpoint.op.update(phase='completed', action_started=True,
                                   target_position_deg=endpoint.position, commanded_position_deg=endpoint.position,
                                   observed_position_deg=endpoint.position, observed_moving=False, writes=1)
                return HttpResponse(endpoint.op)
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.05, poll_interval=.001,
                                   heartbeat_interval=.002, startup_hook=None) as client:
                result = client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(attempts['action'], 1)
        self.assertGreaterEqual(attempts['operation'], 2)

    def test_lost_arm_action_ack_is_sent_once(self):
        endpoint = ArmEndpoint([0.], lose_ack=True)
        original = endpoint.open
        actions = []

        def peer(request, timeout):
            if request.full_url.endswith('/api/arm/action'):
                actions.append(1)
            return original(request, timeout)

        endpoint.open = peer
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient(URL, request_timeout=.02, poll_interval=.001,
                                   startup_hook=None) as client:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(2))))
                result = caught.exception.result
        self.assertEqual(result.phase, 'unknown', result)
        self.assertIsNone(result.action_id)
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(len(actions), 1)


if __name__ == '__main__':
    unittest.main()
