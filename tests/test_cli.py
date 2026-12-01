"""Offline checks for explicit CLI authorization."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from src.lite3_dev_server import cli


class CLIOfflineTests(unittest.TestCase):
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
                 ['arm', 'jog', 'e', '--delta', '1', '--speed', '1', '--transport', 'simulated'],
                 ['reset', '--revision', 'observed', '--transport', 'simulated'],
                 ['dog', 'set-speed', '--transport', 'simulated']]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

    def test_set_speed_previews_enum_with_lease_and_no_stand(self):
        for level, option in [('low', []), ('medium', ['--level', 'medium']), ('high', ['--level', 'high'])]:
            with self.subTest(level=level):
                code, output, diagnostic = self.invoke(
                    ['dog', 'set-speed', '--transport', 'simulated', '--dry-run'] + option)
                self.assertEqual(code, 0, diagnostic)
                requests = json.loads(output)['result']['requests']
                self.assertEqual([request['path'] for request in requests], [
                    '/api/status', '/api/control/acquire', '/api/status', '/api/dog/set-speed', '/api/control/release'])
                self.assertEqual(requests[3]['body'], {
                    'lease': '<SDK lease>', 'seq': '<SDK sequence>', 'level': level})

    def test_translation_preview_omits_speed_and_turn_retains_it(self):
        for name in ['forward', 'backward', 'turn_left', 'turn_right']:
            with self.subTest(name=name):
                arguments = ['dog', name, '--duration', '1', '--transport', 'simulated', '--dry-run']
                if name.startswith('turn_'):
                    arguments += ['--speed', '.2']
                code, output, diagnostic = self.invoke(arguments)
                self.assertEqual(code, 0, diagnostic)
                requests = json.loads(output)['result']['requests']
                action_index = next(index for index, request in enumerate(requests)
                                    if request['path'] == '/api/dog/action')
                self.assertEqual(requests[action_index - 1], {'method': 'GET', 'path': '/api/status'})
                body = requests[action_index]['body']
                self.assertEqual(body['name'], name)
                self.assertEqual(body['duration'], 1)
                if name.startswith('turn_'):
                    self.assertEqual(body['speed'], .2)
                else:
                    self.assertNotIn('speed', body)

    def test_invalid_gear_numeric_translation_and_missing_transport_are_offline_errors(self):
        cases = [['dog', 'set-speed', '--level', level, '--transport', 'simulated', '--dry-run']
                 for level in ['0.5', 'LOW', 'fast']]
        cases += [['dog', name, '--speed', '.1', '--duration', '1', '--transport', 'simulated', '--dry-run']
                  for name in ['forward', 'backward']]
        cases.append(['dog', 'set-speed', '--execute'])
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_argument_error(arguments)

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
