"""Check Rich log routing for the SDK, server, and deployment command."""
from contextlib import redirect_stderr, redirect_stdout
import io
import logging
import re
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from rich.logging import RichHandler
from rich.console import Console
from rich.text import Text


class RichLoggingTests(unittest.TestCase):
    def test_build_ids_keep_one_style_in_deployment_logs(self):
        from lite3._logging import Lite3RichHandler

        build = 'sha256:' + '6dc1a3f0' * 8
        for level, color in ((logging.INFO, 10), (logging.WARNING, 3), (logging.ERROR, 1)):
            with self.subTest(level=level):
                stream = io.StringIO()
                handler = Lite3RichHandler(stream, color=True)
                handler.console.width = 300
                handler.console.height = 25
                logger = logging.Logger('lite3.deploy')
                logger.addHandler(handler)
                logger.log(level, 'Checking build %s...', build)
                text = Text.from_ansi(stream.getvalue())
                offset = text.plain.index(build)
                styles = {text.get_style_at_offset(handler.console, i)
                          for i in range(offset, offset + len(build))}
                self.assertEqual(len(styles), 1)
                self.assertEqual(styles.pop().color.number, color)

    def test_ssh_users_and_hosts_share_the_address_color(self):
        from lite3._logging import Lite3RichHandler

        stream = io.StringIO()
        handler = Lite3RichHandler(stream, color=True)
        handler.console.width = 300
        handler.console.height = 25
        target, jump = 'robot.user-1@robot.local', 'ysc@192.168.2.1'
        for name, line in (
                ('lite3.deploy', 'Connecting to {} through {}.'),
                ('lite3.deploy.command', '[command] scp file {}:lite3-dev-server/ -J {}'),
                ('lite3.launcher', 'Route to {} via {}.')):
            logger = logging.Logger(name)
            logger.addHandler(handler)
            logger.info(line.format(target, jump))
        text = Text.from_ansi(stream.getvalue())
        address = text.get_style_at_offset(handler.console, text.plain.index('192.168.2.1'))
        self.assertIsNotNone(address.color)
        for token in (target, jump):
            matches = list(re.finditer(re.escape(token), text.plain))
            self.assertEqual(len(matches), 3)
            for match in matches:
                for offset in range(*match.span()):
                    self.assertEqual(text.get_style_at_offset(handler.console, offset), address)
                self.assertNotEqual(text.get_style_at_offset(handler.console, match.end()), address)

    def test_startup_notice_uses_sdk_logging(self):
        from lite3.sdk import flush_logging
        from lite3.sdk.managed._startup import _print_default_notice

        output, messages = io.StringIO(), io.StringIO()
        logger = logging.getLogger('lite3.sdk.startup')
        with patch.object(logger, 'handlers', [logging.StreamHandler(messages)]), \
                patch.object(logger, 'level', logging.INFO), patch.object(logger, 'propagate', False), \
                redirect_stdout(output):
            _print_default_notice('ManagedClient')
            self.assertTrue(flush_logging(timeout=1))
        self.assertEqual(output.getvalue(), '')
        self.assertIn('default startup hook', messages.getvalue())
        self.assertIn('ManagedClient', messages.getvalue())

    def test_message_colors_keep_records_plain_for_other_handlers(self):
        from lite3._logging import Lite3RichHandler

        colored, plain = io.StringIO(), io.StringIO()
        logger = logging.getLogger('lite3.test.colors')
        with patch.object(logger, 'handlers', [Lite3RichHandler(colored, color=True), logging.StreamHandler(plain)]), \
                patch.object(logger, 'level', logging.DEBUG), patch.object(logger, 'propagate', False):
            logger.info('Operation completed.', extra={'rich_style': 'green'})
            logger.warning('Check the camera.')
            logger.error('Deployment failed.')
        rendered = Text.from_ansi(colored.getvalue())
        for message, expected in (('Operation completed.', 2), ('Check the camera.', 3),
                                  ('Deployment failed.', 1)):
            with self.subTest(message=message):
                position = rendered.plain.find(message)
                self.assertGreaterEqual(position, 0)
                color = rendered.get_style_at_offset(Console(), position).color
                self.assertIsNotNone(color)
                self.assertEqual(color.number, expected)
        self.assertEqual(plain.getvalue(), 'Operation completed.\nCheck the camera.\nDeployment failed.\n')

    def test_sdk_imports_without_stderr(self):
        source = ('import sys; sys.path.insert(0, "src"); sys.stderr = None; '
                  'import lite3.sdk; print("loaded")')
        result = subprocess.run([sys.executable, '-B', '-c', source], capture_output=True,
                                text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.strip(), 'loaded')

    def test_broken_diagnostic_pipe_does_not_discard_stdout(self):
        source = '''\
import logging, sys
sys.path.insert(0, 'src')
class Broken:
    def isatty(self): return False
    def write(self, text): raise BrokenPipeError()
    def flush(self): pass
sys.stderr = Broken()
from lite3.sdk._logging import safe_log, flush_logging
safe_log(logging.getLogger('lite3.sdk.diagnostics'), logging.WARNING, 'warning')
assert flush_logging(timeout=1)
print('JSON sentinel')
'''
        result = subprocess.run([sys.executable, '-B', '-c', source], capture_output=True,
                                text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'JSON sentinel')

    def test_notebook_output_uses_the_requested_stream(self):
        from lite3._logging import Lite3RichHandler

        stream = io.StringIO()
        logger = logging.getLogger('rich.test.notebook')
        with patch('rich.console._is_jupyter', return_value=True), \
                patch('rich.jupyter.display') as display, \
                patch.object(logger, 'handlers', [Lite3RichHandler(stream)]), \
                patch.object(logger, 'level', logging.INFO), patch.object(logger, 'propagate', False):
            logger.info('Diagnostic text')
        self.assertIn('Diagnostic text', stream.getvalue())
        display.assert_not_called()

    def test_sdk_renders_queued_diagnostics_with_rich_on_stderr(self):
        from lite3.sdk import _logging

        output, errors = io.StringIO(), io.StringIO()
        logger = logging.getLogger('lite3.sdk')
        with patch.object(logger, 'handlers', []), patch.object(logger, 'level'), \
                patch.object(logger, 'propagate'), patch.object(_logging._HANDLER, 'color'), \
                patch.object(_logging._HANDLER, 'fallback'), \
                redirect_stdout(output), redirect_stderr(errors):
            _logging.configure_logging(level='DEBUG', color=True)
            _logging.safe_log(logging.getLogger('lite3.sdk.diagnostics'), logging.WARNING,
                              'Connection [robot] failed: %s', 'unavailable')
            self.assertTrue(_logging.flush_logging(timeout=1))
            self.assertIsInstance(_logging._HANDLER, RichHandler)
        self.assertEqual(output.getvalue(), '')
        plain = re.sub(r'\x1b\[[0-9;]*m', '', errors.getvalue())
        self.assertIn('Connection [robot] failed: unavailable', plain)
        self.assertIn('\x1b[', errors.getvalue())

    def test_blocked_application_handler_does_not_block_sdk_requests(self):
        from lite3.sdk import _logging

        entered, release = threading.Event(), threading.Event()

        class BlockingHandler(logging.Handler):
            def emit(self, record):
                entered.set()
                release.wait(1)

        logger = logging.getLogger('lite3.sdk')
        with patch.object(logger, 'handlers', [BlockingHandler()]), patch.object(logger, 'level', logging.DEBUG), \
                patch.object(logger, 'propagate', False):
            try:
                _logging.safe_log(logging.getLogger('lite3.sdk.http'), logging.DEBUG, 'Request sent')
                self.assertTrue(entered.wait(0.5))
                _logging.safe_log(logging.getLogger('lite3.sdk.http'), logging.DEBUG, 'Request completed')
                self.assertFalse(_logging.flush_logging(timeout=0))
            finally:
                release.set()
                self.assertTrue(_logging.flush_logging(timeout=1))

    def test_deploy_logs_use_rich_on_separate_output_streams(self):
        from lite3.tools import deploy

        output, errors = io.StringIO(), io.StringIO()

        def emit(_args):
            self.assertTrue(all(isinstance(handler, RichHandler) for handler in deploy.LOG.handlers))
            deploy.LOG.info('Deployment started [robot]')
            deploy.LOG.warning('Deployment warning')
            return 0

        with patch.object(deploy, 'deploy', side_effect=emit), redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(deploy.main([]), 0)
        self.assertIn('INFO', output.getvalue())
        self.assertIn('Deployment started [robot]', output.getvalue())
        self.assertIn('WARNING', errors.getvalue())
        self.assertIn('Deployment warning', errors.getvalue())
        self.assertNotIn('Deployment warning', output.getvalue())

    def test_server_configuration_errors_use_rich(self):
        from lite3.server import main

        errors = io.StringIO()
        with patch.object(main, 'development_services', side_effect=ValueError('invalid test setting')), \
                redirect_stderr(errors):
            self.assertEqual(main.main(['--source', 'none', '--control-mode', 'disabled']), 2)
        self.assertIn('ERROR', errors.getvalue())
        self.assertIn('Invalid development server configuration: invalid test setting', errors.getvalue())

    def test_launcher_errors_use_rich_on_stderr(self):
        from lite3.tools import launcher

        errors = io.StringIO()
        with patch.object(launcher, 'service', side_effect=RuntimeError('service unavailable')), \
                redirect_stderr(errors):
            self.assertEqual(launcher.main(['service', 'status', 'robot', '--direct']), 1)
        self.assertIn('ERROR', errors.getvalue())
        self.assertIn('Launcher command failed: service unavailable', errors.getvalue())


if __name__ == '__main__':
    unittest.main()
