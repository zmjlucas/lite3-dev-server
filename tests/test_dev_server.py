"""Exercise the dev API through the real HTTP parser without hardware."""
import json
import threading
import unittest
from unittest.mock import patch

from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control import service as control
from tests.fixtures.arm import FakeTransport, finish
from tests.fixtures.control import ManualClock
from tests.fixtures.http_connection import ControlEndpoint


class DevHttpTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.control = control.ControlService(clock=self.clock, environment='dev', dog_host='127.0.0.1')
        self.addCleanup(self.control.close)

        self.endpoint = ControlEndpoint(self.control)

    def post(self, action, body=b'{}'):
        with self.endpoint.request('POST', '/api/' + action, body) as response:
            return response.status, json.load(response)

    def test_rejects_nonobject_nonfinite_duplicate_and_oversized_json(self):
        with patch.object(self.control, 'dispatch') as dispatch:
            for body, expected in ((b'[]', 400), (b'{"x":NaN}', 400),
                                   (b'{"x":1,"x":2}', 400), (b' ' * 4097, 413)):
                with self.subTest(body=body[:30]):
                    self.assertEqual(self.post('dog/velocity', body)[0], expected)
            dispatch.assert_not_called()

    def test_domain_errors_keep_their_http_status_and_semantic_code(self):
        for action, body, status, code in (
                ('arm/state', b'{"extra":1}', 400, 'invalid_request'),
                ('arm/operation', b'{"id":"unknown"}', 404, 'not_found'),
                ('control/heartbeat', b'{"lease":"expired"}', 409, 'conflict')):
            with self.subTest(action=action):
                received, value = self.post(action, body)
                self.assertEqual((received, value['code']), (status, code))
        self.control.dispatch('control/estop', {})
        status, body = self.post('control/acquire', b'{"owner":"operator"}')
        self.assertEqual((status, body['code']), (423, 'locked'))
        self.control.close()
        status, body = self.post('control/acquire', b'{"owner":"operator"}')
        self.assertEqual((status, body['code']), (503, 'unavailable'))

    def test_stopping_elasticity_blocks_activation_after_release(self):
        started, proceed = threading.Event(), threading.Event()

        def write(enabled):
            started.set()
            proceed.wait(2)

        transport = FakeTransport()
        transport.set_adaptive_elasticity = write
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        service = control.ControlService(arm_gateway=gateway, dog_enabled=False)
        self.addCleanup(service.close)
        self.addCleanup(proceed.set)
        self.endpoint = ControlEndpoint(service, gateway)
        lease = service.dispatch('control/acquire', {'owner': 'test'})['lease']
        result = service.dispatch('arm/adaptive-elasticity', dict(lease=lease, seq=1, enabled=True))
        operation = result['arm']['elasticity_operation']
        self.assertTrue(started.wait(1))
        released = service.dispatch('control/release', {'lease': lease})
        self.assertFalse(released['lease_active'])
        self.assertEqual(released['arm']['elasticity_operation']['phase'], 'stopping')
        for endpoint in ('deployment/check', 'deployment/reserve'):
            status, body = self.post(endpoint)
            self.assertEqual((status, body['code']), (409, 'conflict'))
            self.assertIn('stopping', body['error'])
        proceed.set()
        finish(gateway, operation)
        self.assertEqual(self.post('deployment/reserve')[0], 200)
