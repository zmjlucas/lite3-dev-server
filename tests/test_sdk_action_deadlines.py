"""Public action timeouts and terminal feedback at the SDK boundary."""
import threading
import time
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.protocol.requests import request_body
from lite3.sdk._public_types import _wire_action
from lite3.server.arm.motion import ArmMotionGateway
from tests.test_continuous_managed import ControlEndpoint
from tests.test_control import DatagramSink, hardware_service
from tests.test_dev_client import Endpoint, HttpResponse, control_status
from tests.test_dog_state import state_packet
from tests.test_r5_full_control import FakeTransport


class ActionDeadlineTests(unittest.TestCase):
    def test_actions_validate_and_preserve_timeout(self):
        for action_type, args in (
            (sdk.ArmAction, (sdk.ArmTargets(base=sdk.Deg(1)),)), (sdk.ArmJog, ('elbow', sdk.Deg(1))),
            (sdk.DogAction, ('forward',)), (sdk.DogPosture, ('standUp',)), (sdk.StandStill, (1,)),
            (sdk.Stall, (1,)), (sdk.SetAutonomous, (True,)), (sdk.SetAdaptiveElasticity, (True,)),
            (sdk.SetHolding, (False,)), (sdk.ToggleCrawl, ()),
        ):
            with self.subTest(action=action_type.__name__):
                self.assertEqual(_wire_action(action_type(*args, timeout=.75)).timeout, .75)
                for invalid in (0, -1, True, float('inf'), float('nan')):
                    with self.assertRaises(ValueError):
                        action_type(*args, timeout=invalid)

    def test_invalid_strict_setting_preserves_relaxed_timeout_handling(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        for invalid in (0, 1, None, 'false'):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                sdk.set_default_strict(invalid)
        client = sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=None)
        self.addCleanup(client.close)
        result = client.run(sdk.Stall(.02, timeout=.002))
        self.assertEqual(result.phase, 'timed_out')
        self.assertEqual(result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)

    def test_dog_timing_fields_on_single_and_batched_requests(self):
        item = {'name': 'forward', 'duration': 2, 'timeout': 1.5, 'preparation_timeout': 7}
        direct = dict(item, lease='owned', seq=1)
        batch = dict(lease='owned', seq=2, actions=[item])
        self.assertEqual(request_body('dog/action', direct), direct)
        self.assertEqual(request_body('dog/action/sequence', batch), batch)

    def test_direct_dog_and_arm_requests_serialize_server_timeouts(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            client.dog_action('forward', timeout=.4, preparation_timeout=2)
            self.assertEqual(endpoint.calls[-1][1]['timeout'], .4)
            self.assertEqual(endpoint.calls[-1][1]['preparation_timeout'], 2)
            client.arm_jog('base', sdk.Deg(1), timeout=.75, preparation_timeout=3)
            self.assertEqual(endpoint.calls[-1][1]['timeout'], .75)
            self.assertEqual(endpoint.calls[-1][1]['preparation_timeout'], 3)
            client.arm_action(sdk.ArmTargets(base=sdk.Deg(1)), timeout=1.5, preparation_timeout=.5)
            self.assertEqual(endpoint.calls[-1][1]['timeout'], 1.5)
            self.assertEqual(endpoint.calls[-1][1]['preparation_timeout'], .5)
            client.toggle_adaptive_elasticity(True, preparation_timeout=.25)
            self.assertEqual(endpoint.calls[-1][1]['preparation_timeout'], .25)

    def test_direct_wait_returns_a_preparation_timeout_and_keeps_the_lease(self):
        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        control = hardware_service(time.monotonic, gateway)
        self.addCleanup(control.close)
        self.addCleanup(transport.read_release.set)
        with patch('lite3.sdk._client.build_opener', return_value=ControlEndpoint(control)), \
                patch('lite3.server.control.service.socket.socket', return_value=DatagramSink()):
            with sdk.DevClient('http://127.0.0.1:8080') as client:
                lease = client.acquire().lease
                state = client.arm_jog('base', sdk.Deg(5), preparation_timeout=.01)
                identifier = state.arm.hardware_operation.operation_id
                result = client.wait_arm_operation(identifier, timeout=.25, poll_interval=.002)
                self.assertEqual((result.phase, result.reason), ('timed_out', 'preparation_timeout'))
                self.assertFalse(result.action_started)
                self.assertEqual(client.lease, lease)
                self.assertTrue(client.heartbeat().lease_active)
                self.assertEqual(transport.targets, [])

    @patch('lite3.server.control.service.socket.socket', return_value=DatagramSink())
    def test_managed_arm_preparation_timeout_keeps_the_standing_hold(self, _socket):
        offset = 0.

        def clock():
            return time.monotonic() + offset

        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', clock=clock, transport=transport)
        control = hardware_service(clock, gateway)
        self.addCleanup(control.close)
        self.addCleanup(transport.read_release.set)

        class EndpointWithFeedback(ControlEndpoint):
            def open(self, request, timeout):
                nonlocal offset
                if request.full_url.endswith('/arm/action'):
                    # The server starts its preparation timer after the request arrives.
                    time.sleep(.005)
                if control.status()['dog']['phase'] in ('preparing', 'stopping'):
                    offset += .21
                control._dog_state._accept_datagram(state_packet(), ('127.0.0.1', 50000))
                control._tick()
                return super().open(request, timeout)

        endpoint = EndpointWithFeedback(control)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=None, preparation_timeout=.05,
                                   cleanup_timeout=.5, poll_interval=.002) as client:
                self.assertEqual(client.run(sdk.SetHolding(True)).phase, 'completed')
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.ArmAction(sdk.ArmTargets(base=sdk.Deg(45)), timeout=2))
                result = caught.exception.result
                self.assertEqual((result.phase, result.operation.phase), ('timed_out', 'timed_out'))
                self.assertEqual(result.reason_code, sdk.ReasonCode.PREPARATION_TIMEOUT)
                self.assertEqual(result.action_id, result.operation.operation_id)
                self.assertTrue(0 < endpoint.bodies('arm/action')[0]['preparation_timeout'] < .05)
                self.assertEqual(endpoint.bodies('control/release'), [])
                self.assertTrue(control.status()['lease_active'])
                self.assertEqual(control.status()['dog']['phase'], 'ready')
                self.assertEqual(transport.targets, [])
                transport.read_release.set()
                self.assertEqual(client.run(sdk.ArmJog('base', sdk.Deg(0))).phase, 'completed')
                self.assertEqual(len(endpoint.bodies('control/acquire')), 1)
                self.assertTrue(0 < endpoint.bodies('arm/jog')[0]['preparation_timeout'] < .05)
        self.assertEqual(len(endpoint.bodies('control/release')), 1)

    def test_dog_timeout_preserves_stage_reason_and_forgets_revoked_lease(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            action = dict(id='action-1', name='forward', speed=.2, duration=2., phase='timed_out',
                          remaining_s=1.5, reason='action_timeout')
            endpoint.response = control_status(lease_active=False)
            endpoint.response['dog'].update(action=action, sequence=dict(id='batch-1', phase='timed_out',
                                                                        actions=[action], zeroed_at=None))
            status = client.status()
            self.assertEqual(status.dog.sequence.actions[0].reason, 'action_timeout')
            self.assertIsNone(client.lease)

    def test_motion_reconnect_and_failed_derived_jog_retain_evidence(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            endpoint.response = dict(connected=False, reconnect_required=False, motion_enabled=True, reason=None)
            self.assertTrue(client.arm_reconnect().motion_enabled)
            endpoint.response = dict(operation_id='jog-1', kind='hardware_targets', simulated=False,
                                     phase='failed', reason='Elbow target exceeds the limit', interpolation='quintic',
                                     requested_targets={}, acceleration_deg_s2=10., target_position_deg=None,
                                     commanded_position_deg=None, tolerance_deg=1.,
                                     observed_position_deg=dict(b=0, s=0, e=90, w=0, h=0), observed_moving=False,
                                     writes=0, hold_status='not_needed', stop_verified=False,
                                     action_started=True, timeout_s=4., joint='e', delta_deg=10., speed_deg_s=1.)
            result = client.arm_operation('jog-1')
            self.assertEqual(result.phase, 'failed')
            self.assertEqual(result.observed_position_deg.elbow, 90.)
            self.assertIsNone(result.target_position_deg)

    def test_default_direct_wait_observes_fallback_after_server_action_deadline(self):
        position = dict(b=2, s=0, e=0, w=0, h=0)
        operation = dict(operation_id='action-1', kind='hardware_targets', simulated=False,
                         phase='moving', reason=None, interpolation='quintic', requested_targets={'b': 2},
                         acceleration_deg_s2=10., target_position_deg=position, commanded_position_deg=None,
                         tolerance_deg=1., observed_position_deg=position, observed_moving=True,
                         writes=0, hold_status='not_needed', stop_verified=False, action_started=True, timeout_s=48.)
        clock = [0.]

        def advance(delay):
            clock[0] += delay

        def respond(request, timeout):
            self.assertLessEqual(timeout, .5)
            phase = 'completed' if clock[0] >= 49 else 'moving'
            return HttpResponse(dict(operation, phase=phase))

        endpoint = Endpoint()
        endpoint.open = respond
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch('lite3.sdk._client.time.monotonic', side_effect=lambda: clock[0]), \
                patch('lite3.sdk._client.time.sleep', side_effect=advance):
            client = sdk.DevClient('http://127.0.0.1:8080', timeout=.5)
            result = client.wait_arm_operation('action-1', poll_interval=7)
        self.assertEqual(result.phase, 'completed')
        self.assertTrue(result.observed_moving)
        self.assertEqual(result.writes, 0)
