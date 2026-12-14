"""Offline SDK rules and guarded requests, without a robot connection."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.arm.gateway import ArmGateway
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.application import ControlApplication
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

    def client(self):
        return sdk.DevClient('http://127.0.0.1:8080')

    def test_velocity_preflight_requires_current_motion_ready_feedback(self):
        client = self.client()
        status = client.acquire('preflight-feedback').status
        feedback = replace(status.dog.feedback, motion_ready=False, gait_state=0)
        dog = replace(status.dog, phase='ready', raw_velocity_ready=True, feedback=feedback)
        decision = sdk.check_preflight(replace(status, dog=dog), 'dog/velocity', 'hardware', owns_lease=True)
        self.assertFalse(decision.ok)
        self.assertIn('dog_not_ready', [reason.code for reason in decision.reasons])

    def test_reserved_control_blocks_acquisition_before_post(self):
        self.service.dispatch('deployment/reserve', {})
        client = self.client()
        result = client.preflight('acquire')
        self.assertFalse(result.ok)
        with self.assertRaises(sdk.PreflightError) as error:
            client.acquire()
        self.assertIn('deployment_reserved', [reason.code for reason in error.exception.result.reasons])
        self.assertEqual(self.endpoint.calls, [('status', None), ('status', None)])
        self.assertIsNone(client.lease)

    def test_rejected_acquisition_releases_only_the_returned_lease(self):
        returned = []

        def changed_status(action, value):
            if action == 'control/acquire':
                returned.append(value['lease'])
                value['status']['estop'] = True
            return value

        self.endpoint.transform = changed_status
        client = self.client()
        with self.assertRaises(sdk.PreflightError) as error:
            client.acquire()
        self.assertEqual([reason.code for reason in error.exception.result.reasons], ['estop_latched'])
        self.assertEqual(self.endpoint.calls[-1], ('control/release', {'lease': returned[0]}))
        self.assertFalse(self.service.status()['lease_active'])
        self.assertIsNone(client.lease)

    def test_expired_lease_stops_motion_before_submission(self):
        client = self.client()
        client.acquire()
        self.clock.advance(5)
        self.endpoint.calls.clear()
        with self.assertRaises(sdk.PreflightError) as error:
            client.stand_up()
        self.assertIn('lease_required', [reason.code for reason in error.exception.result.reasons])
        self.assertEqual(self.endpoint.calls, [('status', None)])
        self.assertIsNone(client.lease)

    def test_readonly_status_tracks_gateway_closure_without_opening_serial(self):
        gateway = ArmGateway('/dev/testR5')
        self.addCleanup(gateway.close)
        service = control.ControlService(mode='readonly', dog_enabled=False)
        self.addCleanup(service.close)
        self.endpoint.service = ControlApplication(service, gateway)
        client = self.client()
        before = client.status().arm
        self.assertIs(before.closed, False)
        self.assertFalse(before.connected)
        gateway.close()
        after = client.status().arm
        self.assertIs(after.closed, True)
        self.assertIsNone(after.cached_feedback)
        self.assertFalse(after.motion_enabled)

    def test_idle_elasticity_capability_survives_typed_preflight(self):
        gateway = ArmMotionGateway('/dev/testR5')
        service = control.ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(service.close)
        self.endpoint.service = service
        client = self.client()
        status = client.acquire('elasticity-preflight').status
        self.assertIsNone(status.arm.elasticity_operation)
        action = 'arm/adaptive-elasticity'
        for result in (sdk.check_preflight(status, action, 'hardware', owns_lease=True),
                       client.preflight(action, status=status), client.preflight(action)):
            self.assertTrue(result.ok, result.reasons)
        caps = replace(status.arm.capabilities, adaptive_elasticity_supported=False)
        restricted = replace(status, arm=replace(status.arm, capabilities=caps))
        result = client.preflight(action, status=restricted)
        self.assertEqual([reason.code for reason in result.reasons], ['capability_unavailable'])


if __name__ == '__main__':
    unittest.main()
