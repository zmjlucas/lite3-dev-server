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
        self.manager.unit = Mock(side_effect=[self.active, self.stopped, self.active, self.started, self.started])
        self.manager.sockets = Mock(side_effect=['pid=42', 'pid=43'])
        self.manager.http_identity = Mock(return_value=('Ready', 'new'))
        self.manager.command = Mock()
        connection = patch.object(manage_service, 'HTTPConnection')
        self.connection = connection.start().return_value
        self.addCleanup(connection.stop)
        self.response = self.connection.getresponse.return_value
        self.response.getheader.return_value = '12'
        self.response.status = 200
        self.response.read.return_value = json.dumps(dict(pid=42, expires_at=time.monotonic() + 5)).encode()

    def test_running_service_grants_reservation_before_one_verified_restart(self):
        for protocol in ('11', '12'):
            with self.subTest(protocol=protocol), redirect_stdout(io.StringIO()):
                self.response.getheader.return_value = protocol
                self.manager.unit.side_effect = [self.active, self.stopped, self.active, self.started, self.started]
                self.manager.sockets.side_effect = ['pid=42', 'pid=43']
                self.manager.command.reset_mock()
                self.manager.restart()
                self.assertEqual(self.connection.request.call_args[0][:2], ('POST', '/api/deployment/reserve'))
                self.manager.command.assert_called_once_with(['systemctl', 'restart', manage_service.SERVICE], timeout=30)

    def legacy_status(self, **changes):
        status = dict(lease_active=False, dog={'phase': 'disarmed'}, arm={'hardware_operation': None})
        status.update(changes)
        self.response.getheader.side_effect = {'X-Lite3-Dev-Protocol': '10', 'X-Lite3-Camera-Protocol': '1'}.get
        self.response.status = 404
        reply = Mock(status=200, getheader=self.response.getheader)
        reply.read.return_value = json.dumps(status).encode()
        self.connection.getresponse.side_effect = [self.response, reply] * 2

    def test_protocol_10_idle_check_and_restart_read_control_status(self):
        self.legacy_status(arm={'elasticity_operation': {'phase': 'commanded_unverified'}})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(manage_service.main(['idle']), 0)
            self.manager.restart()
        self.assertEqual([call.args[:2] for call in self.connection.request.call_args_list],
                         [('POST', '/api/deployment/check'), ('GET', '/api/status'),
                          ('POST', '/api/deployment/reserve'), ('GET', '/api/status')])
        self.manager.command.assert_called_once_with(['systemctl', 'restart', manage_service.SERVICE], timeout=30)
        self.manager.http_identity.assert_called_once()

    def test_legacy_busy_or_incomplete_status_stops_activation(self):
        for change in (dict(lease_active=True), dict(dog={'phase': 'ready'}), dict(arm=None),
                       dict(arm={'hardware_operation': {'phase': 'moving'}}),
                       dict(arm={'elasticity_operation': {'phase': 'stopping'}}),
                       dict(arm={'operation': {'phase': 'preflight'}})):
            with self.subTest(change=change):
                self.legacy_status(**change)
                self.manager.unit.side_effect = [self.active, self.stopped]
                self.manager.sockets.side_effect = ['pid=42']
                with self.assertRaisesRegex(RuntimeError, 'idle|active|disarmed'):
                    self.manager.restart()
                self.manager.command.assert_not_called()

    def test_branch_upgrade_checks_the_installed_build_before_stopping_the_old_service(self):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            self.active['WorkingDirectory'] = directory
            self.manager.expect_build = 'sha256:' + '1' * 64
            manifest = Path(directory) / '_build.json'
            manifest.write_text(json.dumps({'build_id': 'sha256:' + '2' * 64}))
            with self.assertRaisesRegex(RuntimeError, 'build changed'):
                self.manager.prepare_activation(stop_current=True)
            self.manager.command.assert_not_called()

            manifest.write_text(json.dumps({'build_id': self.manager.expect_build}))
            self.manager.unit.side_effect = [self.active, self.stopped, self.active]
            self.legacy_status()
            self.manager.prepare_activation(stop_current=True)
            self.assertEqual(self.connection.request.call_args.args[:2], ('GET', '/api/status'))
            self.manager.command.assert_called_once_with(['systemctl', 'stop', manage_service.SERVICE], timeout=30)

    def test_a_detached_listener_prevents_any_service_change(self):
        self.manager.sockets.side_effect = ['pid=55']
        with self.assertRaisesRegex(RuntimeError, 'listener conflict'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_camera_only_service_stops_before_starting_the_selected_release(self):
        self.manager.unit.side_effect = [self.stopped, self.active, self.active, self.started, self.started]
        self.response.getheader.side_effect = {'X-Lite3-Camera-Protocol': '1'}.get
        self.response.status = 404
        with redirect_stdout(io.StringIO()):
            self.manager.restart()
        self.assertEqual([call.args[0] for call in self.manager.command.call_args_list],
                         [['systemctl', 'stop', manage_service.LEGACY_SERVICE],
                          ['systemctl', 'start', manage_service.SERVICE]])
        self.manager.http_identity.assert_called_once()

    def test_expiry_busy_control_and_wrong_process_prevent_restart(self):
        for status, body, reason in ((200, dict(pid=42, expires_at=time.monotonic()), 'expired'),
                                     (409, dict(error='busy'), 'busy'),
                                     (200, dict(pid=34, expires_at=time.monotonic() + 5), 'listener')):
            with self.subTest(reason=reason):
                self.manager.unit.side_effect = [self.active, self.stopped, self.active]
                self.manager.sockets.side_effect = ['pid=42']
                self.response.status = status
                self.response.read.return_value = json.dumps(body).encode()
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.manager.restart()
                self.manager.command.assert_not_called()

    def test_process_replacement_after_reservation_aborts_restart(self):
        changed = dict(self.active, ExecMainStartTimestampMonotonic='124')
        self.manager.unit.side_effect = [self.active, self.stopped, changed]
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_missing_http_reply_alone_cannot_establish_stopped_state(self):
        self.connection.getresponse.side_effect = ConnectionRefusedError()
        with self.assertRaisesRegex(RuntimeError, 'reserve'):
            self.manager.restart()
        self.manager.command.assert_not_called()

    def test_verified_stopped_service_uses_start(self):
        self.manager.unit.side_effect = [self.stopped, self.stopped, self.started, self.started]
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
