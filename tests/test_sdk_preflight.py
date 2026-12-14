"""Offline SDK rules and guarded requests, without a robot connection."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.control import service as control
from test_dev_client import HttpResponse
from tests.test_control import TestClock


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
        return HttpResponse(self.transform(action, value))


class GuardedClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.service = control.ControlService(environment='dev', dog_host='127.0.0.1', clock=self.clock)
        self.addCleanup(self.service.close)
        self.endpoint = ServiceEndpoint(self.service)
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self, target='hardware'):
        return sdk.DevClient('http://127.0.0.1:8080', target=target)

    def prepare(self, client):
        client.stand_up()
        self.service._tick()
        for elapsed in (1.5, 1.5, 1.5, .5, .21, .21, .21):
            self.clock.advance(elapsed)
            client.heartbeat()
            self.service._tick()

    def test_velocity_preflight_requires_current_motion_ready_feedback(self):
        client = self.client()
        status = client.acquire('preflight-feedback').status
        feedback = replace(status.dog.feedback, motion_ready=False, gait_state=0)
        dog = replace(status.dog, phase='ready', raw_velocity_ready=True, feedback=feedback)
        decision = sdk.check_preflight(replace(status, dog=dog), 'dog/velocity', 'hardware', owns_lease=True)
        self.assertFalse(decision.ok)
        self.assertIn('dog_not_ready', [reason.code for reason in decision.reasons])

    def test_target_mismatch_preflight_and_acquire_never_submit_control(self):
        def wrong_transport(action, value):
            if action == 'status':
                value['dog']['simulated'] = True
            return value
        self.endpoint.transform = wrong_transport
        client = self.client('hardware')
        result = client.preflight('acquire')
        self.assertFalse(result.ok)
        with self.assertRaises(sdk.PreflightError) as error:
            client.acquire()
        self.assertFalse(error.exception.result.ok)
        self.assertIsNone(error.exception.status)
        self.assertIsNone(error.exception.code)
        self.assertEqual(self.endpoint.calls, [('status', None), ('status', None)])
        self.assertIsNone(client.lease)
        for component in ('dog', 'arm', 'feedback'):
            with self.subTest(component=component):
                def wrong_default_transport(action, value):
                    if action == 'status':
                        source = value['dog']['feedback'] if component == 'feedback' else value[component]
                        source['simulated'] = True
                    return value
                self.endpoint.transform = wrong_default_transport
                self.endpoint.calls.clear()
                default_client = self.client(None)
                with self.assertRaises(sdk.DevClientError):
                    default_client.acquire()
                self.assertEqual(self.endpoint.calls, [('status', None)])
                self.assertIsNone(default_client.lease)


if __name__ == '__main__':
    unittest.main()
