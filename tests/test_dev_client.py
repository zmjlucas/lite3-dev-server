"""SDK contract checks at the HTTP boundary; no robot connections."""
import io
from http.client import HTTPMessage
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from lite3_dev_server import Deg, DevClient, DevClientError


def protocol_headers(versions=('3',)):
    headers = HTTPMessage()
    for version in versions:
        headers.add_header('X-Lite3-Dev-Protocol', version)
    return headers


class HttpResponse(io.BytesIO):
    def __init__(self, body, versions=('3',)):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.headers = protocol_headers(versions)


def control_status(mode='hardware', lease_active=False, environment='dev', simulated=True):
    return {
        'mode': mode,
        'environment': environment,
        'estop': False,
        'safety_revision': 'safety-revision',
        'lease_active': lease_active,
        'dog': {
            'phase': 'disarmed', 'velocity': {'vx': 0, 'vy': 0, 'yaw': 0},
            'limits': {'vx': 0.2, 'vy': 0.1, 'yaw': 0.3, 'ttl': 0.5},
            'error': None, 'stop_verified': False, 'simulated': simulated,
            'motion_enabled': simulated, 'actions_enabled': False, 'speed_level': 'low',
            'capabilities': {
                'speed_levels': {'low': .5, 'medium': 1.3, 'high': 2.5},
                'max_duration': 10., 'max_sequence_actions': 128,
                'actions': {
                    'forward': {'axis': 'vx', 'sign': 1, 'max_speed': .5, 'speed_unit': 'm/s'},
                    'backward': {'axis': 'vx', 'sign': -1, 'max_speed': .5, 'speed_unit': 'm/s'},
                    'turn_left': {'axis': 'yaw', 'sign': -1, 'max_speed': .3, 'speed_unit': 'rad/s'},
                    'turn_right': {'axis': 'yaw', 'sign': 1, 'max_speed': .3, 'speed_unit': 'rad/s'},
                },
            },
            'feedback': {
                'observed': False, 'simulated': simulated, 'fresh': simulated,
                'age_s': 0.0 if simulated else None,
                'basic_state': 6 if simulated else None,
                'gait_state': 0 if simulated else None,
                'motion_state': 0 if simulated else None,
                'standing': simulated, 'motion_ready': simulated, 'reason': None,
            },
            'action': None,
        },
        'arm': {
            'motion_enabled': simulated, 'reason': 'Simulation' if simulated else None,
            'position_deg': dict(b=0, s=0, e=0, w=0, h=0) if simulated else None,
            'simulated': simulated,
        },
    }


def arm_operation():
    sample = {'position_deg': dict(b=1, s=2, e=3, w=4, h=5), 'sample_monotonic': 123.4}
    return {
        'operation_id': 'operation-1', 'phase': 'moving', 'reason': None,
        'joint': 'b', 'delta_deg': 0.5, 'speed_deg_s': 1,
        'observed_start': sample, 'observed_end': None,
        'targets_written': [dict(b=1.5, s=2, e=3, w=4, h=0)],
        'hold_status': 'not_needed', 'observed_stationary': None,
        'stop_verified': False,
    }


class Endpoint:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.response = None
        self.versions = ('3',)
        self.lease = 'opaque-lease'

    def open(self, request, timeout):
        body = json.loads(request.data) if request.data else None
        self.calls.append((request, body, timeout))
        if self.failure:
            raise self.failure
        if self.response is not None:
            return HttpResponse(self.response, self.versions)
        action = request.full_url.split('/api/', 1)[1]
        if action == 'control/acquire':
            value = {'lease': self.lease, 'status': control_status(lease_active=True)}
        else:
            value = control_status(lease_active=action in (
                'control/heartbeat', 'dog/stand-up', 'dog/velocity', 'arm/jog', 'dog/set-speed', 'dog/action',
            ))
        if action == 'dog/set-speed':
            value['dog']['speed_level'] = body['level']
        return HttpResponse(value, self.versions)


class DevClientTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = Endpoint()
        patcher = patch('lite3_dev_server._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = DevClient('http://127.0.0.1:8080/', timeout=0.75)

    def test_arm_state_exposes_full_joint_names_including_hand(self):
        self.endpoint.response = {
            'observed': True, 'position_deg': {'b': 1, 's': 2, 'e': 3, 'w': 4, 'h': -44.3},
            'motion_enabled': True, 'reason': None,
        }
        state = self.client.arm_state()
        self.assertEqual(state.position_deg.hand, -44.3)
        self.assertFalse(hasattr(state.position_deg, 'h'))
        self.assertFalse(hasattr(state, 'gripper_position_deg'))

    def test_control_protocol_rejects_pre_feedback_servers(self):
        self.endpoint.versions = ('2',)
        with self.assertRaises(DevClientError):
            self.client.status()
        self.endpoint.calls.clear()
        with self.assertRaises(DevClientError):
            self.client.acquire()
        self.assertEqual([call[0].full_url.split('/api/')[1] for call in self.endpoint.calls], ['status'])
        self.endpoint.versions = ('3',)
        self.assertEqual(self.client.status().mode, 'hardware')

    def test_direct_arm_operation_rejects_inconsistent_completed_feedback(self):
        target = {'b': 0, 's': 0, 'e': 0, 'w': 0, 'h': -45}
        operation = {'operation_id': 'arm-1', 'kind': 'hardware_targets', 'simulated': False,
                     'phase': 'completed', 'reason': None, 'duration': 1.,
                     'requested_targets': {'h': -45}, 'acceleration_deg_s2': 10.,
                     'target_position_deg': dict(target), 'commanded_position_deg': dict(target),
                     'tolerance_deg': 1., 'observed_position_deg': dict(target, h=-40),
                     'writes': 1, 'hold_status': 'unavailable', 'stop_verified': False}
        self.endpoint.response = operation
        with self.assertRaises(DevClientError):
            self.client.arm_operation('arm-1')
        operation['observed_position_deg']['h'] = -44.3
        self.assertEqual(self.client.arm_operation('arm-1').phase, 'completed')
        operation['requested_targets']['extra'] = 1
        with self.assertRaises(DevClientError):
            self.client.arm_operation('arm-1')
        del operation['requested_targets']['extra']
        operation['requested_targets']['b'] = 5
        operation['target_position_deg']['b'] = operation['commanded_position_deg']['b'] = 5
        operation.update(joint='h', delta_deg=-45, speed_deg_s=10)
        with self.assertRaises(DevClientError):
            self.client.arm_operation('arm-1')

    def test_set_speed_and_translation_payloads_share_owned_sequence(self):
        self.assertTrue(hasattr(self.client, 'set_speed'), 'direct SetSpeed API is required')
        self.client.acquire()
        self.client.set_speed('high')
        self.client.forward(duration=.4)
        self.client.backward(duration=.6)
        self.client.dog_action('turn_left')
        self.client.set_speed()
        requests = [call[1] for call in self.endpoint.calls if call[1] is not None
                    and not call[0].full_url.endswith('/api/control/acquire')]
        self.assertEqual(requests, [
            {'lease': 'opaque-lease', 'seq': 1, 'level': 'high'},
            {'lease': 'opaque-lease', 'seq': 2, 'name': 'forward', 'duration': .4},
            {'lease': 'opaque-lease', 'seq': 3, 'name': 'backward', 'duration': .6},
            {'lease': 'opaque-lease', 'seq': 4, 'name': 'turn_left', 'speed': .2, 'duration': 1.},
            {'lease': 'opaque-lease', 'seq': 5, 'level': 'low'},
        ])


    def test_commands_use_one_increasing_sequence_and_expected_units(self):
        self.client.timeout = 0.5
        self.client.acquire()
        self.assertEqual(self.endpoint.calls[-1][2], 0.5)
        self.client.stand()
        self.assertTrue(self.endpoint.calls[-1][0].full_url.endswith('/api/dog/stand-up'))
        self.client.velocity(vx=0.1, vy=-0.05, yaw=0.2, ttl=0.3)
        self.client.arm_jog('base', Deg(-1), speed=Deg(2))
        bodies = [call[1] for call in self.endpoint.calls if call[1] is not None
                  and not call[0].full_url.endswith('/api/control/acquire')]
        self.assertEqual(bodies, [
            {'lease': 'opaque-lease', 'seq': 1},
            {'lease': 'opaque-lease', 'seq': 2, 'vx': 0.1, 'vy': -0.05, 'yaw': 0.2, 'ttl': 0.3},
            {'lease': 'opaque-lease', 'seq': 3, 'joint': 'b', 'delta': -1, 'speed': 2, 'tolerance': 1},
        ])


    def start_call(self, operation):
        done = threading.Event()
        result = {'values': [], 'errors': []}
        def run():
            try:
                result['values'].append(operation())
            except Exception as error:
                result['errors'].append(error)
            finally:
                done.set()
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 2)
        return done, result


    def test_missing_incompatible_and_ambiguous_protocol_fail_without_retry(self):
        for versions in ((), ('1',), ('2',), ('',), ('3, 3',), ('3', '3'), ('2', '3')):
            with self.subTest(versions=versions):
                self.client.acquire()
                self.endpoint.versions = versions
                requests = len(self.endpoint.calls)
                try:
                    with self.assertRaises(DevClientError):
                        self.client.velocity(vx=0.1)
                    self.assertIsNone(self.client.lease)
                    self.assertEqual(len(self.endpoint.calls), requests + 1)
                finally:
                    self.endpoint.versions = ('3',)
                    self.client.release()

if __name__ == '__main__':
    unittest.main()
