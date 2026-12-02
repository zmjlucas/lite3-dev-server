"""Offline checks for explicit CLI authorization."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.lite3_dev_server import cli


class CliOfflineTests(unittest.TestCase):
    def invoke(self, arguments):
        output, diagnostic = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostic):
            with patch('socket.socket', side_effect=AssertionError('Offline command used network')):
                code = cli.main(arguments)
        return code, output.getvalue(), diagnostic.getvalue()

    def test_mutation_requires_full_execute_flag_at_every_parser_level(self):
        command = ['dog', 'forward', '--duration', '1', '--transport', 'simulated']
        cases = [command, ['--exec'] + command, ['dog', '--exec'] + command[1:],
                 command + ['--exec'], command + ['--execut'],
                 ['arm', 'jog', 'elbow', '--delta', '1', '--speed', '1', '--transport', 'simulated'],
                 ['reset', '--revision', 'observed', '--transport', 'simulated'],
                 ['dog', 'set-speed', '--transport', 'simulated']]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

    def test_arm_motion_requires_unit_and_previews_converted_degrees(self):
        base = ['arm', 'action', '--base', str(math.pi / 2), '--speed', str(math.pi),
                '--acceleration', str(math.pi / 2), '--duration', '1', '--transport', 'simulated', '--dry-run']
        self.assert_argument_error(base)
        code, output, _ = self.invoke(base + ['--unit', 'rad'])
        self.assertEqual(code, 0, output)
        requests = json.loads(output)['result']['requests']
        body = next(item['body'] for item in requests if item['path'] == '/api/arm/action')
        self.assertAlmostEqual(body['targets']['base'], 90)
        self.assertNotIn('b', body['targets'])
        self.assertAlmostEqual(body['speed'], 180)
        self.assertAlmostEqual(body['acceleration'], 90)
        self.assertEqual(body['tolerance'], 1.)
        code, output, _ = self.invoke(base + ['--unit', 'rad', '--tolerance', str(math.pi / 90)])
        self.assertEqual(code, 0, output)
        requests = json.loads(output)['result']['requests']
        body = next(item['body'] for item in requests if item['path'] == '/api/arm/action')
        self.assertAlmostEqual(body['tolerance'], 2.)
        self.assert_argument_error(base + ['--unit', 'rad', '--tolerance', '-1'])
        code, output, diagnostic = self.invoke(['arm', 'jog', 'elbow', '--delta', '0.5', '--speed', '2',
                                                '--unit', 'deg', '--transport', 'simulated', '--dry-run'])
        self.assertEqual(code, 0, output)
        self.assertIn('unit', diagnostic.lower())
        self.assert_argument_error(['arm', 'action', '--base', '181', '--unit', 'deg', '--duration', '1',
                                    '--transport', 'simulated', '--dry-run'])
        self.assert_argument_error(['arm', 'jog', 'elbow', '--delta', '1', '--speed', '361', '--unit', 'deg',
                                    '--transport', 'simulated', '--dry-run'])
        code, output, _ = self.invoke(['arm', 'action', '--base', '1', '--speed', '0', '--unit', 'deg',
                                       '--duration', '1', '--transport', 'simulated', '--dry-run'])
        self.assertEqual(code, 0, output)
        self.assert_argument_error(['arm', 'jog', 'e', '--delta', '1', '--speed', '1', '--unit', 'deg',
                                    '--transport', 'simulated', '--dry-run'])

        operation = {'operation_id': 'arm-1', 'phase': 'commanded_unverified',
                     'reason': 'target outside tolerance'}
        client = SimpleNamespace(arm_action=lambda *args, **kwargs: {
            'arm': {'simulated': False, 'operation': operation}})
        args = SimpleNamespace(command='arm.action', angle_targets={}, duration=1,
                               angle_speed=None, angle_acceleration=None,
                               angle_tolerance=cli.Deg(1), wait_timeout=1)
        with self.assertRaises(cli._ExecutionError) as error:
            cli._arm_jog(args, client, cli._Cancellation())
        self.assertIs(error.exception.result, operation)
        code, output, diagnostic = self.invoke(['arm', 'action', '--base', '1', '--acceleration', '13', '--unit', 'rad',
                                                '--duration', '1', '--transport', 'simulated', '--dry-run'])
        self.assertEqual(code, 0, output)
        self.assertIn('unit', diagnostic.lower())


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
