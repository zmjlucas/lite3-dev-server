"""User-visible diagnostic messages and terminal colors."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class DiagnosticOutputTests(unittest.TestCase):
    def test_remote_probes_accept_the_current_service_protocol(self):
        from lite3.tools.remote import camera_doctor, ensure_camera, manage_service

        class Response:
            status = 200
            headers = {'X-Lite3-Dev-Protocol': '12', 'X-Lite3-Camera-Protocol': '1',
                       'X-Lite3-Environment': 'dist', 'X-Lite3-Simulated': 'false',
                       'X-Lite3-Control-Mode': 'hardware', 'X-Lite3-Arm-Diagnostics': 'false'}

            def getheader(self, name):
                return self.headers.get(name)

            def read(self, size):
                return json.dumps({'schema': 1, 'control': {'mode': 'hardware', 'dog': {'feedback': {}}, 'arm': {}},
                                   'camera': {}, 'runtime': None, 'environment': 'dist', 'mode': 'hardware'}).encode()

        class Connection:
            def request(self, *args):
                pass

            def getresponse(self):
                return Response()

            def close(self):
                pass

        with patch.object(ensure_camera, 'HTTPConnection', return_value=Connection()):
            try:
                self.assertTrue(ensure_camera.camera_available(8080))
            except RuntimeError as error:
                self.fail('The detached-service probe must accept the current server: {}'.format(error))
        with patch.object(camera_doctor.http.client, 'HTTPConnection', return_value=Connection()):
            self.assertEqual(camera_doctor.fetch_diagnostics(8080)['state'], 'observed')
        with patch.object(manage_service, 'HTTPConnection', return_value=Connection()):
            self.assertIn('HTTP ready', manage_service.ServiceManager().http_identity()[0])

    def test_detached_passive_capture_refuses_missing_permission_before_spawn(self):
        from lite3.tools.remote import ensure_camera

        with tempfile.TemporaryDirectory() as root, \
                patch.object(ensure_camera, 'camera_available', return_value=False), \
                patch.object(ensure_camera.socket, 'AF_PACKET', 17, create=True), \
                patch.object(ensure_camera.socket, 'socket', side_effect=PermissionError()), \
                patch.object(ensure_camera.subprocess, 'Popen') as spawn:
            entry = Path(root) / 'current' / 'lite3' / 'server' / '__main__.py'
            entry.parent.mkdir(parents=True)
            entry.touch()
            with self.assertRaisesRegex(RuntimeError, 'CAP_NET_RAW'):
                ensure_camera.ensure_server(root, 8080, ['--control-mode', 'readonly',
                                                         '--dog-state-interface', 'eth0'])
            spawn.assert_not_called()

    def run_script(self, source):
        result = subprocess.run([sys.executable, '-B', '-c', textwrap.dedent(source)],
                                cwd=str(ROOT), capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_readonly_dog_receiver_reports_feedback_and_bind_failures(self):
        from lite3.tools.remote.camera_doctor import feedback_report

        control = {'mode': 'readonly', 'dog': {'simulated': False,
                   'feedback': {'observed': True, 'fresh': True}}}
        self.assertEqual(feedback_report(control)['state'], 'feedback_fresh')
        control['dog']['feedback'] = {'observed': False, 'fresh': False,
                                      'reason': 'Dog state receiver could not use UDP port 43897: '
                                                '[Errno 98] Address already in use'}
        self.assertEqual(feedback_report(control)['state'], 'port_conflict')

    def test_http_connection_diagnosis_uses_requested_text_and_colors(self):
        output = self.run_script('''
            import io, json, logging, sys
            from contextlib import redirect_stderr
            from unittest.mock import patch
            sys.path.insert(0, 'src')
            import lite3.sdk as sdk

            class Refused:
                def open(self, *args, **kwargs):
                    raise ConnectionRefusedError('connection refused')

            outputs = []
            for color in (False, True):
                sdk.configure_logging(color=color)
                stream = io.StringIO()
                with redirect_stderr(stream), patch('lite3.sdk._client.build_opener', return_value=Refused()):
                    try:
                        sdk.DevClient('http://127.0.0.1:8080').status()
                    except sdk.DevClientError as error:
                        assert 'connection refused' in str(error)
                    else:
                        raise AssertionError('connection failure did not propagate')
                    assert sdk.flush_logging(timeout=1)
                outputs.append(stream.getvalue())
            structured = io.StringIO()
            logger = logging.getLogger('lite3.sdk')
            logger.handlers = [logging.StreamHandler(structured)]
            with patch('lite3.sdk._client.build_opener', return_value=Refused()):
                try:
                    sdk.DevClient('http://127.0.0.1:8080').status()
                except sdk.DevClientError:
                    pass
                assert sdk.flush_logging(timeout=1)
            outputs.append(structured.getvalue())
            print(json.dumps(outputs))
        ''')
        plain, colored, structured = output
        self.assertRegex(plain, r'^\d\d:\d\d:\d\d WARNING\s+lite3\.sdk\.diagnostics: HTTP connection to http://127\.0\.0\.1:8080 failed\.')
        self.assertIn('Possible Solution: check the server address, network route, and server availability.', plain)
        self.assertIn('If you are using a USB connection for Hotspot Wi-fi, use the following command to open a SSH tunnel:', plain)
        self.assertIn('  lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080', plain)
        self.assertIn('Use http://127.0.0.1:18080 as the client URL while the tunnel is running.', plain)
        self.assertNotIn('Add --jump', plain)
        self.assertNotIn('\x1b[', plain)
        self.assertIn('\x1b[', colored)
        colored_plain = re.sub(r'\x1b\[[0-9;]*m', '', colored)
        self.assertIn('Possible Solution:', colored_plain)
        self.assertIn('HTTP connection to http://127.0.0.1:8080 failed.', ' '.join(colored_plain.split()))
        self.assertIn('lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 '
                      '--existing-only --url-only --local-port 18080', colored_plain)
        self.assertIn('Possible Solution:', structured)
        self.assertNotIn('\x1b[', structured)

    def test_angle_warnings_keep_python_filtering_and_use_diagnostic_colors(self):
        output = self.run_script('''
            import io, json, sys, warnings
            from contextlib import redirect_stderr
            sys.path.insert(0, 'src')
            import lite3.sdk as sdk

            sdk.configure_logging(color=True)
            stream = io.StringIO()
            with warnings.catch_warnings(), redirect_stderr(stream):
                warnings.simplefilter('always')
                sdk.Deg(0.5)
                sdk.Rad(13)
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter('always')
                sdk.Deg(0.5)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                sdk.Deg(0.5)
            with warnings.catch_warnings():
                warnings.simplefilter('error')
                try:
                    sdk.Rad(13)
                except UserWarning:
                    promoted = True
                else:
                    promoted = False
            print(json.dumps([stream.getvalue(), str(captured[0].message), promoted]))
        ''')
        colored, captured, promoted = output
        self.assertEqual(colored.count('\x1b[33m'), 2)
        self.assertEqual(colored.count('\x1b[32mPossible Solution:'), 2)
        self.assertEqual(colored.count('\x1b[0m'), 4)
        self.assertIn('Deg(0.5)', colored)
        self.assertIn('Rad(13)', colored)
        self.assertIn('Possible Solution:', captured)
        self.assertNotIn('\x1b[', captured)
        self.assertTrue(promoted)

    def test_angle_warnings_respect_no_color_and_host_warning_formatting(self):
        output = self.run_script('''
            import io, json, os, sys, warnings
            from contextlib import redirect_stderr
            sys.path.insert(0, 'src')
            import lite3.sdk as sdk

            class Terminal(io.StringIO):
                def isatty(self): return True

            sdk.configure_logging(color=None)
            os.environ['NO_COLOR'] = '1'
            stream = Terminal()
            with warnings.catch_warnings(), redirect_stderr(stream):
                warnings.simplefilter('always')
                sdk.Deg(0.5)
                warnings.warn('unrelated warning', UserWarning)
            regular = warnings.formatwarning('another warning', UserWarning, 'example.py', 7)
            del os.environ['NO_COLOR']
            os.environ['TERM'] = 'xterm'
            tty = Terminal()
            with warnings.catch_warnings(), redirect_stderr(tty):
                warnings.simplefilter('always')
                sdk.Deg(0.5)
            host_messages = []
            with warnings.catch_warnings():
                warnings.simplefilter('always')
                warnings.showwarning = lambda message, *args, **kwargs: host_messages.append(str(message))
                sdk.Deg(0.5)
            print(json.dumps([stream.getvalue(), regular, tty.getvalue(), host_messages]))
        ''')
        no_color, regular, tty, host_messages = output
        self.assertNotIn('\x1b[', no_color)
        self.assertIn('Possible Solution:', no_color)
        self.assertIn('UserWarning: unrelated warning', no_color)
        self.assertIn('example.py:7: UserWarning: another warning', regular)
        self.assertTrue(tty.startswith('\x1b[33m'), repr(tty))
        self.assertIn('\x1b[32mPossible Solution:', tty)
        self.assertTrue(tty.endswith('\x1b[0m\n'), repr(tty))
        self.assertEqual(len(host_messages), 1)
        self.assertNotIn('\x1b[', host_messages[0])

        custom = self.run_script('''
            import io, json, sys, warnings
            from contextlib import redirect_stderr
            warnings.formatwarning = lambda message, category, filename, lineno, line=None: 'host: {}\\n'.format(message)
            sys.path.insert(0, 'src')
            import lite3.sdk as sdk
            sdk.configure_logging(color=True)
            stream = io.StringIO()
            with warnings.catch_warnings(), redirect_stderr(stream):
                warnings.simplefilter('always')
                sdk.Deg(0.5)
            print(json.dumps(stream.getvalue()))
        ''')
        self.assertTrue(custom.startswith('host: Deg(0.5)'), repr(custom))
        self.assertIn('Possible Solution:', custom)
        self.assertNotIn('\x1b[', custom)


if __name__ == '__main__':
    unittest.main()
