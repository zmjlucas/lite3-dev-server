"""Public action timeouts and terminal feedback at the SDK boundary."""
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.protocol.requests import request_body
from lite3.sdk._public_types import _wire_action
from tests.test_dev_client import Endpoint, HttpResponse, control_status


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

    def test_policies_can_select_each_new_outcome(self):
        for phase, flag in (('failed', sdk.FAILED), ('timed_out', sdk.TIMED_OUT)):
            self.assertTrue(sdk.Allow(flag).allows(phase))
            self.assertFalse(sdk.Disallow(flag).allows(phase))
            self.assertTrue(sdk.Disallow(sdk.CANCELLED | sdk.FAULT).allows(phase))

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
            client.arm_jog('base', sdk.Deg(1), timeout=.75)
            self.assertEqual(endpoint.calls[-1][1]['timeout'], .75)
            client.arm_action(sdk.ArmTargets(base=sdk.Deg(1)), timeout=1.5)
            self.assertEqual(endpoint.calls[-1][1]['timeout'], 1.5)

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
