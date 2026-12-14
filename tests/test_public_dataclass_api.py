"""Public SDK contracts against the hardware control service."""
import asyncio
from dataclasses import fields, is_dataclass, replace
from pathlib import Path
import sys
from typing import get_args, get_type_hints
import unittest
from unittest.mock import patch
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.protocol import wire as _wire
from lite3.server.control.service import ControlService
from lite3.server.control.application import ControlApplication
from tests.test_continuous_managed import ControlEndpoint
from tests.test_r5_full_control import initialized_gateway


class PublicDataclassTests(unittest.TestCase):
    def setUp(self):
        self.gateway, self.transport = initialized_gateway()
        for patcher in (patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001),
                        patch('lite3.server.arm.motion.UPDATE_INTERVAL', .005)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = ControlService(environment='dev', dog_enabled=False, arm_gateway=self.gateway)
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(ControlApplication(self.control, self.gateway))
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        warning_context = warnings.catch_warnings()
        warning_context.__enter__()
        self.addCleanup(warning_context.__exit__, None, None, None)
        warnings.simplefilter('ignore', UserWarning)

    def test_duration_free_target_reaches_service_as_one_command(self):
        self.transport.targets.clear()
        targets = sdk.ArmTargets(shoulder=sdk.Deg(-60), elbow=sdk.Deg(45))
        try:
            sdk.ArmAction(targets, speed=sdk.Deg(10), acceleration=sdk.Deg(10))
        except TypeError as error:
            self.fail('The SDK action must not require duration: {}'.format(error))
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            client.acquire('direct-target')
            try:
                status = client.arm_action(targets, speed=sdk.Deg(10), acceleration=sdk.Deg(10))
            except TypeError as error:
                self.fail('The SDK must accept an arm action without duration: {}'.format(error))
            operation = client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=2, poll_interval=.005)
            body = self.endpoint.bodies('arm/action')[-1]
        self.assertEqual(operation.phase, 'completed')
        self.assertEqual({key: value for key, value in body.items() if key not in ('lease', 'seq')},
                         {'targets': {'s': -60., 'e': 45.}, 'speed': 10., 'acceleration': 10., 'tolerance': 5.,
                          'timeout': 30., 'completion_frequency': 20.})
        self.assertEqual(self.transport.targets, [({'b': 0., 's': -60., 'e': 45., 'w': 0., 'h': 0.},
                                                   10., 10.)])

    def test_direct_partial_target_and_jog_use_full_names_and_dataclass_results(self):
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            acquired = client.acquire('public-contract')
            self.assertTrue(is_dataclass(acquired))
            status = client.arm_action(sdk.ArmTargets(base=sdk.Deg(10), hand=sdk.Deg(-3)),
                                       speed=sdk.Deg(359), acceleration=sdk.Deg(100000))
            self.assertEqual(self.endpoint.bodies('arm/action')[-1]['targets'], {'b': 10, 'h': -3})
            client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=2, poll_interval=.005)
            status = client.arm_jog('elbow', sdk.Deg(2), speed=sdk.Deg(359), acceleration=sdk.Deg(100000))
            client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=2, poll_interval=.005)
            self.assertEqual(self.endpoint.bodies('arm/jog')[-1]['joint'], 'e')
            observed = client.arm_state()
            self.assertEqual(observed.position_deg.elbow, 2)
            self.assertEqual(observed.position_deg.hand, -3)
            feedback = {'position_deg': dict(self.transport.position), 'moving': False, 'observed': True,
                        'motion_enabled': True, 'reason': None}
            with patch.object(self.transport, 'read_state', return_value=feedback):
                status = client.arm_action(sdk.ArmTargets(hand=sdk.Deg(3)),
                                           speed=sdk.Deg(359), acceleration=sdk.Deg(100000),
                                           interpolation='quintic')
                result = client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=1, poll_interval=.005)
            self.assertEqual(result.phase, 'failed')
            self.assertEqual(result.observed_position_deg.hand, -3)

    def test_legacy_joint_and_mapping_targets_are_rejected_before_request(self):
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            with self.assertRaises((TypeError, ValueError)):
                client.arm_action({'b': sdk.Deg(1)})
            with self.assertRaises((TypeError, ValueError)):
                client.arm_jog('e', sdk.Deg(1))
        self.assertEqual(self.endpoint.calls, [])
        with self.assertRaises((TypeError, ValueError)):
            sdk.ArmJog('e', sdk.Deg(1))
        with self.assertRaises((TypeError, ValueError)):
            sdk.ArmAction({'b': sdk.Deg(1)})

    def test_managed_results_and_observations_contain_nested_dataclasses(self):
        self.transport.targets.clear()
        async def exercise():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as client:
                result = await client.run(sdk.ArmAction(sdk.ArmTargets(shoulder=sdk.Deg(5)),
                                                        speed=sdk.Deg(359), acceleration=sdk.Deg(100000),
                                                        tolerance=sdk.Deg(2), interpolation='quintic', timeout=2))
                self.assertEqual(result.phase, 'completed', result)
                self.assertEqual(result.operation.interpolation, 'quintic')
                self.assertTrue(is_dataclass(result.status))
                self.assertEqual(result.operation.target_position_deg.shoulder, 5)
                state = await client.get_arm_state()
                self.assertTrue(is_dataclass(state))
                self.assertEqual(state.position_deg.shoulder, 5)
                operation = await client.get_arm_operation(result.operation.operation_id)
                self.assertEqual(operation.target_position_deg.shoulder, 5)
        asyncio.run(exercise())
        self.assertEqual(self.endpoint.bodies('arm/action')[-1]['interpolation'], 'quintic')
        self.assertGreater(len(self.transport.targets), 1)

    def test_preflight_uses_dataclass_status_and_result(self):
        with sdk.DevClient('http://127.0.0.1:8080', target='hardware') as client:
            status = client.status()
            for name, expected_unit in (('forward', 'm/s'), ('turn_left', 'rad/s')):
                capability = getattr(status.dog.capabilities.actions, name)
                self.assertEqual(capability.speed_unit, expected_unit)
                for contract in (sdk.DogActionCapability, _wire.DogActionCapability):
                    declared_units = get_args(get_type_hints(contract)['speed_unit'])
                    self.assertIn(capability.speed_unit, declared_units)
            result = client.preflight('acquire', status=status)
            self.assertTrue(is_dataclass(result))
            self.assertTrue(result.ok)
            self.assertEqual(client.arm_state().position_deg.hand, 0)

    def test_preflight_parameters_and_validators_accept_records(self):
        with sdk.DevClient('http://127.0.0.1:8080', target='hardware') as client:
            client.acquire('preflight-contract')
            status = client.status()
            action = sdk.ArmAction(sdk.ArmTargets(wrist=sdk.Deg(3)))
            decision = client.preflight('arm/action', status=status, parameters=action)
            self.assertTrue(decision.ok, decision.reasons)
            pure = sdk.check_preflight(status, 'arm/action', 'hardware', owns_lease=True, parameters=action)
            self.assertTrue(pure.ok, pure.reasons)
            with self.assertRaises(TypeError):
                client.preflight('arm/action', status=status, parameters={'targets': {'w': 3}})
            velocity = sdk.validate_dog_action('turn_left', .1, 1., limits=status.dog.limits)
            self.assertTrue(is_dataclass(velocity))
            self.assertEqual((velocity.vx, velocity.vy, velocity.yaw), (0., 0., -.1))
            sdk.validate_arm_jog('wrist', 1., capabilities=status.arm.capabilities,
                                 position_deg=client.arm_state().position_deg)
            limited = sdk.ArmCapabilities(joints=['base'], asynchronous=True,
                                          stop_verified=False, gripper_feedback=True, adaptive_elasticity_supported=True)
            with self.assertRaisesRegex(ValueError, 'elbow'):
                sdk.validate_arm_jog('elbow', 1., capabilities=limited)
            restricted = replace(status, arm=replace(status.arm, capabilities=limited))
            decision = client.preflight('arm/action', status=restricted, parameters=action)
            self.assertFalse(decision.ok)
            self.assertIn('wrist', decision.reasons[0].message)

    def test_timeout_retains_typed_operation_and_can_be_stopped(self):
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            client.acquire('timeout-contract')
            status = client.arm_action(sdk.ArmTargets(hand=sdk.Deg(10)), interpolation='quintic')
            with self.assertRaises(sdk.DevClientTimeout) as caught:
                client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=.03, poll_interval=.005)
            self.assertTrue(is_dataclass(caught.exception.operation))
            self.assertEqual(caught.exception.operation.target_position_deg.hand, 10)
            client.arm_stop()

    def test_returned_records_have_no_nested_dictionaries(self):
        def inspect(value):
            self.assertNotIsInstance(value, dict)
            if is_dataclass(value) and not isinstance(value, type):
                for field in fields(value):
                    inspect(getattr(value, field.name))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    inspect(item)

        with sdk.DevClient('http://127.0.0.1:8080', target='hardware') as client:
            inspect(client.preflight('acquire'))
            acquired = client.acquire('nested-contract')
            inspect(acquired)
            inspect(client.arm_action(sdk.ArmTargets(base=sdk.Deg(3), hand=sdk.Deg(4))))

    def test_public_submodules_expose_the_same_contract(self):
        from lite3.sdk.api import ArmTargets
        from lite3.sdk.client import DevClient
        from lite3.sdk.managed import ArmAction, ArmJog, ManagedClient
        from lite3.sdk.managed.async_client import AsyncManagedClient
        from lite3.sdk.camera import CameraClient
        self.assertIs(ArmTargets, sdk.ArmTargets)
        self.assertIs(DevClient, sdk.DevClient)
        self.assertIs(ArmAction, sdk.ArmAction)
        self.assertIs(ArmJog, sdk.ArmJog)
        self.assertIs(ManagedClient, sdk.ManagedClient)
        self.assertIs(AsyncManagedClient, sdk.AsyncManagedClient)
        self.assertIs(CameraClient, sdk.CameraClient)

    def test_context_exit_preserves_original_exception_during_cleanup_failure(self):
        client = sdk.DevClient('http://127.0.0.1:8080')
        with patch.object(client._client, 'close', side_effect=sdk.DevClientError('cleanup failed')):
            with self.assertRaisesRegex(ValueError, 'original failure'):
                with client:
                    raise ValueError('original failure')
            with self.assertRaisesRegex(sdk.DevClientError, 'cleanup failed'):
                with client:
                    pass
