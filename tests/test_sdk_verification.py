"""Strict and relaxed decisions through the public Python clients."""
import time
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import FeedbackUnavailable
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from lite3.server.dog.transitions import POSTURE_TOGGLE
from tests.fixtures.arm import FakeTransport
from tests.fixtures.control import DatagramSink, state_packet
from tests.fixtures.http_connection import ControlEndpoint

URL = 'http://127.0.0.1:8080'


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        self.transport = FakeTransport()
        self.control = ControlService(dog_enabled=False, arm_gateway=ArmMotionGateway(
            '/dev/testR5', transport=self.transport))
        self.control.start()
        self.addCleanup(self.control.close)
        self.endpoint = ControlEndpoint(self.control)
        opener = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        opener.start()
        self.addCleanup(opener.stop)
        self.actions = [sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(9))),
                        sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(18)))]
        feedback = self.transport.read_state()
        frozen = patch.object(self.transport, 'read_state', return_value=feedback)
        frozen.start()
        self.addCleanup(frozen.stop)

    def test_default_miss_stops_before_second_target_and_preserves_evidence(self):
        with sdk.ManagedClient(URL, startup_hook=None) as robot:
            with self.assertRaises(sdk.VerificationError) as exc:
                robot.run_sequence(self.actions)
        result = exc.exception.result
        self.assertEqual(result.reason_code, sdk.ReasonCode.TARGET_OUTSIDE_TOLERANCE)
        self.assertEqual(result.trace[0].operation.observed_position_deg.hand, 0)
        self.assertIsNone(result.trace[1])
        self.assertEqual(len(self.transport.targets), 1)
        self.assertFalse(self.control.status()['lease_active'])

    def test_mode_is_captured_once_and_each_miss_is_logged_once(self):
        sdk.set_default_strict(False)
        write = self.transport.write_targets

        def switch(*args):
            sdk.set_default_strict(True)
            write(*args)

        with patch.object(self.transport, 'write_targets', side_effect=switch), \
                sdk.ManagedClient(URL, startup_hook=None) as robot:
            with self.assertLogs('lite3.sdk', 'WARNING') as logs:
                result = robot.run_sequence(self.actions)
                sdk.flush_logging()
            self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
            self.assertEqual([step.phase for step in result.trace], ['failed', 'failed'])
            self.assertEqual(len(logs.records), 2)
            for index, record in enumerate(logs.records, 1):
                self.assertEqual(record.levelname, 'WARNING')
                self.assertIn('hand', record.getMessage())
                self.assertIn('{}/2'.format(index), record.getMessage())
            self.assertEqual([body['strict'] for body in self.endpoint.bodies('arm/action')], [False, False])
            with self.assertRaises(sdk.VerificationError) as exc:
                robot.run(self.actions[0])
            self.assertEqual(exc.exception.result.phase, 'failed')

    def test_initial_capability_check_names_the_blocked_step_before_any_dispatch(self):
        sdk.set_default_strict(False)
        with sdk.ManagedClient(URL, startup_hook=None) as robot:
            with self.assertLogs('lite3.sdk.diagnostics', 'ERROR') as logs:
                result = robot.run_sequence([self.actions[0], sdk.DogAction('move_forward')])
        self.assertEqual(result.trace, (None, None))
        self.assertFalse(self.transport.targets)
        self.assertIn('DogAction [2/2]', logs.output[0])

    def test_complete_target_without_readback_is_sent_once_and_warns_once(self):
        sdk.set_default_strict(False)
        self.transport.read_state.side_effect = FeedbackUnavailable()
        target = sdk.ArmTargets(base=sdk.Deg(10), shoulder=sdk.Deg(20), elbow=sdk.Deg(30),
                                wrist=sdk.Deg(40), hand=sdk.Deg(6))
        with sdk.ManagedClient(URL, poll_interval=.003, startup_hook=None) as robot:
            with self.assertLogs('lite3.sdk.diagnostics', 'WARNING') as logs:
                result = robot.run_sequence([sdk.ArmAction(target, timeout=.01), sdk.Stall(.001)])
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
        self.assertEqual(result.trace[0].phase, 'commanded_unverified')
        self.assertEqual(result.trace[0].reason_code, sdk.ReasonCode.FEEDBACK_UNAVAILABLE)
        self.assertEqual(len(self.transport.targets), 1)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('Starting position unavailable', logs.output[0])
        self.assertIn('Final arm feedback unavailable', logs.output[0])

    def test_missing_final_feedback_is_distinct_from_a_missing_start(self):
        with sdk.ManagedClient(URL, poll_interval=.003, startup_hook=None) as robot:
            reading = self.transport.read_state()
            self.transport.read_state.side_effect = [reading] + [FeedbackUnavailable()] * 8
            arm = sdk.ArmAction(self.actions[0].targets, timeout=.01)
            with self.assertRaises(sdk.VerificationError) as caught:
                robot.run(arm)
            result = caught.exception.result
            self.assertEqual(result.phase, 'commanded_unverified')
            self.assertEqual(result.operation.writes, 1)
            self.assertEqual(result.reason_code, sdk.ReasonCode.FEEDBACK_UNAVAILABLE)
            with self.assertRaises(sdk.ExecutionError) as blocked:
                robot.run(arm)
            self.assertEqual(blocked.exception.result.operation.writes, 0)
            sdk.set_default_strict(False)
            trace = robot.run_sequence([arm, sdk.Stall(.001)]).trace
            self.assertEqual(trace[0].phase, 'failed')
            self.assertIsNone(trace[1])

    def test_measured_miss_survives_a_release_failure_in_both_modes(self):
        request = self.endpoint.open

        def fail_release(message, timeout):
            reply = request(message, timeout)
            if message.full_url.endswith('/control/release'):
                reply.close()
                raise OSError('Lost release acknowledgement')
            return reply

        with patch.object(self.endpoint, 'open', side_effect=fail_release), \
                sdk.ManagedClient(URL, poll_interval=.003, startup_hook=None) as robot:
            for strict in (True, False):
                sdk.set_default_strict(strict)
                with self.assertRaises(sdk.CleanupError) as caught:
                    robot.run(self.actions[0])
                self.assertEqual(caught.exception.result.phase, 'failed')
                self.assertEqual(caught.exception.result.reason_code, sdk.ReasonCode.TARGET_OUTSIDE_TOLERANCE)


class DogRoutineTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sdk.set_default_strict, sdk.get_default_strict())
        sdk.set_default_strict(False)
        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        self.packet = None
        snapshot = receiver.snapshot

        def observe():
            if self.packet is not None:
                receiver._accept_datagram(self.packet, ('127.0.0.1', 50000))
            return snapshot()

        self.sink = DatagramSink()
        self.transport = FakeTransport()
        self.arm = sdk.ArmAction(sdk.ArmTargets(hand=sdk.Deg(25)))
        self.walk = sdk.DogAction('move_forward', duration=.2)
        self.control = ControlService(dog_host='127.0.0.1', dog_state=receiver, clock=clock,
                                      arm_gateway=ArmMotionGateway('/dev/testR5', transport=self.transport))
        self.endpoint = ControlEndpoint(self.control)
        for patcher in (patch.object(receiver, 'start'), patch.object(receiver, 'snapshot', side_effect=observe),
                        patch('lite3.server.control.service.socket.socket', return_value=self.sink),
                        patch('lite3.server.control.service.STOP_BURSTS', 1),
                        patch('lite3.sdk._client.build_opener', return_value=self.endpoint)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control.start()
        self.addCleanup(self.control.close)
        self.robot = sdk.ManagedClient(URL, startup_hook=None, poll_interval=.003, heartbeat_interval=.02,
                                       preparation_timeout=1)
        self.addCleanup(self.robot.close)

    def test_unconfirmed_standing_still_allows_an_independent_arm_target_after_zero(self):
        submit = self.endpoint.open
        warnings_at_dispatch = []

        def observe_dispatch(request, timeout):
            if request.full_url.endswith('/dog/action/sequence'):
                sdk.flush_logging()
                warnings_at_dispatch.extend(logs.output)
            return submit(request, timeout)

        with self.assertLogs('lite3.sdk.diagnostics', 'WARNING') as logs, \
                patch.object(self.endpoint, 'open', side_effect=observe_dispatch):
            result = self.robot.run_sequence([self.walk, self.arm])
        self.assertEqual(len(warnings_at_dispatch), 1)
        self.assertEqual(logs.output, warnings_at_dispatch)
        self.assertEqual(result.status, sdk.SequenceStatus.FINISHED)
        self.assertEqual(result.trace[0].reason_code, sdk.ReasonCode.FEEDBACK_UNAVAILABLE)
        self.assertIsNotNone(result.trace[0].status.dog.sequence.zeroed_at)
        self.assertEqual(result.trace[1].phase, 'completed')
        self.assertNotIn(POSTURE_TOGGLE, [item[0] for item in self.sink.packets])
        self.assertTrue(all('[1/2]' in item.getMessage() for item in logs.records))
        self.assertEqual(len(self.transport.targets), 1)

    def test_stop_after_confirmed_balance_loss_preserves_trace_and_allows_a_new_arm_request(self):
        self.packet = state_packet()

        def lose_balance(code, value):
            if code == 0x0140 and value:
                self.packet = state_packet(need_move=1)

        self.sink.after_send = lose_balance
        result = self.robot.run_sequence([self.walk, sdk.DogAction('turn_right'), self.arm])
        self.assertEqual(result.reason_code, sdk.ReasonCode.DOG_UNBALANCED)
        self.assertEqual(result.trace[0].reason_code, sdk.ReasonCode.DOG_UNBALANCED)
        self.assertEqual(result.trace[1:], (None, None))
        self.assertFalse(self.control.status()['lease_active'])
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')
        self.assertFalse(self.transport.targets)
        self.assertEqual(self.robot.run(self.arm).phase, 'completed')
        self.assertEqual(len(self.transport.targets), 1)
