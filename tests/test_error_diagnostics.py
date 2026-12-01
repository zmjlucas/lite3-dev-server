"""Connection diagnoses, error boundaries, and terminal logging contracts."""
import asyncio
import errno
from contextlib import redirect_stderr
from http.client import IncompleteRead
import io
import json
import os
import socket
from pathlib import Path
import ssl
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from tests.test_managed_client import ManagedEndpoint
from tests.test_dev_client import Response as ControlResponse
from tests.test_camera_client import Response as CameraResponse
from lite3_dev_server._logging import _flush_logging


def diagnostic_text(stream):
    if not _flush_logging(1):
        raise AssertionError('diagnostics were not delivered')
    return stream.getvalue()


POSTURE_ERROR = ('Fresh stationary posture feedback is required; unknown, moving and '
                 'transitional states cannot authorize a toggle')


class PostureRejection(ManagedEndpoint):
    def __init__(self):
        super().__init__()
        self.state['dog']['posture_action'] = None

    def open(self, request, timeout):
        path = request.full_url.split('/api/', 1)[1]
        if path == 'dog/stand-up':
            raise self.error(path, 409, POSTURE_ERROR)
        return super().open(request, timeout)


class ErrorDiagnosisTests(unittest.TestCase):
    def test_posture_rejection_preserves_original_reason_without_tunnel_hint(self):
        endpoint = PostureRejection()
        diagnostic = io.StringIO()
        with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
            with redirect_stderr(diagnostic), sdk.ManagedClient('http://robot.local:8080') as client:
                result = client.standUp()
        self.assertEqual(result.phase, 'fault')
        self.assertEqual(result.reason, POSTURE_ERROR)
        self.assertNotIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_async_posture_rejection_preserves_original_reason(self):
        endpoint = PostureRejection()
        async def run():
            async with sdk.AsyncManagedClient('http://robot.local:8080') as client:
                return await client.standUp()
        with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
            result = asyncio.run(run())
        self.assertEqual(result.phase, 'fault')
        self.assertEqual(result.reason, POSTURE_ERROR)

    def test_refused_loopback_connection_emits_diagnosis(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as held_port:
            held_port.bind(('127.0.0.1', 0))
            url = 'http://127.0.0.1:{}'.format(held_port.getsockname()[1])
            client = sdk.DevClient(url, timeout=.2)
            diagnostic = io.StringIO()
            with redirect_stderr(diagnostic), self.assertRaises(sdk.DevClientError) as caught:
                client.status()
        self.assertNotIn('SSH tunnel', str(caught.exception))
        self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_control_connection_failures_emit_separate_suggestion(self):
        for underlying in (ConnectionRefusedError(61, 'Connection refused'), TimeoutError('timed out')):
            with self.subTest(error=type(underlying).__name__):
                client = sdk.DevClient('http://robot.local:8080')
                diagnostic = io.StringIO()
                with patch.object(client._opener, 'open', side_effect=URLError(underlying)):
                    with redirect_stderr(diagnostic), self.assertRaises(sdk.DevClientError) as caught:
                        client.status()
                self.assertNotIn('SSH tunnel', str(caught.exception))
                self.assertIn('SSH tunnel', diagnostic_text(diagnostic))
                self.assertIn('lite3-launcher view', diagnostic_text(diagnostic))
                self.assertIn('http://127.0.0.1:18080', diagnostic_text(diagnostic))

    def test_camera_connection_failure_uses_same_diagnosis(self):
        camera = sdk.CameraClient('http://robot.local:8080')
        diagnostic = io.StringIO()
        with patch.object(camera._opener, 'open', side_effect=URLError(ConnectionRefusedError(61, 'refused'))):
            with redirect_stderr(diagnostic), self.assertRaises(sdk.CameraClientError) as caught:
                camera.health()
        self.assertNotIn('SSH tunnel', str(caught.exception))
        self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_camera_body_and_stream_timeouts_emit_diagnosis(self):
        class ReadTimeout(CameraResponse):
            def read(self, size=-1):
                raise TimeoutError('camera read timed out')

            def readline(self, size=-1):
                raise TimeoutError('camera read timed out')

        camera = sdk.CameraClient('http://robot.local:8080')
        for content_type, operation in (('image/jpeg', 'snapshot'),
                                        ('multipart/x-mixed-replace; boundary=frame', 'stream')):
            with self.subTest(operation=operation):
                response = ReadTimeout(b'', content_type)
                diagnostic = io.StringIO()
                with patch.object(camera._opener, 'open', return_value=response), redirect_stderr(diagnostic):
                    with self.assertRaises(sdk.CameraClientError):
                        if operation == 'snapshot':
                            camera.snapshot()
                        else:
                            with camera.stream() as stream:
                                next(stream)
                self.assertTrue(response.closed)
                self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_name_resolution_and_unreachable_network_are_diagnosed(self):
        client = sdk.DevClient('http://robot.local:8080')
        failures = (socket.gaierror(-2, 'Name resolution failed'), OSError(errno.ENETUNREACH, 'Network unreachable'))
        for failure in failures:
            with self.subTest(failure=failure):
                diagnostic = io.StringIO()
                with patch.object(client._opener, 'open', side_effect=URLError(failure)):
                    with redirect_stderr(diagnostic), self.assertRaises(sdk.DevClientError):
                        client.status()
                self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_truncated_http_bodies_are_diagnosed_as_connection_failures(self):
        class TruncatedControl(ControlResponse):
            def read(self, size=-1):
                raise IncompleteRead(b'{', 10)

        control = sdk.DevClient('http://robot.local:8080')
        diagnostic = io.StringIO()
        with patch.object(control._opener, 'open', return_value=TruncatedControl(b'')):
            with redirect_stderr(diagnostic), self.assertRaises(sdk.DevClientError):
                control.status()
        self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

        response = CameraResponse(b'partial', 'image/jpeg')
        response.headers['Content-Length'] = '20'
        camera = sdk.CameraClient('http://robot.local:8080')
        diagnostic = io.StringIO()
        with patch.object(camera._opener, 'open', return_value=response):
            with redirect_stderr(diagnostic), self.assertRaises(sdk.CameraClientError):
                camera.snapshot()
        self.assertIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_truncated_http_error_body_does_not_suggest_tunnel(self):
        response = CameraResponse(b'{"error":"busy"}', 'application/json')
        response.status = 409
        response.headers['Content-Length'] = '40'
        camera = sdk.CameraClient('http://robot.local:8080')
        diagnostic = io.StringIO()
        with patch.object(camera._opener, 'open', return_value=response):
            with redirect_stderr(diagnostic), self.assertRaises(sdk.CameraClientError) as failure:
                camera.select_source('camera-1')
        self.assertEqual(failure.exception.status, 409)
        self.assertNotIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_tls_certificate_failure_does_not_suggest_tunnel(self):
        client = sdk.DevClient('https://robot.local:8080')
        diagnostic = io.StringIO()
        with patch.object(client._opener, 'open', side_effect=URLError(ssl.SSLCertVerificationError('bad cert'))):
            with redirect_stderr(diagnostic), self.assertRaises(sdk.DevClientError):
                client.status()
        self.assertNotIn('SSH tunnel', diagnostic_text(diagnostic))

    def test_async_managed_diagnosis_precedes_the_application_traceback(self):
        script = '''\
import asyncio
import errno
from urllib.error import URLError
from lite3_dev_server import AsyncManagedClient
async def main():
    async with AsyncManagedClient("http://robot.local:8080") as client:
        def fail(*args, **kwargs):
            raise URLError(ConnectionRefusedError(61, "Connection refused"))
        client._managed._client._opener.open = fail
        result = await client.standUp()
        raise RuntimeError((result.phase, result.reason))
asyncio.run(main())
'''
        process = subprocess.run([sys.executable, '-c', script], cwd=str(Path(__file__).resolve().parents[1]),
                                 env=dict(os.environ, PYTHONPATH='src'), capture_output=True,
                                 text=True, timeout=10)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('SSH tunnel', process.stderr)
        self.assertIn('Traceback (most recent call last)', process.stderr)
        diagnosis, traceback = process.stderr.split('Traceback (most recent call last)', 1)
        self.assertIn('SSH tunnel', diagnosis)
        self.assertNotIn('SSH tunnel', traceback)
        self.assertIn('RuntimeError:', traceback)


class LoggingBehaviorTests(unittest.TestCase):
    def run_script(self, script, extra_env=None):
        env = dict(os.environ, PYTHONPATH='src')
        if extra_env:
            env.update(extra_env)
        return subprocess.run([sys.executable, '-c', script], cwd=str(Path(__file__).resolve().parents[1]),
                              env=env, capture_output=True, text=True, timeout=10)

    def test_existing_root_handler_receives_diagnosis_once_without_reconfiguration(self):
        process = self.run_script("""\
import logging
from urllib.error import URLError
logging.basicConfig(level=logging.WARNING, format='HOST %(message)s')
root = logging.getLogger()
original = list(root.handlers)
from lite3_dev_server import DevClient, DevClientError
client = DevClient('http://robot.local:8080')
def fail(*args, **kwargs):
    raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
try:
    client.status()
except DevClientError:
    pass
assert root.handlers == original
""")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(process.stderr.count('HOST '), 1)
        self.assertEqual(process.stderr.count('SSH tunnel'), 1)

    def test_configurable_level_and_color_for_current_stderr(self):
        script = """\
import io
import logging
from contextlib import redirect_stderr
from http.client import IncompleteRead
import lite3_dev_server as sdk
class Terminal(io.StringIO):
    def isatty(self): return True
sdk.configure_logging(level='DEBUG', color=COLOR)
output = Terminal()
with redirect_stderr(output):
    logging.getLogger('lite3_dev_server.http').debug('request sent')
print(repr(output.getvalue()))
"""
        colored = self.run_script(script.replace('COLOR', 'True'))
        self.assertEqual(colored.returncode, 0, colored.stderr)
        self.assertIn('\\x1b[', colored.stdout)
        self.assertIn('DEBUG', colored.stdout)
        no_color = self.run_script(script.replace('COLOR', 'None'), {'NO_COLOR': '1', 'TERM': 'xterm'})
        self.assertEqual(no_color.returncode, 0, no_color.stderr)
        self.assertNotIn('\\x1b[', no_color.stdout)
        self.assertIn('request sent', no_color.stdout)

    def test_level_can_disable_diagnostics_and_debug_omits_request_bodies(self):
        process = self.run_script("""\
from contextlib import redirect_stderr
from http.client import IncompleteRead
import io
from urllib.error import URLError
import lite3_dev_server as sdk
sdk.configure_logging(level='ERROR', color=False)
output = io.StringIO()
client = sdk.DevClient('http://robot.local:8080')
def fail(*args, **kwargs):
    raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
with redirect_stderr(output):
    try: client.status()
    except sdk.DevClientError: pass
assert output.getvalue() == ''
sdk.configure_logging(level='DEBUG', color=False)
with redirect_stderr(output):
    try: client._request('control/heartbeat', lambda value: value, {'lease': 'private-lease-token'})
    except sdk.DevClientError: pass
    assert sdk.flush_logging(timeout=1)
print(output.getvalue())
""")
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('DEBUG', process.stdout)
        self.assertIn('/api/control/heartbeat', process.stdout)
        self.assertNotIn('private-lease-token', process.stdout)

    def test_managed_result_flushes_ready_diagnosis_before_caller_traceback(self):
        process = self.run_script("""\
import asyncio, logging, time
from urllib.error import URLError
from lite3_dev_server import AsyncManagedClient
class DelayedHandler(logging.StreamHandler):
    def emit(self, record):
        time.sleep(.01)
        super().emit(record)
logging.getLogger('lite3_dev_server').addHandler(DelayedHandler())
async def main():
    async with AsyncManagedClient('http://robot.local:8080') as client:
        def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
        client._managed._client._opener.open = fail
        result = await client.standUp()
        raise RuntimeError((result.phase, result.reason))
asyncio.run(main())
""")
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('SSH tunnel', process.stderr)
        self.assertLess(process.stderr.index('SSH tunnel'), process.stderr.index('Traceback (most recent call last)'))
        self.assertNotIn('SSH tunnel', process.stderr.split('Traceback (most recent call last)', 1)[1])

    def test_broken_logging_handlers_cannot_change_control_or_cleanup(self):
        for exception in ('OSError(32, "log sink closed")', 'RuntimeError("broken handler")'):
            with self.subTest(exception=exception):
                process = self.run_script("""\
import logging
from unittest.mock import patch
from tests.test_managed_client import ManagedEndpoint
from tests.test_dev_client import Response as ControlResponse
import lite3_dev_server as sdk
class BrokenHandler(logging.Handler):
    def emit(self, record):
        raise EXCEPTION
logger = logging.getLogger('lite3_dev_server')
logger.setLevel(logging.DEBUG)
logger.addHandler(BrokenHandler())
endpoint = ManagedEndpoint()
with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
    with sdk.ManagedClient('http://robot.local:8080', poll_interval=.002) as client:
        result = client.run(sdk.DogAction('forward', duration=.01), timeout=1)
assert result.phase == 'completed', result
assert endpoint.acquisitions == 1
assert endpoint.lease is None
""".replace('EXCEPTION', exception))
                self.assertEqual(process.returncode, 0, process.stderr)

    def test_failed_log_after_acquire_keeps_lease_available_for_release(self):
        process = self.run_script("""\
import logging
from unittest.mock import patch
from tests.test_managed_client import ManagedEndpoint
from tests.test_dev_client import Response as ControlResponse
import lite3_dev_server as sdk
class BrokenHandler(logging.Handler):
    seen = False
    def emit(self, record):
        if record.getMessage() == 'Control request /api/control/acquire completed':
            self.seen = True
            raise OSError(32, 'log sink closed after acknowledgement')
logger = logging.getLogger('lite3_dev_server')
logger.setLevel(logging.DEBUG)
handler = BrokenHandler()
logger.addHandler(handler)
endpoint = ManagedEndpoint()
with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
    with sdk.DevClient('http://robot.local:8080') as client:
        client.acquire()
        assert client.lease == 'lease-1'
from lite3_dev_server._logging import _flush_logging
assert _flush_logging(1)
assert handler.seen
assert endpoint.lease is None
assert endpoint.count('control/release') == 1
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_broken_logging_handler_cannot_replace_connection_error(self):
        process = self.run_script("""\
import logging
from urllib.error import URLError
import lite3_dev_server as sdk
class BrokenHandler(logging.Handler):
    def emit(self, record): raise RuntimeError('broken handler')
logger = logging.getLogger('lite3_dev_server')
logger.addHandler(BrokenHandler())
client = sdk.DevClient('http://robot.local:8080')
def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
try:
    client.status()
except sdk.DevClientError as error:
    assert 'refused' in str(error)
else:
    raise AssertionError('expected DevClientError')
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_application_context_reaches_logging_handler(self):
        process = self.run_script("""\
import logging
from contextvars import ContextVar
from urllib.error import URLError
import lite3_dev_server as sdk
request_id = ContextVar('request_id', default='MISSING')
seen = []
class Collector(logging.Handler):
    def emit(self, record): seen.append(request_id.get())
logging.getLogger('lite3_dev_server').addHandler(Collector())
request_id.set('REQ-123')
client = sdk.DevClient('http://robot.local:8080')
def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
try: client.status()
except sdk.DevClientError: pass
assert sdk.flush_logging(timeout=1)
assert seen == ['REQ-123'], seen
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_async_client_propagates_context_to_logging_handler(self):
        process = self.run_script("""\
import asyncio, logging
from contextvars import ContextVar
from urllib.error import URLError
import lite3_dev_server as sdk
request_id = ContextVar('request_id', default='MISSING')
seen = []
class Collector(logging.Handler):
    def emit(self, record): seen.append(request_id.get())
logging.getLogger('lite3_dev_server').addHandler(Collector())
async def run():
    request_id.set('ASYNC-123')
    async with sdk.AsyncManagedClient('http://robot.local:8080') as client:
        def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
        client._managed._client._opener.open = fail
        await client.standUp()
asyncio.run(run())
assert sdk.flush_logging(timeout=1)
assert seen == ['ASYNC-123'], seen
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_configure_logging_restores_handler_after_dictconfig(self):
        process = self.run_script("""\
import io, logging, logging.config
from contextlib import redirect_stderr
import lite3_dev_server as sdk
logging.config.dictConfig({'version': 1, 'disable_existing_loggers': False,
                           'loggers': {'lite3_dev_server': {'level': 'WARNING',
                                                          'handlers': [], 'propagate': True}}})
sdk.configure_logging(level='DEBUG', color=False)
output = io.StringIO()
with redirect_stderr(output):
    logging.getLogger('lite3_dev_server.http').debug('debug visible')
assert 'debug visible' in output.getvalue(), repr(output.getvalue())
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_configure_logging_reenables_package_after_host_disables_it(self):
        process = self.run_script("""\
import io, logging, logging.config
from contextlib import redirect_stderr
import lite3_dev_server as sdk
logging.config.dictConfig({'version': 1, 'disable_existing_loggers': True})
sdk.configure_logging(level='DEBUG', color=False)
output = io.StringIO()
with redirect_stderr(output):
    logging.getLogger('lite3_dev_server.http').debug('debug visible')
assert 'debug visible' in output.getvalue(), repr(output.getvalue())
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_structured_handler_can_serialize_sdk_log_records(self):
        process = self.run_script("""\
import json
import logging
from urllib.error import URLError
import lite3_dev_server as sdk
records = []
class JSONHandler(logging.Handler):
    def emit(self, record): records.append(json.dumps(record.__dict__))
logging.getLogger('lite3_dev_server').addHandler(JSONHandler())
client = sdk.DevClient('http://robot.local:8080')
def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
try: client.status()
except sdk.DevClientError: pass
assert sdk.flush_logging(timeout=1)
assert len(records) == 1, records
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_debug_backlog_does_not_discard_a_connection_diagnosis(self):
        process = self.run_script("""\
import logging, threading
from unittest.mock import patch
from urllib.error import URLError
from tests.test_dev_client import Endpoint
import lite3_dev_server as sdk
entered, unblock = threading.Event(), threading.Event()
messages = []
class SlowHandler(logging.Handler):
    def emit(self, record):
        if not entered.is_set():
            entered.set()
            unblock.wait(2)
        messages.append(record.getMessage())
logger = logging.getLogger('lite3_dev_server')
logger.setLevel(logging.DEBUG)
logger.addHandler(SlowHandler())
endpoint = Endpoint()
try:
    with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
        client = sdk.DevClient('http://robot.local:8080')
        client.status()
        assert entered.wait(1)
        for _ in range(140): client.status()
        endpoint.failure = URLError(ConnectionRefusedError(61, 'refused'))
        try: client.status()
        except sdk.DevClientError: pass
finally:
    unblock.set()
assert sdk.flush_logging(timeout=2)
assert any('SSH tunnel' in message for message in messages), 'diagnosis was discarded'
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_blocked_diagnostic_does_not_delay_managed_cleanup(self):
        process = self.run_script("""\
import logging
import threading
from unittest.mock import patch
from urllib.error import URLError
from tests.test_error_diagnostics import PostureRejection
import lite3_dev_server as sdk
entered, unblock, finished = threading.Event(), threading.Event(), threading.Event()
class SlowHandler(logging.Handler):
    def emit(self, record):
        if record.name == 'lite3_dev_server.diagnostics':
            entered.set()
            unblock.wait(2)
class Disconnect(PostureRejection):
    def open(self, request, timeout):
        if request.full_url.endswith('/api/dog/stand-up'):
            raise URLError(ConnectionResetError(54, 'connection reset'))
        return super().open(request, timeout)
logger = logging.getLogger('lite3_dev_server')
logger.addHandler(SlowHandler())
endpoint = Disconnect()
try:
    with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
        client = sdk.ManagedClient('http://robot.local:8080')
        def run():
            client.standUp()
            finished.set()
        threading.Thread(target=run, daemon=True).start()
        assert entered.wait(1), 'diagnostic handler was not reached'
        assert finished.wait(.2), 'cleanup blocked on a diagnostic handler'
        assert endpoint.count('control/release') == 1
finally:
    unblock.set()
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_flush_rejects_invalid_timeout_values(self):
        for value in (-1, float('nan'), float('inf'), True, '1', 10 ** 1000):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(ValueError):
                    sdk.flush_logging(timeout=value)

    def test_public_flush_can_wait_for_queued_diagnostics(self):
        process = self.run_script("""\
import logging
from urllib.error import URLError
import lite3_dev_server as sdk
messages = []
class Collector(logging.Handler):
    def emit(self, record): messages.append(record.getMessage())
logging.getLogger('lite3_dev_server').addHandler(Collector())
client = sdk.DevClient('http://robot.local:8080')
def fail(*args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
client._opener.open = fail
try: client.status()
except sdk.DevClientError: pass
assert sdk.flush_logging(timeout=1)
assert any('SSH tunnel' in message for message in messages)
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_blocked_handler_does_not_delay_release(self):
        process = self.run_script("""\
import logging
import threading
from unittest.mock import patch
from tests.test_managed_client import ManagedEndpoint
import lite3_dev_server as sdk
entered, unblock, finished = threading.Event(), threading.Event(), threading.Event()
class SlowHandler(logging.Handler):
    def emit(self, record):
        if record.getMessage() == 'Control request POST /api/control/release':
            entered.set()
            unblock.wait(2)
logger = logging.getLogger('lite3_dev_server')
logger.setLevel(logging.DEBUG)
logger.addHandler(SlowHandler())
endpoint = ManagedEndpoint()
try:
    with patch('lite3_dev_server.client.build_opener', return_value=endpoint):
        client = sdk.DevClient('http://robot.local:8080', timeout=.05)
        client.acquire()
        def release():
            client.close()
            finished.set()
        worker = threading.Thread(target=release, daemon=True)
        worker.start()
        assert entered.wait(1), 'release log was not reached'
        assert finished.wait(.2), 'release blocked on a logging handler'
        assert endpoint.count('control/release') == 1
finally:
    unblock.set()
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_default_handler_does_not_take_logging_module_lock_during_emit(self):
        process = self.run_script("""\
import logging
from unittest.mock import patch
import lite3_dev_server
logger = logging.getLogger('lite3_dev_server')
handler = next(h for h in logger.handlers if getattr(h, '_lite3_default_handler', False))
record = logging.LogRecord('lite3_dev_server.http', logging.WARNING, '', 0, 'check', (), None)
with patch('logging.getLogger', side_effect=AssertionError('logging module lock acquired')):
    handler.handle(record)
""")
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_cli_stderr_remains_isolated_when_package_has_two_import_paths(self):
        process = self.run_script("""\
import logging, sys
from urllib.error import URLError
import lite3_dev_server
import src.lite3_dev_server.client as source_client
from src.lite3_dev_server import cli
logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format='HOST %(message)s')
class Failed:
    def open(self, *args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
source_client.build_opener = lambda *args, **kwargs: Failed()
raise SystemExit(cli.main(['--url', 'http://robot.local:8080']))
""")
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertFalse(json.loads(process.stdout)['ok'])
        self.assertIn('SSH tunnel', process.stderr)
        self.assertIn('ERROR', process.stderr)

    def test_cli_ignores_root_stdout_handler_for_diagnostics(self):
        process = self.run_script("""\
import logging, sys
from urllib.error import URLError
logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format='HOST %(message)s')
from lite3_dev_server import client, cli
class Failed:
    def open(self, *args, **kwargs): raise URLError(ConnectionRefusedError(61, 'refused'))
client.build_opener = lambda *args, **kwargs: Failed()
raise SystemExit(cli.main(['--url', 'http://robot.local:8080']))
""")
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertFalse(json.loads(process.stdout)['ok'])
        self.assertIn('SSH tunnel', process.stderr)
        self.assertIn('ERROR', process.stderr)

    def test_cli_keeps_json_stdout_free_of_diagnostics(self):
        process = self.run_script("""\
from urllib.error import URLError
from lite3_dev_server import client, cli
class Failed:
    def open(self, *args, **kwargs):
        raise URLError(ConnectionRefusedError(61, 'refused'))
client.build_opener = lambda *args, **kwargs: Failed()
raise SystemExit(cli.main(['--url', 'http://robot.local:8080']))
""")
        self.assertEqual(process.returncode, 1, process.stderr)
        self.assertFalse(json.loads(process.stdout)['ok'])
        self.assertNotIn('SSH tunnel', process.stdout)
        self.assertIn('SSH tunnel', process.stderr)
        self.assertIn('ERROR', process.stderr)
        self.assertNotIn('\x1b[', process.stderr)


if __name__ == '__main__':
    unittest.main()
