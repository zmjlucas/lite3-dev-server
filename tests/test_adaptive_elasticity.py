"""Adaptive elasticity through the real control path and a serial boundary."""
import asyncio
from email.parser import BytesParser
from io import BytesIO
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from lite3.provenance import UNKNOWN_BUILD
from lite3.sdk import AsyncManagedClient, DevClient, ManagedClient
import lite3.sdk as sdk
from lite3.server.arm.gateway import ArmGatewayError
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm import worker
from lite3.server.arm.worker import SerialSession
from lite3.server.camera.sessions import LatestFrame
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlError, ControlService
from lite3.server.http.server import CameraRequestHandler
from tests.fixtures.http_connection import MemoryConnection
from tests.test_r5_full_control import FakeTransport, finish


class Port:
    def __init__(self):
        self.writes = []

    def write(self, payload):
        self.writes.append(json.loads(payload))
        return len(payload)

    def close(self):
        pass


class ElasticTransport(FakeTransport):
    def __init__(self):
        super().__init__()
        self.port = Port()
        self.session = SerialSession('/dev/testR5')
        self.session._port = self.port

    def set_adaptive_elasticity(self, enabled):
        self.session.set_adaptive_elasticity(enabled)

    def close(self):
        self.session.close()
        super().close()


class AdaptiveElasticityTests(unittest.TestCase):
    def setUp(self):
        self.transport = ElasticTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.service = ControlService(arm_gateway=self.gateway, dog_enabled=False)
        self.app = ControlApplication(self.service, self.gateway)
        self.addCleanup(self.service.close)

    def open(self, request, timeout):
        action = request.full_url.split('/api/', 1)[1]
        body = request.data or b''
        raw = ('{} /api/{} HTTP/1.1\r\nHost: localhost:8080\r\nContent-Type: application/json\r\n'
               'Content-Length: {}\r\n\r\n').format(request.get_method(), action, len(body)).encode() + body
        conn = MemoryConnection(raw)
        host = SimpleNamespace(frames=LatestFrame('none'), application=self.app, build_info=UNKNOWN_BUILD)
        CameraRequestHandler(conn, ('127.0.0.1', 1), host)
        head, payload = bytes(conn.output).split(b'\r\n\r\n', 1)
        self.assertEqual(int(head.split()[1]), 200, payload)
        response = BytesIO(payload)
        response.headers = BytesParser().parsebytes(head.split(b'\r\n', 1)[1] + b'\r\n\r\n')
        return response

    def test_managed_clients_apply_both_vendor_modes_before_initial_targets(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                enabled = robot.run(sdk.SetAdaptiveElasticity(True))

            async def disable():
                async with AsyncManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                    return await robot.run(sdk.SetAdaptiveElasticity(False))

            disabled = asyncio.run(disable())

        self.assertEqual((enabled.phase, disabled.phase), ('commanded_unverified', 'commanded_unverified'))
        self.assertTrue(enabled.operation.enabled)
        self.assertFalse(disabled.operation.enabled)
        self.assertEqual(self.transport.port.writes, [
            {'T': 112, 'mode': 1, 'b': 60, 's': 100, 'e': 35, 'w': 35, 'h': 35},
            {'T': 112, 'mode': 0, 'b': 1000, 's': 1000, 'e': 1000, 'w': 1000, 'h': 1000},
        ])

    def test_explicit_client_uses_lease_and_exposes_operation(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with DevClient('http://127.0.0.1:8080') as robot:
                robot.acquire('elasticity-test')
                status = robot.toggle_adaptive_elasticity(True)
                self.assertIsNone(status.arm.hardware_operation)
                operation = robot.wait_arm_operation(status.arm.elasticity_operation.operation_id, timeout=1)
                self.assertEqual(operation.phase, 'commanded_unverified')
                self.assertTrue(operation.enabled)

    def test_unverified_mode_stops_a_completed_policy_sequence(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True), sdk.SetAdaptiveElasticity(False)],
                                            policy=sdk.Allow(sdk.COMPLETED))
        self.assertEqual(result.status, sdk.SequenceStatus.STOPPED_BY_POLICY, result)
        self.assertEqual([step.phase for step in result.results], ['commanded_unverified'])
        self.assertIsNone(result.trace[1])
        self.assertEqual([write['mode'] for write in self.transport.port.writes], [1])

    def test_default_policy_continues_after_unverified_mode(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True), sdk.SetAdaptiveElasticity(False)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results],
                         ['commanded_unverified', 'commanded_unverified'])
        self.assertEqual([write['mode'] for write in self.transport.port.writes], [1, 0])

    def test_policy_stop_reports_release_failure(self):
        original = self.open
        for count in (1, 2):
            for conflict in (False, True):
                with self.subTest(count=count, conflict=conflict):
                    def lose_release(request, timeout):
                        response = original(request, timeout)
                        if request.full_url.endswith('/api/control/release'):
                            if conflict:
                                raise HTTPError(request.full_url, 409, 'release conflict', response.headers,
                                                BytesIO(b'{"error":"release conflict"}'))
                            raise URLError('release response lost')
                        return response

                    with patch.object(self, 'open', side_effect=lose_release), \
                            patch('lite3.sdk._client.build_opener', return_value=self):
                        with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                            actions = [sdk.SetAdaptiveElasticity(True)] * count
                            with self.assertRaisesRegex(sdk.CleanupError, 'release') as caught:
                                robot.run_sequence(actions, policy=sdk.Allow(sdk.COMPLETED))
                            result = caught.exception.result
                    self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE, result)
                    self.assertEqual(result.trace[0].phase, 'commanded_unverified')
                    if count == 2:
                        self.assertIsNone(result.trace[1])

    def test_interruption_during_release_preserves_trace(self):
        original = self.open
        for count in (1, 2):
            for event in ('cancel', 'deadline', 'cancel_lost', 'deadline_lost'):
                with self.subTest(count=count, event=event):
                    def interrupt_release(request, timeout):
                        response = original(request, timeout)
                        if request.full_url.endswith('/api/control/release'):
                            if event.startswith('cancel'):
                                robot.cancel()
                            else:
                                execution = robot._managed._active
                                execution.deadline = execution.monotonic() - 1
                            if event.endswith('lost'):
                                raise URLError('release response lost')
                        return response

                    with patch.object(self, 'open', side_effect=interrupt_release), \
                            patch('lite3.sdk._client.build_opener', return_value=self):
                        with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                            actions = [sdk.SetAdaptiveElasticity(True)] * count
                            if event == 'cancel':
                                result = robot.run_sequence(actions, policy=sdk.Allow(sdk.COMPLETED))
                            else:
                                reason = 'release response lost' if event.endswith('lost') else 'cleanup timeout'
                                with self.assertRaisesRegex(sdk.CleanupError, reason) as caught:
                                    robot.run_sequence(actions, policy=sdk.Allow(sdk.COMPLETED))
                                result = caught.exception.result
                    expected = (sdk.SequenceStatus.INTERRUPTED if event.startswith('cancel') else
                                sdk.SequenceStatus.TIMED_OUT)
                    self.assertEqual(result.status, expected, result)
                    self.assertEqual(result.trace[0].phase, 'commanded_unverified')
                    if count == 2:
                        self.assertIsNone(result.trace[1])

    def test_cancellation_during_release_after_action_fault_preserves_trace(self):
        original = self.open

        def cancel_on_release(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/control/release'):
                robot.cancel()
            return response

        with patch.object(self.transport, 'set_adaptive_elasticity', side_effect=ArmGatewayError('mode failed')), \
                patch.object(self, 'open', side_effect=cancel_on_release), \
                patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True)])
        self.assertEqual(result.status, sdk.SequenceStatus.INTERRUPTED, result)
        self.assertEqual(result.trace[0].phase, 'fault')

    def test_unverified_single_action_preserves_late_renewal_failure(self):
        from lite3.sdk.managed._managed_execution import _Execution
        original = self.open
        original_wait = _Execution.wait_for_renewal
        heartbeat_started, release_heartbeat, joining = threading.Event(), threading.Event(), threading.Event()

        def gated(request, timeout):
            if request.full_url.endswith('/api/control/heartbeat'):
                heartbeat_started.set()
                if not release_heartbeat.wait(2):
                    raise AssertionError('heartbeat was not released')
                raise URLError('heartbeat response lost')
            response = original(request, timeout)
            if request.full_url.endswith('/api/arm/adaptive-elasticity'):
                if not heartbeat_started.wait(2):
                    raise AssertionError('heartbeat did not start')
            return response

        def observe_join(execution):
            joining.set()
            return original_wait(execution)

        results = []
        with patch.object(self, 'open', side_effect=gated), \
                patch('lite3.sdk._client.build_opener', return_value=self), \
                patch.object(_Execution, 'wait_for_renewal', observe_join):
            with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, heartbeat_interval=.005, startup_hook=None) as robot:
                thread = threading.Thread(target=lambda: results.append(
                    robot.run_sequence([sdk.SetAdaptiveElasticity(True, timeout=2)])))
                thread.start()
                try:
                    self.assertTrue(joining.wait(1))
                finally:
                    release_heartbeat.set()
                    thread.join(2)
                self.assertFalse(thread.is_alive())
        result = results[0]
        self.assertEqual(result.status, sdk.SequenceStatus.INDETERMINATE, result)
        self.assertIn('heartbeat response lost', result.reason)
        self.assertEqual(result.trace[0].phase, 'commanded_unverified')

    def test_explicit_policies_filter_unverified_mode(self):
        actions = [sdk.SetAdaptiveElasticity(True), sdk.SetAdaptiveElasticity(False)]
        policies = ((sdk.Allow(sdk.COMPLETED | sdk.COMMANDED_UNVERIFIED), sdk.SequenceStatus.FINISHED, 2),
                    (sdk.Disallow(sdk.COMMANDED_UNVERIFIED | sdk.FAULT), sdk.SequenceStatus.STOPPED_BY_POLICY, 1),
                    (sdk.Allow(sdk.COMPLETED), sdk.SequenceStatus.STOPPED_BY_POLICY, 1))
        with patch('lite3.sdk._client.build_opener', return_value=self):
            for policy, phase, count in policies:
                with self.subTest(policy=policy):
                    self.transport.port.writes.clear()
                    with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                        result = robot.run_sequence(actions, policy=policy)
                    self.assertEqual(result.status, phase, result)
                    self.assertEqual(len(result.results), count)
                    self.assertEqual(len(result.trace), 2)
                    self.assertEqual(len(self.transport.port.writes), count)

            async def run_async():
                async with AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                    return await robot.run_sequence(
                        actions, policy=sdk.Allow(sdk.COMMANDED_UNVERIFIED | sdk.COMPLETED))

            self.transport.port.writes.clear()
            result = asyncio.run(run_async())
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual(len(result.results), 2)
        self.assertEqual(len(self.transport.port.writes), 2)

    def test_policy_can_continue_after_a_cancelled_arm_operation(self):
        targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                 wrist=sdk.Deg(0), hand=sdk.Deg(0))
        actions = [sdk.ArmAction(targets), sdk.SetAdaptiveElasticity(True)]
        original_read = self.transport.read_state

        def cancel_operation():
            self.gateway.stop('test cancellation')
            return original_read()

        with patch('lite3.sdk._client.build_opener', return_value=self), \
                patch.object(self.transport, 'read_state', side_effect=cancel_operation):
            with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                stopped = robot.run_sequence(actions)
                continued = robot.run_sequence(
                    actions, policy=sdk.Allow(sdk.CANCELLED | sdk.COMMANDED_UNVERIFIED))
        self.assertEqual(stopped.status, sdk.SequenceStatus.STOPPED_BY_POLICY, stopped)
        self.assertEqual(stopped.trace[0].phase, 'cancelled')
        self.assertIsNone(stopped.trace[1])
        self.assertEqual(continued.status, sdk.SequenceStatus.FINISHED, continued)
        self.assertEqual([step.phase for step in continued.trace], ['cancelled', 'commanded_unverified'])
        self.assertEqual([write['mode'] for write in self.transport.port.writes], [1])

    def test_service_requires_a_lease_and_boolean(self):
        with self.assertRaises(ControlError):
            self.service.dispatch('arm/adaptive-elasticity', {'lease': 'missing', 'seq': 1, 'enabled': True})
        lease = self.service.dispatch('control/acquire', {'owner': 'elasticity-test'})['lease']
        with self.assertRaises(ControlError):
            self.service.dispatch('arm/adaptive-elasticity', {'lease': lease, 'seq': 1, 'enabled': 1})
        self.assertEqual(self.transport.port.writes, [])

    def test_stop_cancels_mode_change_waiting_for_an_observation(self):
        self.transport.read_release = threading.Event()
        reader = threading.Thread(target=self.gateway.read_state)
        reader.start()
        self.addCleanup(lambda: (self.transport.read_release.set(), reader.join(1)))
        self.assertTrue(self.transport.read_entered.wait(.5))
        operation = self.gateway.set_adaptive_elasticity(True, time.monotonic() + 2)
        self.gateway.stop()
        self.assertEqual(finish(self.gateway, operation, timeout=.5)['phase'], 'cancelled')
        self.transport.read_release.set()
        reader.join(1)
        self.assertEqual(self.transport.port.writes, [])

    def test_jog_after_mode_change_uses_current_elbow(self):
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
            action = self.gateway.action(dict.fromkeys('bsewh', 0), time.monotonic() + 2)
            self.assertEqual(finish(self.gateway, action)['phase'], 'completed')
        operation = self.gateway.set_adaptive_elasticity(True, time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.transport.position['e'] = 30
        jog = self.gateway.jog('b', 1, 359, time.monotonic() + 2, acceleration=100000)
        self.assertEqual(finish(self.gateway, jog)['phase'], 'completed')
        self.assertEqual(self.transport.targets[-1][0], dict(b=1, s=0, e=30, w=0, h=0))

    def test_sequence_can_interpolate_after_mode_change(self):
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
            initial = self.gateway.action(dict.fromkeys('bsewh', 0), time.monotonic() + 2)
            self.assertEqual(finish(self.gateway, initial)['phase'], 'completed')
        targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                 wrist=sdk.Deg(0), hand=sdk.Deg(0))
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True),
                                             sdk.ArmAction(targets, interpolation='quintic')],
                                            policy=sdk.Allow(sdk.COMPLETED | sdk.COMMANDED_UNVERIFIED))
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
        self.assertEqual([command['T'] for command in self.transport.port.writes], [112])

    def test_remote_worker_accepts_mode_requests_and_writes_to_serial(self):
        requests = [{'id': 1, 'action': 'set_adaptive_elasticity', 'enabled': True},
                    {'id': 2, 'action': 'set_adaptive_elasticity', 'enabled': False}]
        incoming = BytesIO(b''.join((json.dumps(row) + '\n').encode() for row in requests))
        outgoing = BytesIO()
        with patch.object(worker, 'SerialSession', return_value=self.transport.session):
            worker.serve('/dev/testR5', incoming, outgoing)
        self.assertEqual([json.loads(line)['ok'] for line in outgoing.getvalue().splitlines()], [True, True])
        self.assertEqual([command['mode'] for command in self.transport.port.writes], [1, 0])

    def test_partial_serial_write_faults_and_requires_reconnect(self):
        with patch.object(self.transport.port, 'write', return_value=1):
            operation = self.gateway.set_adaptive_elasticity(True, time.monotonic() + 2)
            result = finish(self.gateway, operation)
        self.assertEqual(result['phase'], 'fault')
        self.assertTrue(self.gateway.status()['reconnect_required'])
        with self.assertRaises(ArmGatewayError):
            self.gateway.set_adaptive_elasticity(False, time.monotonic() + 2)


if __name__ == '__main__':
    unittest.main()
