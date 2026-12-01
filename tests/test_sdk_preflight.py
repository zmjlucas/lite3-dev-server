"""Offline SDK rules and guarded requests, without a robot connection."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
import control
from test_dev_client import Response
from tests.test_control import Clock


class ServiceEndpoint:
    """Exercise the real control state machine through the client's HTTP boundary."""
    def __init__(self, service):
        self.service = service
        self.calls = []
        self.transform = lambda action, value: value

    def open(self, request, timeout):
        action = request.full_url.split('/api/', 1)[1]
        body = json.loads(request.data) if request.data else None
        self.calls.append((action, body))
        value = self.service.status() if action == 'status' else self.service.dispatch(action, body)
        return Response(self.transform(action, value))


class GuardedClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.service = control.ControlService(environment='dev', simulate=True, clock=self.clock)
        self.addCleanup(self.service.close)
        self.endpoint = ServiceEndpoint(self.service)
        patcher = patch(sdk.DevClient.__module__ + '.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self, target='simulation'):
        return sdk.DevClient('http://127.0.0.1:8080', target=target)

    def prepare(self, client):
        client.stand()
        self.service._tick()
        for elapsed in (1.5, 1.5, 1.5, .5, .21, .21, .21):
            self.clock.advance(elapsed)
            client.heartbeat()
            self.service._tick()

    def test_target_mismatch_preflight_and_acquire_never_submit_control(self):
        client = self.client('hardware')
        result = client.preflight('acquire')
        self.assertFalse(result['ok'])
        with self.assertRaises(sdk.PreflightError) as error:
            client.acquire()
        self.assertFalse(error.exception.result['ok'])
        self.assertIsNone(error.exception.status)
        self.assertIsNone(error.exception.code)
        self.assertEqual(self.endpoint.calls, [('status', None), ('status', None)])
        self.assertIsNone(client.lease)


if __name__ == '__main__':
    unittest.main()
