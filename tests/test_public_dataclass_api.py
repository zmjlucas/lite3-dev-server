"""Public SDK contracts against the hardware control service."""
import threading
import unittest
import warnings
from dataclasses import is_dataclass
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import _public_types as steps
from lite3.sdk._direct import DevClient
from lite3.server.control.service import ControlService
from tests.fixtures.arm import initialized_gateway
from tests.fixtures.http_connection import ControlEndpoint


class PublicDataclassTests(unittest.TestCase):
    def setUp(self):
        self.gateway, self.transport = initialized_gateway()
        for patcher in (patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001),
                        patch('lite3.server.arm.motion.UPDATE_INTERVAL', .005)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = ControlService(environment='dev', dog_enabled=False, arm_gateway=self.gateway)
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control, self.gateway)
        patcher = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patcher.start()
        self.addCleanup(patcher.stop)
        warning_context = warnings.catch_warnings()
        warning_context.__enter__()
        self.addCleanup(warning_context.__exit__, None, None, None)
        warnings.simplefilter('ignore', UserWarning)

    def test_camera_only_connection_rejects_control_before_sending_a_command(self):
        with patch('lite3.server.http.server.PROTOCOL_VERSION', '14'):
            with sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=None) as client:
                self.assertTrue(client.compatibility.camera)
                self.assertFalse(client.compatibility.control)
                with self.assertRaises(sdk.DevClientError):
                    client.emergency_stop()
                self.assertFalse(any(data is not None for _, data in self.endpoint.calls))

    def test_direct_partial_target_and_jog_use_full_names_and_dataclass_results(self):
        with sdk.ManagedClient('http://127.0.0.1:8080', startup_hook=None, poll_interval=.005) as client:
            with client.control(tolerance=sdk.Deg(2)) as session:
                result = session.arm.move_to(base=sdk.Deg(10), hand=sdk.Deg(-3),
                                             speed=sdk.Deg(359), acceleration=sdk.Deg(100000))
                self.assertTrue(is_dataclass(result))
                self.assertEqual(self.endpoint.bodies('arm/action')[-1]['targets'], {'b': 10, 'h': -3})
                session.arm.jog(elbow=sdk.Deg(2), speed=sdk.Deg(359), acceleration=sdk.Deg(100000))
                self.assertEqual(self.endpoint.bodies('arm/jog')[-1]['joint'], 'e')
                self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)
            observed = client.arm.sample()
            self.assertEqual(observed.position_deg.elbow, 2)
            self.assertEqual(observed.position_deg.hand, -3)

    def test_managed_arm_poll_recovers_from_one_timeout_without_resubmitting(self):
        request = self.endpoint.open
        lost_reply = False
        # Keep the operation pending until the client has polled it at least once.
        self.transport.read_release = threading.Event()
        self.addCleanup(self.transport.read_release.set)

        def drop_first_poll(message, timeout):
            nonlocal lost_reply
            response = request(message, timeout)
            if message.selector == '/api/arm/operation' and not lost_reply:
                lost_reply = True
                self.transport.read_release.set()
                response.close()
                raise TimeoutError('Lost operation reply')
            return response

        with patch.object(self.endpoint, 'open', side_effect=drop_first_poll), \
                sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.005, startup_hook=None) as robot:
            result = robot.arm.move_to(hand=sdk.Deg(10))
        self.assertTrue(lost_reply)
        self.assertEqual(result.phase, 'completed')
        self.assertGreaterEqual(len(self.endpoint.bodies('arm/operation')), 2)
        self.assertEqual(len(self.endpoint.bodies('arm/action')), 1)
        self.assertEqual(len(self.transport.targets), 1)

    def test_timeout_retains_typed_operation_and_can_be_stopped(self):
        with DevClient('http://127.0.0.1:8080') as client:
            client.acquire('timeout-contract')
            status = client.arm_action(sdk.ArmTargets(hand=sdk.Deg(10)), interpolation='quintic')
            with self.assertRaises(sdk.DevClientTimeout) as caught:
                client.wait_arm_operation(status.arm.hardware_operation.operation_id, timeout=.03, poll_interval=.005)
            self.assertTrue(is_dataclass(caught.exception.operation))
            self.assertEqual(caught.exception.operation.target_position_deg.hand, 10)
            client.arm_stop()
