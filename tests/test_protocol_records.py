"""Protocol record contracts shared by validation and public projection."""
from dataclasses import MISSING, fields
from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
import sys
import threading
from typing import Literal, Union, get_args, get_origin, get_type_hints
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.sdk import api, _records
from lite3.protocol import wire as _wire
from tests.test_dev_client import Endpoint, HttpResponse, arm_operation, control_status
from tests.test_control import TestClock, DatagramSink, hardware_service, prepare_dog
from lite3.server.control.service import ControlService
from lite3.server.camera.controller import CaptureController


class ProtocolRecordTests(unittest.TestCase):
    def test_sdk_accepts_numeric_translation_speeds_and_rejects_invalid_inputs(self):
        self.assertEqual(sdk.validate_dog_action('forward', speed=1.0).vx, 1.0)
        self.assertEqual(sdk.validate_dog_action('backward', speed=.75).vx, -.75)
        self.assertEqual(sdk.validate_dog_action('forward').vx, .1)
        self.assertEqual(sdk.validate_dog_action('forward', speed=0.0).vx, 0.0)
        for speed in (-.01, 1.01, float('nan'), float('inf'), True):
            with self.subTest(speed=speed), self.assertRaises(ValueError):
                sdk.DogAction('forward', speed=speed)
        sdk.validate_velocity(vx=-1.0)
        sdk.validate_velocity(vx=1.0)
        with self.assertRaises(ValueError):
            sdk.validate_velocity(vx=1.01)

    def test_server_speed_capabilities_match_sdk_translation_validation(self):
        service = ControlService(dog_host='127.0.0.1')
        self.addCleanup(service.close)
        status = _records.from_wire(api.ControlStatus, _records.control_status(service.status()))
        capabilities = status.dog.capabilities
        self.assertEqual(sdk.validate_dog_action('forward').vx, .1)
        self.assertEqual(capabilities.actions.forward.max_speed, 1.)
        self.assertEqual(sdk.validate_dog_action('backward', speed=.75, capabilities=capabilities,
                                                 limits=status.dog.limits).vx, -.75)
        self.assertEqual(sdk.validate_dog_action('forward', speed=1., capabilities=capabilities,
                                                 limits=status.dog.limits).vx, 1.)
        tighter = api.VelocityLimits(vx=.05, vy=.1, yaw=.3, ttl=.5)
        with self.assertRaises(ValueError):
            sdk.validate_dog_action('forward', capabilities=capabilities, limits=tighter)

    def test_record_definitions_match_wire_and_public_fields(self):
        definition_for = getattr(_records, 'record_definition', None)
        self.assertTrue(callable(definition_for), 'record definitions must describe validated public records')
        contracts = (
            (_wire.ControlStatus, api.ControlStatus),
            (_wire.DogStatus, api.DogStatus),
            (_wire.DogFeedback, api.DogFeedback),
            (_wire.DogActionStatus, api.DogActionStatus),
            (_wire.DogSequenceActionStatus, api.DogSequenceActionStatus),
            (_wire.DogSequenceStatus, api.DogSequenceStatus),
            (_wire.DogPostureStatus, api.DogPostureStatus),
            (_wire.DogAutonomousStatus, api.DogAutonomousStatus),
            (_wire.DogCrawlStatus, api.DogCrawlStatus),
            (_wire.DogActionCapability, api.DogActionCapability),
            (_wire.DogCapabilities, api.DogCapabilities),
            (_wire.ArmStatus, api.ArmStatus),
            (_wire.ArmCapabilities, api.ArmCapabilities),
            (_wire.ArmDiagnosticOperation, api.ArmDiagnosticOperation),
            (_wire.ArmHardwareOperation, api.ArmHardwareOperation),
            (_wire.ArmSample, api.ArmSample),
            (_wire.ArmCachedFeedback, api.ArmCachedFeedback),
            (_wire.ArmCommissioning, api.ArmCommissioning),
            (_wire.ObservedArmState, api.ObservedArmState),
            (_wire.UnobservedArmState, api.UnobservedArmState),
            (_wire.ArmGatewayReconnect, api.ArmGatewayReconnect),
            (_wire.CameraSource, api.CameraSource),
            (_wire.CameraSourceCatalog, api.CameraSourceCatalog),
            (_wire.CameraHealth, api.CameraHealth),
            (_wire.ErrorResponse, api.ErrorResponse),
            (_wire.AcquireResponse, api.AcquireResponse),
        )
        for wire_type, public_type in contracts:
            with self.subTest(record=public_type.__name__):
                definition = definition_for(public_type)
                all_fields = set(definition.required) | set(definition.optional)
                self.assertEqual(all_fields, set(wire_type.__annotations__))
                public_fields = {field.name: field for field in fields(public_type)}
                self.assertEqual(all_fields, set(public_fields))
                required = {name for name, field in public_fields.items()
                            if field.default is MISSING and field.default_factory is MISSING}
                defaulted = {'observed'} if public_type is api.UnobservedArmState else set()
                self.assertEqual(set(definition.required), required | defaulted)
                required_wire = getattr(wire_type, '__required_keys__', None)
                if required_wire is not None:
                    self.assertEqual(set(definition.required), set(required_wire))
                wire_hints = get_type_hints(wire_type)
                public_hints = get_type_hints(public_type)
                checks = dict(definition.required, **definition.optional)
                for name, check in checks.items():
                    annotation = wire_hints[name]
                    arguments = get_args(annotation)
                    nullable = get_origin(annotation) is Union and type(None) in arguments
                    if nullable:
                        check(None, name)
                        candidates = tuple(item for item in arguments if item is not type(None))
                        if len(candidates) == 1:
                            annotation = candidates[0]
                    else:
                        with self.assertRaises(ValueError, msg='{}.{}, null'.format(public_type.__name__, name)):
                            check(None, name)
                    if get_origin(annotation) is Literal and public_type is not api.DogActionCapability:
                        for choice in get_args(annotation):
                            check(choice, name)
                        with self.assertRaises(ValueError, msg='{}.{}, literal'.format(public_type.__name__, name)):
                            check('__unsupported__', name)
                        public_annotation = public_hints[name]
                        public_args = get_args(public_annotation)
                        if get_origin(public_annotation) is Union:
                            remaining = tuple(item for item in public_args if item is not type(None))
                            if len(remaining) == 1:
                                public_annotation = remaining[0]
                        if get_origin(public_annotation) is Literal and name != 'joint':
                            self.assertEqual(set(get_args(annotation)), set(get_args(public_annotation)))
        position = _records.from_wire(api.ArmPosition, {'b': 1, 's': 2, 'e': 3, 'w': 4, 'h': 5})
        self.assertEqual((position.base, position.shoulder, position.elbow, position.wrist, position.hand),
                         (1, 2, 3, 4, 5))
        self.assertEqual(_records.to_wire(position), {'b': 1, 's': 2, 'e': 3, 'w': 4, 'h': 5})

    def test_status_preserves_additive_fields_and_hardware_null_precedence(self):
        validate = getattr(_records, 'control_status', None)
        self.assertTrue(callable(validate), 'status validation belongs to the record module')
        response = control_status()
        response['dog']['future_capability'] = {'value': 3}
        response['arm']['operation'] = arm_operation()
        response['arm']['hardware_operation'] = None
        validated = validate(response)
        public = _records.from_wire(api.ControlStatus, validated)
        self.assertEqual(validated['dog']['future_capability'], {'value': 3})
        self.assertFalse(hasattr(public.dog, 'future_capability'))
        self.assertIsNone(validated['arm']['operation'])
        self.assertIsNone(public.arm.operation)

        absent = control_status()
        self.assertIsNone(_records.from_wire(api.ControlStatus, validate(absent)).dog.raw_velocity_ready)
        absent['dog']['raw_velocity_ready'] = None
        with self.assertRaises(ValueError):
            validate(absent)

    def test_measured_dog_feedback_is_available_as_typed_sdk_records(self):
        response = control_status()
        feedback = response['dog']['feedback']
        feedback.update(orientation_deg={'roll': 12.5, 'pitch': -3.25, 'yaw': 90.0},
                        angular_velocity_rad_s={'roll': 0.1, 'pitch': -0.2, 'yaw': 0.3},
                        velocity_world={'vx': 0.7, 'vy': -0.3, 'yaw': 0.12},
                        velocity_body={'vx': -0.5, 'vy': 0.4, 'yaw': -0.11})
        public = _records.from_wire(api.ControlStatus, _records.control_status(response))
        self.assertTrue(hasattr(public.dog.feedback, 'orientation_deg'))
        self.assertEqual((public.dog.feedback.orientation_deg.roll,
                          public.dog.feedback.angular_velocity_rad_s.pitch), (12.5, -0.2))
        self.assertEqual((public.dog.feedback.velocity_world.vx,
                          public.dog.feedback.velocity_body.yaw), (0.7, -0.11))

    def test_unobserved_arm_records_apply_hardware_precedence(self):
        arm = control_status()['arm']
        arm.update(observed=False, operation=arm_operation(), hardware_operation=None,
                   capabilities={'joints': ['b'], 'asynchronous': True,
                                 'stop_verified': False, 'gripper_feedback': True},
                   hardware_capabilities={'joints': ['e'], 'asynchronous': True,
                                          'stop_verified': False, 'gripper_feedback': True})
        for validate in (_records.arm_state, _records.arm_reconnect):
            with self.subTest(validator=validate.__name__):
                result = validate(deepcopy(arm))
                self.assertIsNone(result['operation'])
                self.assertEqual(result['capabilities']['joints'], ['e'])

    def test_completed_hardware_evidence_ignores_additive_position_fields(self):
        target = {'b': 0, 's': 0, 'e': 0, 'w': 0, 'h': -45}
        operation = {'operation_id': 'arm-1', 'kind': 'hardware_targets', 'simulated': False,
                     'action_started': True, 'timeout_s': 30.,
                     'phase': 'completed', 'reason': None, 'interpolation': None,
                     'requested_targets': {'h': -45}, 'acceleration_deg_s2': 10.,
                     'target_position_deg': dict(target, future_field=123),
                     'commanded_position_deg': dict(target), 'tolerance_deg': 1.,
                     'observed_position_deg': dict(target), 'observed_moving': False, 'writes': 1,
                     'hold_status': 'unavailable', 'stop_verified': False}
        try:
            accepted = _records.arm_operation(operation)
        except ValueError as error:
            self.fail('additive position fields must be accepted: {}'.format(error))
        self.assertEqual(accepted['phase'], 'completed')
        operation['commanded_position_deg']['h'] = -40
        self.assertEqual(_records.arm_operation(operation)['commanded_position_deg']['h'], -40)
        operation['observed_position_deg']['e'] = 10
        with self.assertRaises(ValueError):
            _records.arm_operation(operation)

    def test_arm_operation_lookup_rejects_a_different_operation_id(self):
        endpoint = Endpoint()
        endpoint.response = arm_operation()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            with self.assertRaises(sdk.DevClientError):
                client.arm_operation('unrelated')

    def test_malformed_old_reply_cannot_forget_a_new_lease(self):
        endpoint = Endpoint()
        started, release = threading.Event(), threading.Event()
        errors = []
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            original = endpoint.open

            def gated(request, timeout):
                if threading.current_thread().name == 'stale-status':
                    started.set()
                    if not release.wait(2):
                        raise AssertionError('stale response was not released')
                    return HttpResponse({})
                return original(request, timeout)

            endpoint.open = gated

            def read_old_status():
                try:
                    client.status()
                except Exception as error:
                    errors.append(error)

            worker = threading.Thread(target=read_old_status, name='stale-status')
            worker.start()
            try:
                self.assertTrue(started.wait(1))
                client.release()
                endpoint.lease = 'new-lease'
                client.acquire()
            finally:
                release.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], sdk.DevClientError)
            self.assertEqual(client.lease, 'new-lease')
            endpoint.response = {}
            with self.assertRaises(sdk.DevClientError):
                client.dog_action_status('unknown')
            self.assertEqual(client.lease, 'new-lease')

    def test_declared_speed_units_match_validated_capabilities(self):
        declared = set(get_args(get_type_hints(api.DogActionCapability)['speed_unit']))
        wire_declared = set(get_args(get_type_hints(_wire.DogActionCapability)['speed_unit']))
        accepted = set()
        for action in ('forward', 'turn_left'):
            for unit in ('m/s', 'rad/s', 'Rad/s', 'invalid'):
                response = control_status()
                response['dog']['capabilities']['actions'][action]['speed_unit'] = unit
                try:
                    _records.control_status(response)
                except ValueError:
                    continue
                accepted.add(unit)
        self.assertEqual(declared, {'m/s', 'rad/s'})
        self.assertEqual(wire_declared, declared)
        self.assertEqual(accepted, declared)

    def test_preflight_accepts_turns_with_the_execution_default(self):
        wire = control_status(lease_active=True)
        wire['dog']['phase'] = 'ready'
        wire['dog']['actions_enabled'] = True
        status = _records.from_wire(api.ControlStatus, _records.control_status(wire))
        for name in ('turn_left', 'turn_right'):
            with self.subTest(name=name):
                result = sdk.check_preflight(status, 'dog/action', 'hardware', owns_lease=True,
                                             parameters=sdk.DogAction(name))
                self.assertTrue(result.ok, result.reasons)

    def test_direct_default_jog_sends_one_degree_per_second(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            client.arm_jog('elbow', sdk.Deg(1))
        self.assertEqual(endpoint.calls[-1][1]['speed'], 1.0)

    def test_public_jog_validator_uses_one_degree_per_second_by_default(self):
        capabilities = sdk.ArmCapabilities(joints=['elbow'], asynchronous=True,
                                           stop_verified=False, gripper_feedback=True,
                                           max_delta_deg=sdk.ArmJointValues(elbow=10.0))
        with self.assertRaises(ValueError):
            sdk.validate_arm_jog('elbow', 6.0, capabilities=capabilities)

    def test_invalid_jog_preserves_lease_and_next_sequence(self):
        endpoint = Endpoint()
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            with self.assertRaises(ValueError):
                client.arm_jog('elbow', sdk.Deg(1), speed=sdk.Rad(1))
            self.assertEqual(client.lease, 'opaque-lease')
            client.arm_jog('elbow', sdk.Deg(1))
        motions = [call[1] for call in endpoint.calls if call[0].full_url.endswith('/api/arm/jog')]
        self.assertEqual(len(motions), 1)
        self.assertEqual(motions[0]['seq'], 1)

    def test_low_level_request_types_are_no_longer_public(self):
        for name in ('AcquireRequest', 'LeaseRequest', 'MotionRequest', 'StopRequest', 'ResetRequest',
                     'VelocityRequest', 'DogActionRequest', 'DogActionStatusRequest',
                     'ArmJogRequest', 'ArmOperationRequest', 'ArmActionRequest'):
            with self.subTest(name=name):
                self.assertFalse(hasattr(sdk, name))
                self.assertFalse(hasattr(api, name))

    def test_shared_dog_requests_match_sdk_and_control_service(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/protocol_contract.json').read_text())
        for action in fixture['dog_actions']:
            with self.subTest(name=action['name']):
                endpoint = Endpoint()
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    client = sdk.DevClient('http://127.0.0.1:8080')
                    client.acquire()
                    client.dog_action(action['name'], duration=action['duration'])
                body = endpoint.calls[-1][1]
                self.assertEqual({key: value for key, value in body.items() if key not in ('lease', 'seq')},
                                 action['wire'])

                clock = TestClock()
                service = hardware_service(clock)
                try:
                    with patch('lite3.server.control.service.socket.socket', return_value=DatagramSink()):
                        lease = service.dispatch('control/acquire', {'owner': 'contract-test'})['lease']
                        prepare_dog(service, clock, lease)
                        status = service.dispatch('dog/action', dict(action['wire'], lease=lease, seq=2))
                        self.assertEqual(status['dog']['action']['name'], action['name'])
                        self.assertEqual(status['dog']['action']['phase'], 'running')
                finally:
                    service.close()

    def test_shared_camera_catalog_matches_sdk_and_server(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/protocol_contract.json').read_text())
        options = Namespace(source='v4l2', device='/dev/video4', wide_angle_host=None, depth=False, serial=None)
        detected = [dict(fixture['camera_catalog']['sources'][0], kind='sxw', pixel_format='MJPG')]
        controller = CaptureController(options, discover=lambda: detected)
        try:
            catalog = controller.catalog()
            self.assertEqual(catalog, fixture['camera_catalog'])
            record = _records.from_wire(api.CameraSourceCatalog, _records.camera_sources(catalog))
            self.assertEqual(record.sources[0].id, 'camera-one')
            self.assertEqual(record.sources[0].kind, 'arm')
        finally:
            controller.shutdown()


if __name__ == '__main__':
    unittest.main()
