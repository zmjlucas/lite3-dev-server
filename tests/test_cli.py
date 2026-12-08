"""Checks for CLI authorization and real control requests."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from lite3.sdk import cli
from lite3.sdk import get_default_tolerance, set_default_tolerance
from tests.test_continuous_managed import ControlEndpoint
from tests.test_r5_full_control import initialized_gateway


class CliOfflineTests(unittest.TestCase):
    def invoke(self, arguments):
        output, diagnostic = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostic):
            with patch('socket.socket', side_effect=AssertionError('Command used a network socket')):
                code = cli.main(arguments)
        return code, output.getvalue(), diagnostic.getvalue()

    def test_mutation_requires_full_execute_flag_at_every_parser_level(self):
        command = ['dog', 'forward', '--duration', '1', '--transport', 'real']
        cases = [command, ['--exec'] + command, ['dog', '--exec'] + command[1:],
                 command + ['--exec'], command + ['--execut'],
                 ['arm', 'jog', 'elbow', '--delta', '1', '--speed', '1', '--transport', 'real'],
                 ['reset', '--revision', 'observed', '--transport', 'real'],
                 ['dog', 'set-speed', '--transport', 'real']]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

    def test_arm_motion_validates_and_sends_converted_degrees(self):
        base = ['arm', 'action', '--base', str(math.pi / 180), '--speed', str(math.pi),
                '--acceleration', str(1000 * math.pi), '--transport', 'real', '--execute']
        self.assert_argument_error(base)
        self.assert_argument_error(base + ['--unit', 'rad', '--tolerance', '-1'])
        self.assert_argument_error(['arm', 'action', '--base', '181', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])
        self.assert_argument_error(['arm', 'jog', 'elbow', '--delta', '1', '--speed', '361', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])
        self.assert_argument_error(['arm', 'jog', 'e', '--delta', '1', '--speed', '1', '--unit', 'deg',
                                    '--transport', 'real', '--execute'])

        gateway, transport = initialized_gateway()
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(ControlApplication(control, gateway))
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            code, output, _ = self.invoke(base + ['--unit', 'rad', '--tolerance', str(math.pi / 90)])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['result']['phase'], 'completed')
        body = endpoint.bodies('arm/action')[-1]
        self.assertAlmostEqual(body['targets']['b'], 1.)
        self.assertAlmostEqual(body['speed'], 180.)
        self.assertAlmostEqual(body['acceleration'], 180000.)
        self.assertAlmostEqual(body['tolerance'], 2.)
        self.assertAlmostEqual(transport.targets[-1][0]['b'], 1.)

        original = get_default_tolerance()
        self.addCleanup(set_default_tolerance, original)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            for tolerance in (cli.Deg(5), cli.Rad(math.pi / 60)):
                set_default_tolerance(tolerance)
                interpolation = ['--interpolation', 'quintic'] if isinstance(tolerance, cli.Deg) else []
                code, output, _ = self.invoke(base + ['--unit', 'rad'] + interpolation)
                self.assertEqual(code, 0, output)
                expected = 5. if isinstance(tolerance, cli.Deg) else 3.
                self.assertAlmostEqual(endpoint.bodies('arm/action')[-1]['tolerance'], expected)
                if interpolation:
                    self.assertEqual(endpoint.bodies('arm/action')[-1]['interpolation'], 'quintic')

        operation = {'operation_id': 'arm-1', 'phase': 'commanded_out_of_tolerance',
                     'reason': 'target outside tolerance'}
        client = SimpleNamespace(arm_action=lambda *args, **kwargs: {
            'arm': {'simulated': False, 'operation': operation}})
        args = SimpleNamespace(command='arm.action', angle_targets={}, interpolation=None,
                               angle_speed=None, angle_acceleration=None,
                               angle_tolerance=cli.Deg(1), wait_timeout=1)
        with self.assertRaises(cli._ExecutionError) as error:
            cli._arm_jog(args, client, cli._Cancellation())
        self.assertIs(error.exception.result, operation)

    def assert_argument_error(self, arguments):
        code, output, diagnostic = self.invoke(arguments)
        self.assertEqual(code, 2, (arguments, output, diagnostic))
        result = json.loads(output)
        self.assertFalse(result['ok'])
        self.assertEqual(result['kind'], 'argument_error')
        self.assertTrue(result['error'])
        self.assertTrue(diagnostic)
        self.assertNotIn('Traceback', diagnostic)


if __name__ == '__main__':
    unittest.main()
