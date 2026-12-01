"""Explicit arm angle units at Python's user and transport boundaries."""
import asyncio
import math
from pathlib import Path
import sys
import unittest
import warnings
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from src.control import ControlService
from src.arm_motion import ArmMotionGateway
from tests.test_continuous_managed import ControlEndpoint
from tests.test_r5_full_control import FakeTransport


class ArmAngleTests(unittest.TestCase):
    def setUp(self):
        self.control = ControlService(environment='dev', simulate=True, dog_host='127.0.0.1')
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        patcher = patch('lite3_dev_server.client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)

    def angle(self, factory, value):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            return factory(value)

    def test_warning_thresholds_and_invalid_values(self):
        cases = [('Deg', 0, True), ('Deg', -0.5, True), ('Deg', math.pi / 4, False),
                 ('Deg', -math.pi / 4, False), ('Rad', 4 * math.pi, False),
                 ('Rad', -4 * math.pi, False), ('Rad', 4 * math.pi + .01, True),
                 ('Rad', -4 * math.pi - .01, True)]
        for name, value, expected in cases:
            with self.subTest(name=name, value=value), warnings.catch_warnings(record=True) as found:
                warnings.simplefilter('always')
                getattr(sdk, name)(value)
                self.assertEqual(bool(found), expected)
                if expected:
                    self.assertTrue(issubclass(found[0].category, UserWarning))
                    self.assertIn('unit', str(found[0].message).lower())
                    self.assertEqual(Path(found[0].filename), Path(__file__))
        for factory in (sdk.Deg, sdk.Rad):
            for value in (True, '3', float('inf'), float('nan'), 10 ** 1000):
                with self.subTest(factory=factory, value=str(value)[:15]):
                    with self.assertRaises((TypeError, ValueError)):
                        factory(value)

    def test_direct_rejects_missing_or_mixed_units_without_sending_requests(self):
        deg, rad = sdk.Deg(30), sdk.Rad(math.pi / 2)
        client = sdk.DevClient('http://127.0.0.1:8080')
        for action in (
            lambda: client.arm_action({'b': 1}, 1),
            lambda: client.arm_action({'b': deg, 's': rad}, 1),
            lambda: client.arm_action({'b': deg}, 1, speed=rad),
            lambda: client.arm_action({'b': deg}, 1, acceleration=1),
            lambda: client.arm_jog('e', 1),
            lambda: client.arm_jog('e', deg, speed=rad),
            lambda: client.arm_jog('e', deg, acceleration=rad),
        ):
            with self.assertRaises((TypeError, ValueError)):
                action()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            too_large = sdk.Rad(1e308)
        with self.assertRaises(ValueError):
            client.arm_action({'b': too_large}, 1)
        self.assertEqual(self.endpoint.calls, [])

    def test_direct_converts_angles_and_derivatives_before_transport(self):
        with sdk.DevClient('http://127.0.0.1:8080') as client:
            client.acquire('angle-test')
            client.arm_action({'b': sdk.Rad(math.pi / 2), 's': sdk.Rad(-math.pi / 4)}, .02,
                              speed=sdk.Rad(math.pi), acceleration=sdk.Rad(math.pi / 2))
            body = self.endpoint.bodies('arm/action')[0]
            self.assertAlmostEqual(body['targets']['b'], 90)
            self.assertAlmostEqual(body['targets']['s'], -45)
            self.assertAlmostEqual(body['speed'], 180)
            self.assertAlmostEqual(body['acceleration'], 90)
            client.wait_arm_operation(client.status()['arm']['operation']['operation_id'], timeout=2)
            state = client.arm_jog('e', sdk.Rad(math.pi / 2), speed=sdk.Rad(math.pi),
                                   acceleration=sdk.Rad(math.pi / 2))
            self.assertAlmostEqual(state['arm']['position_deg']['e'], 90)
            body = self.endpoint.bodies('arm/jog')[0]
            self.assertAlmostEqual(body['delta'], 90)
            self.assertAlmostEqual(body['speed'], 180)
            self.assertAlmostEqual(body['acceleration'], 90)

    def test_managed_sequences_validate_all_steps_and_convert_each_unit(self):
        with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005) as client:
            with self.assertRaises((TypeError, ValueError)):
                sdk.ArmAction({'b': sdk.Deg(30), 's': sdk.Rad(math.pi / 2)}, .02)
            with self.assertRaises(ValueError):
                sdk.ArmAction({'b': sdk.Deg(30)}, .02, speed=sdk.Rad(math.pi))
            with self.assertRaises(ValueError):
                sdk.ArmJog('e', sdk.Deg(5), acceleration=sdk.Rad(math.pi))
            targets = {'b': sdk.Deg(30)}
            bad = sdk.ArmAction(targets, .02)
            targets['s'] = sdk.Rad(math.pi / 2)
            with self.assertRaises((TypeError, ValueError)):
                client.run_sequence([sdk.ArmJog('e', sdk.Deg(5)), bad], policy='completed_only')
            self.assertEqual(self.endpoint.calls, [])
            steps = [sdk.ArmAction({'b': sdk.Rad(math.pi / 2)}, .02, speed=sdk.Rad(math.pi)),
                     sdk.ArmJog('e', sdk.Deg(5), speed=sdk.Deg(30)),
                     sdk.ArmJog('e', sdk.Rad(math.pi / 2), speed=sdk.Rad(math.pi))]
            result = client.run_sequence(steps, policy='completed_only', timeout=3)
            self.assertEqual(result.phase, 'completed', result)
            self.assertAlmostEqual(result.results[-1].status['arm']['position_deg']['e'], 95)
        async def run_async():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.005) as client:
                result = await client.run(sdk.ArmJog('e', sdk.Rad(math.pi / 2)), timeout=3)
                self.assertEqual(result.phase, 'completed', result)
                self.assertAlmostEqual(result.status['arm']['position_deg']['e'], 185)
        asyncio.run(run_async())
        self.assertEqual(self.endpoint.bodies('arm/jog')[-1]['speed'], 1.0)

    def test_managed_radians_match_synthetic_hardware_acknowledgements(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/test-only', transport=transport)
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(control)
        with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005) as client:
                targets = {'b': sdk.Rad(math.pi / 2), 's': sdk.Rad(0), 'e': sdk.Rad(0),
                           'w': sdk.Rad(0), 'h': sdk.Rad(math.pi / 4)}
                result = client.run(sdk.ArmAction(targets, .02, speed=sdk.Rad(math.pi),
                                                  acceleration=sdk.Rad(math.pi)), timeout=3)
                self.assertEqual(result.phase, 'commanded_unverified', result)
                self.assertAlmostEqual(transport.targets[0][0]['b'], 90)
                self.assertAlmostEqual(transport.targets[0][0]['h'], 45)
                self.assertAlmostEqual(transport.targets[0][1], 180)
                result = client.run(sdk.ArmJog('s', sdk.Rad(math.pi / 180),
                                               speed=sdk.Rad(math.pi / 2),
                                               acceleration=sdk.Rad(math.pi)), timeout=3)
                self.assertEqual(result.phase, 'commanded_unverified', result)
                self.assertAlmostEqual(endpoint.bodies('arm/jog')[0]['delta'], 1)
                self.assertAlmostEqual(transport.targets[-1][0]['s'], 1)


if __name__ == '__main__':
    unittest.main()
