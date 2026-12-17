"""Checks for CLI authorization and real control requests."""
import io
import json
import math
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from lite3.cli import main as cli
from lite3.server.control.service import ControlService
from tests.fixtures.arm import initialized_gateway
from tests.fixtures.http_connection import ControlEndpoint


class CliOfflineTests(unittest.TestCase):
    def invoke(self, arguments):
        output, diagnostic = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostic):
            with patch('socket.socket.connect', side_effect=AssertionError('Command used a network socket')):
                code = cli.main(arguments)
        return code, output.getvalue(), diagnostic.getvalue()

    def test_mutation_requires_full_execute_flag_at_every_parser_level(self):
        command = ['dog', 'move_forward', '--duration', '1']
        cases = [command, ['--exec'] + command, ['dog', '--exec'] + command[1:],
                 command + ['--exec'], command + ['--execut'],
                 ['dog', 'move_left', '--duration', '1'],
                 ['dog', 'move_right', '--duration', '1'],
                 ['arm', 'jog', 'elbow', '--delta', '1', '--speed', '1'],
                 ['reset', '--revision', 'observed']]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

    def test_lateral_speed_is_checked_before_any_network_request(self):
        for name in ('move_left', 'move_right'):
            self.assert_argument_error(['dog', name, '--speed', '.501', '--duration', '1', '--execute'])

    def test_arm_motion_validates_and_sends_converted_degrees(self):
        base = ['arm', 'move_to', '--base', str(math.pi / 18), '--speed', str(math.pi),
                '--acceleration', str(1000 * math.pi), '--execute']
        self.assert_argument_error(base)
        self.assert_argument_error(base + ['--unit', 'rad', '--tolerance', '-1'])
        self.assert_argument_error(base + ['--unit', 'rad', '--completion-frequency', '0'])
        self.assert_argument_error(['arm', 'move_to', '--base', '181', '--unit', 'deg',
                                    '--execute'])
        self.assert_argument_error(['arm', 'jog', 'elbow', '--delta', '1', '--speed', '361', '--unit', 'deg',
                                    '--execute'])
        self.assert_argument_error(['arm', 'jog', 'e', '--delta', '1', '--speed', '1', '--unit', 'deg',
                                    '--execute'])

        gateway, transport = initialized_gateway()
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(control, gateway)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            code, output, _ = self.invoke(base + ['--unit', 'rad', '--tolerance', str(math.pi / 90),
                                                  '--completion-frequency', '7.5', '--action-timeout', '3.2',
                                                  '--wait-timeout', '2.1', '--timeout', '.7'])
        self.assertEqual(code, 0, output)
        self.assertEqual(json.loads(output)['result']['phase'], 'completed')
        body = endpoint.bodies('arm/action')[-1]
        self.assertAlmostEqual(body['targets']['b'], 10.)
        self.assertAlmostEqual(body['speed'], 180.)
        self.assertAlmostEqual(body['acceleration'], 180000.)
        self.assertAlmostEqual(body['tolerance'], 2.)
        self.assertEqual(body['completion_frequency'], 7.5)
        self.assertEqual(body['timeout'], 3.2)
        self.assertAlmostEqual(transport.targets[-1][0]['b'], 10.)

    def assert_argument_error(self, arguments):
        code, output, diagnostic = self.invoke(arguments)
        self.assertEqual(code, 2, (arguments, output, diagnostic))
        result = json.loads(output)
        self.assertFalse(result['ok'])
        self.assertEqual(result['kind'], 'argument_error')
        self.assertTrue(result['error'])
        self.assertTrue(diagnostic)
        self.assertNotIn('Traceback', diagnostic)
