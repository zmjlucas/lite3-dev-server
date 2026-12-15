"""Exercise activation with a controlled systemd state and a local HTTP boundary."""
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from lite3.deployment.remote_helpers import manage_service


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.active = dict(LoadState='loaded', MainPID='42', ActiveState='active', SubState='running',
                           ExecMainStartTimestampMonotonic='123')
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
        self.response.getheader.return_value = '15'
        self.response.status = 200
        self.response.read.return_value = json.dumps(dict(pid=42, expires_at=time.monotonic() + 5)).encode()

    def test_running_service_grants_reservation_before_one_verified_restart(self):
        for protocol in ('12', '13', '14', '15'):
            with self.subTest(protocol=protocol), redirect_stdout(io.StringIO()):
                self.response.getheader.return_value = protocol
                self.manager.unit.side_effect = [self.active, self.active, self.started, self.started]
                self.manager.sockets.side_effect = ['pid=42', 'pid=43']
                self.manager.command.reset_mock()
                self.manager.restart()
                self.assertEqual(self.connection.request.call_args[0][:2], ('POST', '/api/deployment/reserve'))
                self.manager.command.assert_called_once_with(['systemctl', 'restart', manage_service.SERVICE], timeout=30)

    def test_initial_start_and_conflicting_listener(self):
        inactive = dict(self.active, MainPID='0', ActiveState='inactive')
        with redirect_stdout(io.StringIO()):
            self.manager.unit.side_effect = [inactive, self.started, self.started]
            self.manager.sockets.side_effect = ['', 'pid=43']
            self.manager.restart()
        self.manager.command.assert_called_once_with(['systemctl', 'start', manage_service.SERVICE], timeout=30)
        self.manager.command.reset_mock()
        for state, sockets, reason in ((inactive, 'pid=23', 'listener conflict'),
                                       (dict(inactive, LoadState='not-found'), '', 'not-found')):
            with self.subTest(reason=reason):
                self.manager.unit.side_effect = [state]
                self.manager.sockets.side_effect = [sockets]
                with self.assertRaisesRegex(RuntimeError, reason):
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

    def test_rollback_verifies_protocols_for_the_selected_release(self):
        build = 'sha256:' + 'a' * 64
        headers = {'X-Lite3-Build': build}
        self.response.getheader.side_effect = headers.get
        self.response.read.return_value = json.dumps(dict(environment='dist', mode='hardware')).encode()
        with tempfile.TemporaryDirectory() as directory:
            for version, control, camera in (('0.14.0', '14', '2'), ('1.0.0', '15', '3')):
                manifest = dict(version=version, build_id=build)
                (Path(directory) / '_build.json').write_text(json.dumps(manifest), encoding='utf-8')
                manager = manage_service.ServiceManager(expect_build=build)
                manager.select_release(Path(directory))
                headers.update({'X-Lite3-Release': version, 'X-Lite3-Dev-Protocol': control,
                                'X-Lite3-Camera-Protocol': camera})
                self.assertEqual(manager.http_identity()[1], build)
                headers['X-Lite3-Camera-Protocol'] = '3' if camera == '2' else '2'
                with self.assertRaisesRegex(RuntimeError, 'protocol'):
                    manager.http_identity()
                headers['X-Lite3-Release'] = '1.0.0' if version == '0.14.0' else '0.14.0'
                headers['X-Lite3-Dev-Protocol'] = '15' if control == '14' else '14'
                with self.assertRaisesRegex(RuntimeError, 'release'):
                    manager.http_identity()

    def test_unexpected_build_reports_both_identities_without_second_restart(self):
        self.manager.http_identity.return_value = ('Ready', 'old')
        with self.assertRaisesRegex(RuntimeError, 'expected new, received old'):
            self.manager.restart()
        self.manager.command.assert_called_once()
