"""Managed sequences against the real in-memory control engine, without sockets."""
import json
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import io

from lite3.server.control.service import ControlError, ControlService
from lite3.server.dog.state import DogStateReceiver
from tests.test_control import DatagramSink
from tests.test_dog_state import state_packet
from tests.test_dev_client import HttpResponse, protocol_headers
from lite3.sdk import DogAction, ManagedClient


class ControlEndpoint:
    def __init__(self, control):
        self.control = control
        self.calls = []
        self.observations = []
        self.lock = threading.Lock()

    def open(self, request, timeout):
        path = request.full_url.split('/api/', 1)[1]
        body = json.loads(request.data) if request.data else None
        with self.lock:
            self.calls.append((path, body, time.monotonic()))
            if path in ('arm/jog', 'dog/lie-down'):
                self.observations.append((path, self.control.snapshot()))
        try:
            result = self.control.status() if path == 'status' else self.control.dispatch(path, body)
        except ControlError as error:
            status = {'invalid_request': 400, 'not_found': 404, 'conflict': 409,
                      'locked': 423, 'unavailable': 503}[error.code]
            payload = json.dumps({'error': str(error), 'code': error.code}).encode()
            raise HTTPError(request.full_url, status, str(error), protocol_headers(), io.BytesIO(payload))
        return HttpResponse(result)

    def bodies(self, path):
        with self.lock:
            return [body for name, body, _ in self.calls if name == path]


class ContinuousManagedTests(unittest.TestCase):
    def setUp(self):
        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot

        def fresh_feedback():
            receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            return snapshot()

        for patcher in (patch.object(receiver, 'snapshot', side_effect=fresh_feedback),
                        patch.object(receiver, 'start'),
                        patch('lite3.server.control.service.socket.socket', return_value=DatagramSink()),
                        patch('lite3.server.control.service.STOP_BURSTS', 1)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = ControlService(environment='dev', dog_host='127.0.0.1',
                                      dog_state=receiver, clock=clock)
        self.assertTrue(self.control.status()['dog']['feedback']['standing'])
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_shared_dog_sequence(self, result):
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual([item.phase for item in result.results], ['completed', 'completed'])
        self.assertEqual(len({item.action_id for item in result.results}), 2)
        self.assertTrue(all(item.action_id for item in result.results))
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/stand-up-if-not')), 1)
        self.assertEqual(len(self.endpoint.bodies('dog/action/sequence')), 1)
        self.assertEqual(self.endpoint.bodies('dog/action'), [])
        self.assertEqual(len(self.endpoint.bodies('control/release')), 1)
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')

    def test_sync_sequence_uses_one_lease_and_one_preparation(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02) as client:
            result = client.run_sequence([DogAction('forward', duration=.05),
                                          DogAction('backward', duration=.05)],
                                         policy='completed_only', timeout=5)
        self.assert_shared_dog_sequence(result)

    def test_sync_crawl_reports_unverified_dispatch(self):
        with ManagedClient('http://127.0.0.1:8080', poll_interval=.005,
                           heartbeat_interval=.02) as client:
            result = client.toggle_crawl(timeout=5)
        self.assertEqual(result.phase, 'commanded_unverified', result)
        self.assertFalse(result.status.dog.crawl_action.verified)
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)
        self.assertFalse(self.control.status()['lease_active'])


if __name__ == '__main__':
    unittest.main()
