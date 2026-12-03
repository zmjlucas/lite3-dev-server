"""Exercise the dev API through the real HTTP parser without hardware."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import control
from src.application import ControlApplication
from src.camera import LatestFrame
from src.http_server import CameraRequestHandler
from src.lite3_dev_server._build_info import UNKNOWN_BUILD
from fixtures.http_connection import MemoryConnection
from tests.test_control import TestClock


class DevHttpTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.control = control.ControlService(clock=self.clock, environment='dev', dog_host='127.0.0.1')
        self.addCleanup(self.control.close)

    def post(self, action, body=b'{}', headers=()):
        fields = [('Host', 'localhost:8080'), ('Content-Type', 'application/json'),
                  ('Content-Length', str(len(body))), *headers]
        header_lines = '\r\n'.join('{}: {}'.format(*field) for field in fields)
        raw = 'POST /api/{} HTTP/1.1\r\n{}\r\n\r\n'.format(action, header_lines)
        conn = MemoryConnection(raw.encode() + body)
        host = SimpleNamespace(frames=LatestFrame('none'), application=ControlApplication(self.control),
                               build_info=UNKNOWN_BUILD)
        CameraRequestHandler(conn, ('127.0.0.1', 1), host)

        head, payload = bytes(conn.output).split(b'\r\n\r\n', 1)
        return int(head.split()[1]), json.loads(payload)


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


if __name__ == '__main__':
    unittest.main()
