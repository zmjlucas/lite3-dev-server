"""Public SDK contracts against the simulated control service."""
import asyncio
from dataclasses import fields, is_dataclass
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from src.control import controlService
from src.application import controlApplication
from tests.test_continuous_managed import controlEndpoint


class publicDataclassTests(unittest.TestCase):
    def setUp(self):
        self.control = controlService(environment='dev', simulate=True, dog_host='127.0.0.1')
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = controlEndpoint(controlApplication(self.control))
        patcher = patch('lite3_dev_server._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        warning_context = warnings.catch_warnings()
        warning_context.__enter__()
        self.addCleanup(warning_context.__exit__, None, None, None)
        warnings.simplefilter('ignore', UserWarning)

    def test_direct_partial_target_and_jog_use_full_names_and_dataclass_results(self):
        with sdk.devClient('http://127.0.0.1:8080') as client:
            acquired = client.acquire('public-contract')
            self.assertTrue(is_dataclass(acquired))
            self.assertTrue(is_dataclass(acquired.status.arm.position_deg))
            status = client.arm_action(sdk.armTargets(base=sdk.deg(10), hand=sdk.deg(-3)), .02)
            self.assertEqual(self.endpoint.bodies('arm/action')[-1]['targets'], {'b': 10, 'h': -3})
            client.wait_arm_operation(status.arm.operation.operation_id, timeout=2)
            status = client.arm_jog('elbow', sdk.deg(2))
            self.assertEqual(self.endpoint.bodies('arm/jog')[-1]['joint'], 'e')
            self.assertEqual(status.arm.position_deg.elbow, 2)
            self.assertEqual(client.arm_state().position_deg.hand, -3)

    def test_legacy_joint_and_mapping_targets_are_rejected_before_request(self):
        with sdk.devClient('http://127.0.0.1:8080') as client:
            with self.assertRaises((TypeError, ValueError)):
                client.arm_action({'b': sdk.deg(1)}, 1)
            with self.assertRaises((TypeError, ValueError)):
                client.arm_jog('e', sdk.deg(1))
        self.assertEqual(self.endpoint.calls, [])
        with self.assertRaises((TypeError, ValueError)):
            sdk.armJog('e', sdk.deg(1))
        with self.assertRaises((TypeError, ValueError)):
            sdk.armAction({'b': sdk.deg(1)}, 1)

    def test_managed_results_and_observations_contain_nested_dataclasses(self):
        async def exercise():
            async with sdk.asyncManagedClient('http://127.0.0.1:8080', poll_interval=.005) as client:
                result = await client.run(sdk.armAction(sdk.armTargets(shoulder=sdk.deg(5)), .02), timeout=2)
                self.assertEqual(result.phase, 'completed', result)
                self.assertTrue(is_dataclass(result.status))
                self.assertEqual(result.operation.target_position_deg.shoulder, 5)
                state = await client.get_arm_state()
                self.assertTrue(is_dataclass(state))
                self.assertEqual(state.position_deg.shoulder, 5)
                operation = await client.get_arm_operation(result.operation.operation_id)
                self.assertEqual(operation.target_position_deg.shoulder, 5)
        asyncio.run(exercise())

    def test_preflight_uses_dataclass_status_and_result(self):
        with sdk.devClient('http://127.0.0.1:8080', target='simulation') as client:
            status = client.status()
            result = client.preflight('acquire', status=status)
            self.assertTrue(is_dataclass(result))
            self.assertTrue(result.ok)
            self.assertEqual(result.status.arm.position_deg.hand, 0)

    def test_preflight_parameters_and_validators_accept_records(self):
        with sdk.devClient('http://127.0.0.1:8080', target='simulation') as client:
            client.acquire('preflight-contract')
            status = client.status()
            action = sdk.armAction(sdk.armTargets(wrist=sdk.deg(3)), .1)
            decision = client.preflight('arm/action', status=status, parameters=action)
            self.assertTrue(decision.ok, decision.reasons)
            pure = sdk.check_preflight(status, 'arm/action', 'simulation', owns_lease=True, parameters=action)
            self.assertTrue(pure.ok, pure.reasons)
            with self.assertRaises(TypeError):
                client.preflight('arm/action', status=status, parameters={'targets': {'w': 3}})
            velocity = sdk.validate_dog_action('turn_left', .1, 1., limits=status.dog.limits)
            self.assertTrue(is_dataclass(velocity))
            self.assertEqual((velocity.vx, velocity.vy, velocity.yaw), (0., 0., -.1))
            sdk.validate_arm_jog('wrist', 1., capabilities=status.arm.capabilities,
                                 position_deg=status.arm.position_deg)
            limited = sdk.armCapabilities(joints=['base'], asynchronous=True,
                                          stop_verified=False, gripper_feedback=True)
            with self.assertRaisesRegex(ValueError, 'elbow'):
                sdk.validate_arm_jog('elbow', 1., capabilities=limited)

    def test_timeout_retains_typed_operation_and_can_be_stopped(self):
        with sdk.devClient('http://127.0.0.1:8080') as client:
            client.acquire('timeout-contract')
            status = client.arm_action(sdk.armTargets(hand=sdk.deg(10)), .4)
            with self.assertRaises(sdk.devClientTimeout) as caught:
                client.wait_arm_operation(status.arm.operation.operation_id, timeout=.03, poll_interval=.005)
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

        with sdk.devClient('http://127.0.0.1:8080', target='simulation') as client:
            inspect(client.preflight('acquire'))
            acquired = client.acquire('nested-contract')
            inspect(acquired)
            inspect(client.arm_action(sdk.armTargets(base=sdk.deg(3), hand=sdk.deg(4)), .02))

    def test_public_submodules_expose_the_same_contract(self):
        from lite3_dev_server.api import armTargets
        from lite3_dev_server.client import devClient
        from lite3_dev_server.managed import armAction, armJog, managedClient
        from lite3_dev_server.async_managed import asyncManagedClient
        from lite3_dev_server.camera import cameraClient
        self.assertIs(armTargets, sdk.armTargets)
        self.assertIs(devClient, sdk.devClient)
        self.assertIs(armAction, sdk.armAction)
        self.assertIs(armJog, sdk.armJog)
        self.assertIs(managedClient, sdk.managedClient)
        self.assertIs(asyncManagedClient, sdk.asyncManagedClient)
        self.assertIs(cameraClient, sdk.cameraClient)

    def test_context_exit_preserves_original_exception_during_cleanup_failure(self):
        client = sdk.devClient('http://127.0.0.1:8080')
        with patch.object(client._client, 'close', side_effect=sdk.devClientError('cleanup failed')):
            with self.assertRaisesRegex(ValueError, 'original failure'):
                with client:
                    raise ValueError('original failure')
            with self.assertRaisesRegex(sdk.devClientError, 'cleanup failed'):
                with client:
                    pass
