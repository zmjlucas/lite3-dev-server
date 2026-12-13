"""Connection compatibility through the public managed clients."""
import asyncio
from contextlib import contextmanager, redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import lite3.sdk as sdk
from lite3 import _compatibility
from lite3.protocol.common import PROTOCOL_VERSION
from lite3.tools import launcher
from tests.test_managed_client import ManagedEndpoint


class Response(BytesIO):
    def __init__(self, release, control_protocol=PROTOCOL_VERSION):
        super().__init__(b'{}')
        self.headers = Message()
        if control_protocol is not None:
            self.headers.add_header('X-Lite3-Dev-Protocol', control_protocol)
        if release is not None:
            self.headers.add_header('X-Lite3-Release', release)


class Endpoint:
    def __init__(self, release, control_protocol=PROTOCOL_VERSION):
        self.release = release
        self.control_protocol = control_protocol
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request.full_url, request.data))
        return Response(self.release, self.control_protocol)


@contextmanager
def endpoint(release, control_protocol=PROTOCOL_VERSION):
    server = Endpoint(release, control_protocol)
    with patch('lite3.sdk._client.build_opener', return_value=server):
        yield server


class ManagedVersionTests(unittest.TestCase):
    def test_sync_entry_rejects_incompatible_server_before_hook_or_body(self):
        entered = []
        with endpoint(sdk.__version__, '8') as server:
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=lambda _: entered.append('hook'))
            with self.assertRaises(sdk.DevClientError):
                with client:
                    entered.append('body')
        self.assertEqual(entered, [])
        self.assertEqual([data for _, data in server.requests], [None])

    def test_sync_entry_warns_once_for_different_release(self):
        with endpoint('4.5.6') as server, self.assertLogs('lite3.sdk', level='WARNING') as logs:
            with sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None) as client:
                with client:
                    pass
            sdk.flush_logging(timeout=1)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('4.5.6', logs.output[0])
        self.assertIn(sdk.__version__, logs.output[0])
        self.assertEqual(len(server.requests), 1)

    def test_sync_entry_warns_if_server_release_is_unknown(self):
        with endpoint(None), self.assertLogs('lite3.sdk', level='WARNING') as logs:
            with sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None):
                pass
            sdk.flush_logging(timeout=1)
        self.assertIn('release', logs.output[0].lower())

    def test_sync_direct_action_raises_before_control_acquisition(self):
        with endpoint(sdk.__version__, '8') as server:
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(sdk.DevClientError):
                    client.run(sdk.DogAction('forward'))
            finally:
                client.close()
        self.assertEqual([data for _, data in server.requests], [None])

    def test_unavailable_server_keeps_the_managed_action_outcome(self):
        with endpoint(sdk.__version__) as server:
            def fail(request, timeout):
                server.requests.append((request.full_url, request.data))
                raise URLError('server unavailable')

            server.open = fail
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.DogAction('forward'))
                result = caught.exception.result
            finally:
                client.close()
        self.assertEqual(result.phase, 'unknown')
        self.assertEqual(result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
        self.assertEqual(len(server.requests), 2)

    def test_direct_camera_read_checks_control_protocol_first(self):
        with endpoint(sdk.__version__, '8') as server, \
                patch('lite3.sdk._camera.build_opener') as camera_opener:
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(sdk.DevClientError):
                    client.camera_sources()
            finally:
                client.close()
        self.assertEqual([data for _, data in server.requests], [None])
        camera_opener.return_value.open.assert_not_called()

    def test_invalid_camera_selection_fails_before_connecting(self):
        with endpoint(sdk.__version__) as server:
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                for arguments in ({'kind': 'invalid'}, {'kind': 'arm', 'source_id': 'arm'},
                                  {'source_id': ''}, {}):
                    with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                        client.get_camera_frame(**arguments)
            finally:
                client.close()
        self.assertEqual(server.requests, [])

    def test_http_error_with_incompatible_protocol_raises(self):
        with endpoint(sdk.__version__, '8') as server:
            def reject(request, timeout):
                response = Response(server.release, server.control_protocol)
                raise HTTPError(request.full_url, 503, 'unavailable', response.headers, response)

            server.open = reject
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(sdk.DevClientError):
                    client.run(sdk.DogAction('forward'))
            finally:
                client.close()

    def test_action_rejects_server_with_a_changed_protocol(self):
        with endpoint(sdk.__version__) as server:
            with sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None) as client:
                server.control_protocol = '8'
                with self.assertRaises(sdk.DevClientError):
                    client.run(sdk.DogAction('forward'))

    def test_action_rejects_protocol_change_before_acquiring_control(self):
        for sequence in (False, True):
            with self.subTest(sequence=sequence):
                server = ManagedEndpoint()
                original = server.open
                count = 0

                def change_protocol(request, timeout):
                    nonlocal count
                    response = original(request, timeout)
                    if request.full_url.endswith('/api/status'):
                        count += 1
                        if count == 3:
                            response.headers.replace_header('X-Lite3-Dev-Protocol', '8')
                    return response

                server.open = change_protocol
                with patch('lite3.sdk._client.build_opener', return_value=server):
                    with sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None) as client:
                        with self.assertRaises(sdk.DevClientError):
                            if sequence:
                                client.run_sequence([sdk.DogAction('forward'), sdk.DogAction('backward')])
                            else:
                                client.run(sdk.DogAction('forward'))
                self.assertEqual(server.acquisitions, 0)

    def test_sync_camera_timeout_includes_the_version_check(self):
        with endpoint(sdk.__version__) as server:
            original = server.open

            def delayed(request, timeout):
                time.sleep(min(timeout, .15))
                if timeout < .15:
                    raise URLError('request timed out')
                return original(request, timeout)

            server.open = delayed
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with patch.object(client._managed._camera, 'get_frame', return_value=object()) as camera:
                    before = time.monotonic()
                    with self.assertRaises(sdk.CameraClientError):
                        client.get_camera_frame('arm', timeout=.03)
                    self.assertLess(time.monotonic() - before, .12)
                    camera.assert_not_called()
            finally:
                client.close()

    def test_sync_close_during_entry_prevents_context_body(self):
        with endpoint(sdk.__version__) as server:
            started, release = threading.Event(), threading.Event()
            closing = threading.Event()
            original = server.open
            events = []

            def delayed(request, timeout):
                started.set()
                release.wait(1)
                return original(request, timeout)

            def enter():
                try:
                    with client:
                        events.append('body')
                except RuntimeError:
                    events.append('closed')

            def close():
                closing.set()
                client.close()

            server.open = delayed
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None)
            entrant = threading.Thread(target=enter)
            closer = threading.Thread(target=close)
            entrant.start()
            try:
                self.assertTrue(started.wait(1))
                closer.start()
                self.assertTrue(closing.wait(1))
                time.sleep(.01)
            finally:
                release.set()
                entrant.join(1)
                closer.join(1)
            self.assertEqual(events, ['closed'])

    def test_action_deadline_includes_a_concurrent_version_check(self):
        with endpoint(sdk.__version__) as server:
            started, release = threading.Event(), threading.Event()
            original = server.open

            def delayed(request, timeout):
                started.set()
                release.wait(1)
                return original(request, timeout)

            def observe():
                try:
                    client.get_status()
                except sdk.DevClientError:
                    pass

            server.open = delayed
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None, preparation_timeout=.03)
            worker = threading.Thread(target=observe)
            timer = threading.Timer(.25, release.set)
            worker.start()
            timer.start()
            try:
                self.assertTrue(started.wait(1))
                before = time.monotonic()
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run(sdk.DogAction('forward'))
                result = caught.exception.result
                elapsed = time.monotonic() - before
                self.assertEqual(result.phase, 'timed_out')
                self.assertLess(elapsed, .15)
                actions = [sdk.DogAction('forward'), sdk.Stall(.001)]
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run_sequence(actions)
                self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
                sdk.set_default_strict(False)
                for stopped in (caught.exception.result, client.run_sequence(actions)):
                    self.assertEqual(stopped.status, sdk.SequenceStatus.TIMED_OUT)
                    self.assertEqual(stopped.trace[0].phase, 'timed_out')
                    self.assertIsNone(stopped.trace[1])
            finally:
                release.set()
                worker.join(1)
                timer.cancel()
                timer.join()
                client.close()

    def test_deployed_release_takes_precedence_over_installed_distribution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '_build.json').write_text(json.dumps({'version': '0.11.0'}), encoding='utf-8')
            with endpoint('0.11.0'), patch.object(_compatibility, '__file__', str(root / 'lite3' / '_compatibility.py')), \
                    patch.object(_compatibility.metadata, 'version', return_value='0.7.0'), \
                    self.assertNoLogs('lite3.sdk', level='WARNING'):
                with sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None):
                    pass
                sdk.flush_logging(timeout=1)

    def test_new_motion_can_start_after_a_timed_out_compatibility_check(self):
        server = ManagedEndpoint()
        started, release = threading.Event(), threading.Event()
        original_open = server.open

        def delayed(request, timeout):
            if not started.is_set():
                started.set()
                release.wait(1)
            return original_open(request, timeout)

        server.open = delayed
        with patch('lite3.sdk._client.build_opener', return_value=server):
            client = sdk.ManagedClient('http://192.168.1.103:8080', startup_hook=None,
                                       preparation_timeout=.03, poll_interval=.001)
            self.addCleanup(client.close)

            def observe():
                try:
                    client.get_status()
                except sdk.DevClientError:
                    pass

            worker = threading.Thread(target=observe)
            worker.start()
            try:
                self.assertTrue(started.wait(1))
                with self.assertRaises(sdk.ExecutionError) as caught:
                    client.run_sequence([sdk.DogAction('forward'), sdk.DogAction('backward')])
            finally:
                release.set()
                worker.join(1)
            stopped = caught.exception.result
            self.assertEqual(stopped.status, sdk.SequenceStatus.TIMED_OUT)
            self.assertEqual(stopped.trace[0].phase, 'timed_out')
            self.assertIsNone(stopped.trace[1])
            self.assertEqual(server.submissions, 0)
            result = client.run_sequence([sdk.DogAction('backward'), sdk.Stall(.001)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED, result)
        self.assertEqual([step.phase for step in result.results], ['completed', 'completed'])
        self.assertEqual([item['name'] for item in server.bodies('dog/action/sequence')[0]['actions']], ['backward'])


class AsyncManagedVersionTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_camera_selection_fails_before_connecting(self):
        with endpoint(sdk.__version__) as server:
            client = sdk.AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(ValueError):
                    await client.get_camera_frame('invalid')
            finally:
                await client.aclose()
        self.assertEqual(server.requests, [])

    async def test_close_during_entry_keeps_the_event_loop_responsive(self):
        with endpoint(sdk.__version__) as server:
            started, release = threading.Event(), threading.Event()
            original = server.open

            def delayed(request, timeout):
                started.set()
                release.wait(1)
                return original(request, timeout)

            server.open = delayed
            client = sdk.AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None)
            timer = threading.Timer(.25, release.set)
            timer.start()
            entering = asyncio.create_task(client.__aenter__())
            closing = None
            try:
                self.assertTrue(await asyncio.get_running_loop().run_in_executor(None, started.wait, 1))
                closing = asyncio.create_task(client.aclose())
                before = time.monotonic()
                await asyncio.sleep(.01)
                self.assertLess(time.monotonic() - before, .15)
            finally:
                release.set()
                await asyncio.gather(entering, *( [closing] if closing else []), return_exceptions=True)
                timer.cancel()
                timer.join()
            with self.assertRaises(RuntimeError):
                entering.result()

    async def test_async_entry_rejects_incompatible_server_before_hook_or_body(self):
        entered = []

        async def hook(_):
            entered.append('hook')

        with endpoint(sdk.__version__, '8') as server:
            client = sdk.AsyncManagedClient('http://192.168.1.103:8080', startup_hook=hook)
            with self.assertRaises(sdk.DevClientError):
                async with client:
                    entered.append('body')
        self.assertEqual(entered, [])
        self.assertEqual([data for _, data in server.requests], [None])

    async def test_async_direct_action_raises_before_control_acquisition(self):
        with endpoint(sdk.__version__, '8') as server:
            client = sdk.AsyncManagedClient('http://192.168.1.103:8080', startup_hook=None)
            try:
                with self.assertRaises(sdk.DevClientError):
                    await client.run(sdk.DogAction('forward'))
            finally:
                await client.aclose()
        self.assertEqual([data for _, data in server.requests], [None])


class LauncherResponse(Response):
    def __init__(self, release, control_protocol=PROTOCOL_VERSION, camera_protocol='1'):
        super().__init__(release, control_protocol)
        self.status = 200
        self.headers.add_header('X-Lite3-Camera-Protocol', camera_protocol)

    def getheader(self, name):
        return self.headers.get(name)

    def geturl(self):
        return 'http://127.0.0.1:18080/'


@contextmanager
def launcher_transport(release, control_protocol=PROTOCOL_VERSION, camera_protocol='1'):
    response = LauncherResponse(release, control_protocol, camera_protocol)
    connection = MagicMock()
    connection.getresponse.return_value = response
    opener = MagicMock()
    opener.open.return_value = response
    with patch.object(launcher, 'HTTPConnection', return_value=connection), \
            patch.object(launcher, 'build_opener', return_value=opener), \
            patch.object(launcher.socket, 'socket'), patch.object(launcher.time, 'sleep'):
        yield


class LauncherVersionTests(unittest.TestCase):
    def test_existing_server_warns_for_a_compatible_different_release(self):
        process = MagicMock()
        process.poll.return_value = None
        with launcher_transport('4.5.6'), self.assertLogs('lite3.launcher', level='WARNING') as logs:
            launcher.wait_for_existing_server(process, 'http://127.0.0.1:18080/', 1)
        self.assertIn('4.5.6', logs.output[0])
        self.assertIn(sdk.__version__, logs.output[0])

    def test_native_view_rejects_incompatible_server_before_showing_url(self):
        for open_browser in (False, True):
            with self.subTest(open_browser=open_browser):
                process = MagicMock()
                process.poll.side_effect = [None, 0, 0]
                process.returncode = 0
                output = StringIO()
                with launcher_transport(sdk.__version__, camera_protocol='2'), \
                        patch.object(launcher.subprocess, 'Popen', return_value=process), \
                        redirect_stdout(output):
                    with self.assertRaises(RuntimeError):
                        launcher.run_foreground(['ssh'], 'http://127.0.0.1:18080/', open_browser, native=True)
                self.assertNotIn('Viewer:', output.getvalue())

    def test_native_view_without_browser_reports_release_difference(self):
        process = MagicMock()
        process.poll.side_effect = [None, None, 0, 0]
        process.returncode = 0
        with launcher_transport('4.5.6'), patch.object(launcher.subprocess, 'Popen', return_value=process), \
                redirect_stdout(StringIO()), self.assertLogs('lite3.launcher', level='WARNING') as logs:
            self.assertEqual(launcher.run_foreground(['ssh'], 'http://127.0.0.1:18080/', False, native=True), 0)
        self.assertIn('4.5.6', logs.output[0])


if __name__ == '__main__':
    unittest.main()
