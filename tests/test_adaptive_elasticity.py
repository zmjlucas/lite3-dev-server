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
            with ManagedClient('http://127.0.0.1:8080') as robot:
                enabled = robot.run(sdk.SetAdaptiveElasticity(True))

            async def disable():
                async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
                    return await robot.run(sdk.SetAdaptiveElasticity(False))

            disabled = asyncio.run(disable())

        self.assertEqual((enabled.phase, disabled.phase), ('commanded_unverified', 'commanded_unverified'))
        self.assertTrue(enabled.operation.enabled)
        self.assertFalse(disabled.operation.enabled)
        self.assertEqual(self.transport.port.writes, [
            {'T': 112, 'mode': 1, 'b': 60, 's': 100, 'e': 35, 'w': 35, 'h': 35},
            {'T': 112, 'mode': 0, 'b': 1000, 's': 1000, 'e': 1000, 'w': 1000, 'h': 1000},
        ])
        self.assertFalse(self.gateway.status()['targets_initialized'])

    def test_explicit_client_uses_lease_and_exposes_operation(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with DevClient('http://127.0.0.1:8080') as robot:
                robot.acquire('elasticity-test')
                status = robot.toggle_adaptive_elasticity(True)
                self.assertIsNone(status.arm.hardware_operation)
                operation = robot.wait_arm_operation(status.arm.elasticity_operation.operation_id, timeout=1)
                self.assertEqual(operation.phase, 'commanded_unverified')
                self.assertTrue(operation.enabled)

    def test_unverified_mode_stops_a_completed_only_sequence(self):
        with patch('lite3.sdk._client.build_opener', return_value=self):
            with ManagedClient('http://127.0.0.1:8080') as robot:
                result = robot.run_sequence([sdk.SetAdaptiveElasticity(True), sdk.SetAdaptiveElasticity(False)],
                                            policy='completed_only')
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertEqual([step.phase for step in result.results], ['commanded_unverified'])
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

    def test_mode_change_requires_fresh_full_joint_targets_before_a_jog(self):
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
            action = self.gateway.action(dict.fromkeys('bsewh', 0), .001, time.monotonic() + 2)
            self.assertEqual(finish(self.gateway, action)['phase'], 'completed')
        operation = self.gateway.set_adaptive_elasticity(True, time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'commanded_unverified')
        self.transport.position['e'] = 30
        with self.assertRaises(ArmGatewayError):
            self.gateway.jog('b', 1, 1, time.monotonic() + 2)
        self.assertEqual(len(self.transport.targets), 1)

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
