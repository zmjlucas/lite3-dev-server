"""Exercise the dev API through the real HTTP parser without hardware."""
import json
import threading
from email.parser import BytesParser
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.control.application import ControlApplication
from lite3.server.arm.gateway import ArmGateway
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.camera.sessions import LatestFrame
from lite3.server.http.server import CameraRequestHandler
from lite3.provenance import UNKNOWN_BUILD
from lite3.server.arm.worker import observed_state
from fixtures.http_connection import MemoryConnection
from tests.test_control import TestClock
from tests.test_r5_full_control import FakeTransport, finish


class DevHttpTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.control = control.ControlService(clock=self.clock, environment='dev', dog_host='127.0.0.1')
        self.addCleanup(self.control.close)

    def post(self, action, body=b'{}', headers=(), application=None):
        fields = [('Host', 'localhost:8080'), ('Content-Type', 'application/json'),
                  ('Content-Length', str(len(body))), *headers]
        header_lines = '\r\n'.join('{}: {}'.format(*field) for field in fields)
        raw = 'POST /api/{} HTTP/1.1\r\n{}\r\n\r\n'.format(action, header_lines)
        conn = MemoryConnection(raw.encode() + body)
        host = SimpleNamespace(frames=LatestFrame('none'), application=application or ControlApplication(self.control),
                               build_info=UNKNOWN_BUILD)
        CameraRequestHandler(conn, ('127.0.0.1', 1), host)

        head, payload = bytes(conn.output).split(b'\r\n\r\n', 1)
        return int(head.split()[1]), json.loads(payload)

    def get(self, path):
        raw = 'GET {} HTTP/1.1\r\nHost: localhost:8080\r\n\r\n'.format(path)
        conn = MemoryConnection(raw.encode())
        host = SimpleNamespace(frames=LatestFrame('none'), application=ControlApplication(self.control),
                               build_info=UNKNOWN_BUILD)
        CameraRequestHandler(conn, ('127.0.0.1', 1), host)
        head, payload = bytes(conn.output).split(b'\r\n\r\n', 1)
        return int(head.split()[1]), payload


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

    def test_autonomous_mode_route_uses_normal_lease_validation(self):
        status, body = self.post('dog/set-autonomous', b'{"lease":"expired","seq":1,"enabled":true}')
        self.assertEqual((status, body['code']), (409, 'conflict'))

    def test_sdk_reads_live_server_protocol_and_speed_capabilities(self):
        from lite3.sdk import DevClient

        def respond(request, timeout):
            raw = b'GET /api/status HTTP/1.1\r\nHost: localhost:8080\r\n\r\n'
            conn = MemoryConnection(raw)
            host = SimpleNamespace(frames=LatestFrame('none'), application=ControlApplication(self.control),
                                   build_info=UNKNOWN_BUILD)
            CameraRequestHandler(conn, ('127.0.0.1', 1), host)
            head, payload = bytes(conn.output).split(b'\r\n\r\n', 1)
            response = BytesIO(payload)
            response.headers = BytesParser().parsebytes(head.split(b'\r\n', 1)[1] + b'\r\n\r\n')
            return response

        with patch('lite3.sdk._client.build_opener', return_value=SimpleNamespace(open=respond)):
            status = DevClient('http://127.0.0.1:8080').status()
        self.assertEqual(status.dog.capabilities.actions.forward.max_speed, 1.0)
        self.assertEqual(status.dog.limits.vx, 1.0)

    def test_browser_entry_points_serve_one_observation_console(self):
        home_status, home = self.get('/')
        console_status, console = self.get('/control')
        script_status, script = self.get('/static/console.js')
        self.assertEqual((home_status, console_status, script_status), (200, 200, 200))
        self.assertEqual(home, console)
        self.assertIn(b'camera-source', home)
        self.assertTrue(script)

    def test_arm_observation_route_reports_unavailable_gateway_without_control(self):
        status, body = self.post('arm/observe')
        self.assertEqual((status, body), (200, {'observed': False, 'busy': False}))
        self.assertFalse(self.control.snapshot()['lease_active'])

    def test_arm_observation_route_updates_the_cached_controller_feedback(self):
        transport = ArmGateway('/dev/testR5')
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        service = control.ControlService(arm_gateway=gateway, dog_enabled=False)
        self.addCleanup(service.close)
        app = ControlApplication(service, gateway)
        values = {'b': 12., 's': -3., 'e': 5., 'w': 6., 'h': 7.}
        with patch.object(transport, '_start'), patch.object(transport, '_exchange', return_value=observed_state(values, False)):
            status, result = self.post('arm/observe', application=app)
        self.assertEqual((status, result), (200, {'observed': True, 'busy': False}))
        cached = app.snapshot()['arm']['cached_feedback']
        self.assertEqual(cached['position_deg'], values)
        self.assertTrue(cached['fresh'])
        self.assertFalse(app.snapshot()['lease_active'])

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
        app = ControlApplication(service, gateway)
        lease = app.dispatch('control/acquire', {'owner': 'test'})['lease']
        result = app.dispatch('arm/adaptive-elasticity', dict(lease=lease, seq=1, enabled=True))
        operation = result['arm']['elasticity_operation']
        self.assertTrue(started.wait(1))
        released = app.dispatch('control/release', {'lease': lease})
        self.assertFalse(released['lease_active'])
        self.assertEqual(released['arm']['elasticity_operation']['phase'], 'stopping')
        for endpoint in ('deployment/check', 'deployment/reserve'):
            status, body = self.post(endpoint, application=app)
            self.assertEqual((status, body['code']), (409, 'conflict'))
            self.assertIn('stopping', body['error'])
        proceed.set()
        finish(gateway, operation)
        self.assertEqual(self.post('deployment/reserve', application=app)[0], 200)

    def test_arm_speed_endpoints_are_rejected_over_http_before_writes(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        service = control.ControlService(arm_gateway=gateway, dog_enabled=False)
        self.addCleanup(service.close)
        app = ControlApplication(service, gateway)
        status, acquired = self.post('control/acquire', b'{"owner":"speed-test"}', application=app)
        self.assertEqual(status, 200)
        lease = acquired['lease']
        for speed in (0, 360):
            for action, values in (('arm/action', {'targets': dict(b=0, s=0, e=0, w=0, h=0)}),
                                   ('arm/jog', {'joint': 'b', 'delta': 0})):
                with self.subTest(speed=speed, action=action):
                    body = json.dumps(dict(values, speed=speed, lease=lease, seq=1)).encode()
                    status, response = self.post(action, body, application=app)
                    self.assertEqual(status, 400)
                    self.assertEqual(response['code'], 'invalid_request')
                    self.assertEqual(transport.targets, [])
        body = json.dumps({'lease': lease, 'seq': 1, 'targets': dict(b=0, s=0, e=0, w=0, h=0)}).encode()
        with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
            status, response = self.post('arm/action', body, application=app)
            self.assertEqual(status, 200)
            operation = response['arm']['hardware_operation']
            self.assertEqual(finish(gateway, operation)['phase'], 'completed')
        self.assertTrue(transport.targets)
        self.assertTrue(all(0 < speed < 360 for _, speed, _ in transport.targets))


if __name__ == '__main__':
    unittest.main()
