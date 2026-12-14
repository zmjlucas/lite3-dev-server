"""Exercise activation with a controlled systemd state and a local HTTP boundary."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from lite3.tools.remote import manage_service


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.active = dict(LoadState='loaded', MainPID='42', ActiveState='active', SubState='running',
                           ExecMainStartTimestampMonotonic='123')
        self.stopped = dict(LoadState='loaded', MainPID='0', ActiveState='inactive')
        self.started = dict(self.active, MainPID='43', ExecMainStartTimestampMonotonic='200')
        self.manager = manage_service.ServiceManager(expect_build='new')
        self.manager.unit = Mock(side_effect=[self.active, self.active, self.started, self.started])
        self.manager.sockets = Mock(side_effect=['pid=42', 'pid=43'])
        self.manager.http_identity = Mock(return_value=('Ready', 'new'))
        self.manager.command = Mock()
        connection = patch.object(manage_service, 'HTTPConnection')
        self.connection = connection.start().return_value
        self.addCleanup(connection.stop)
        self.response = self.connection.getresponse.return_value
        self.response.getheader.return_value = '13'
        self.response.status = 200
        self.response.read.return_value = json.dumps(dict(pid=42, expires_at=time.monotonic() + 5)).encode()

    def test_running_service_grants_reservation_before_one_verified_restart(self):
        for protocol in ('12', '13'):
            with self.subTest(protocol=protocol), redirect_stdout(io.StringIO()):
                self.response.getheader.return_value = protocol
                self.manager.unit.side_effect = [self.active, self.active, self.started, self.started]
                self.manager.sockets.side_effect = ['pid=42', 'pid=43']
                self.manager.command.reset_mock()
                self.manager.restart()
                self.assertEqual(self.connection.request.call_args[0][:2], ('POST', '/api/deployment/reserve'))
                self.manager.command.assert_called_once_with(['systemctl', 'restart', manage_service.SERVICE], timeout=30)

    def test_unrecognized_control_protocol_blocks_restart(self):
        self.response.getheader.return_value = 'unknown'
        with self.assertRaisesRegex(RuntimeError, 'Unsupported Lite3 protocol'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_installed_build_must_match_the_requested_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = 'sha256:' + '1' * 64
            (root / '_build.json').write_text(json.dumps({'build_id': expected}))
            self.assertEqual(manage_service.installed_build(root, expected), expected)
            with self.assertRaisesRegex(RuntimeError, 'build changed'):
                manage_service.installed_build(root, 'sha256:' + '2' * 64)

    def test_a_detached_listener_prevents_any_service_change(self):
        self.manager.sockets.side_effect = ['pid=55']
        with self.assertRaisesRegex(RuntimeError, 'listener conflict'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_expiry_busy_control_and_wrong_process_prevent_restart(self):
        for status, body, reason in ((200, dict(pid=42, expires_at=time.monotonic()), 'expired'),
                                     (409, dict(error='busy'), 'busy'),
                                     (200, dict(pid=34, expires_at=time.monotonic() + 5), 'listener')):
            with self.subTest(reason=reason):
                self.manager.unit.side_effect = [self.active, self.active]
                self.manager.sockets.side_effect = ['pid=42']
                self.response.status = status
                self.response.read.return_value = json.dumps(body).encode()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.manager.restart()
                self.manager.command.assert_not_called()

    def test_process_replacement_after_reservation_aborts_restart(self):
        changed = dict(self.active, ExecMainStartTimestampMonotonic='124')
        self.manager.unit.side_effect = [self.active, changed]
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_missing_http_reply_alone_cannot_establish_stopped_state(self):
        self.connection.getresponse.side_effect = ConnectionRefusedError()
        with self.assertRaisesRegex(RuntimeError, 'reserve'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_verified_stopped_service_uses_start(self):
        self.manager.unit.side_effect = [self.stopped, self.started, self.started]
        self.manager.sockets.side_effect = ['', 'pid=43']
        with redirect_stdout(io.StringIO()):
            self.manager.restart()
        self.manager.command.assert_called_once_with(['systemctl', 'start', manage_service.SERVICE], timeout=30)
        self.connection.request.assert_not_called()

    def test_unexpected_build_reports_both_identities_without_second_restart(self):
        self.manager.http_identity.return_value = ('Ready', 'old')
        with self.assertRaisesRegex(RuntimeError, 'expected new, received old'):
            self.manager.restart()
        self.manager.command.assert_called_once()
