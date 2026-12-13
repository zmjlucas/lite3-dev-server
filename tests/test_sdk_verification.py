"""Strict and relaxed decisions through the public Python clients."""
import asyncio
import time
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import FeedbackUnavailable
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from lite3.server.dog.transitions import POSTURE_TOGGLE
from tests.test_control import DatagramSink
from tests.test_dog_state import state_packet
from tests.test_continuous_managed import ControlEndpoint
from tests.test_managed_client import ManagedEndpoint
from tests.test_r5_full_control import FakeTransport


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
                result = robot.run_sequence([self.actions[0], sdk.DogAction('forward')])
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

    def test_rejected_jog_cannot_advance_even_in_relaxed_mode(self):
        sdk.set_default_strict(False)
        with sdk.ManagedClient(URL, startup_hook=None) as robot:
            jog = sdk.ArmJog('base', sdk.Deg(175))
            result = robot.run_sequence([jog, self.actions[0]])
        self.assertEqual(result.status, sdk.SequenceStatus.FAILED)
        self.assertEqual(result.reason_code, sdk.ReasonCode.COMMAND_CONSTRUCTION_FAILED)
        self.assertIsNone(result.trace[1])
        self.assertEqual(self.transport.targets, [])

    def test_async_write_fault_is_an_execution_error_after_release(self):
        self.transport.failed = True

        async def run():
            async with sdk.AsyncManagedClient(URL, startup_hook=None) as robot:
                with self.assertRaises(sdk.ExecutionError) as exc:
                    await robot.run(self.actions[0])
                self.assertEqual(exc.exception.result.reason_code, sdk.ReasonCode.TRANSPORT_ERROR)
                self.assertFalse(self.control.status()['lease_active'])

        asyncio.run(run())

    def test_missing_dog_feedback_relaxes_direct_preflight_but_keeps_toggle_direction(self):
        endpoint = ManagedEndpoint()
        dog = endpoint.state['dog']
        dog.update(phase='ready', crawl_supported=True)
        dog['feedback'].update(fresh=False, standing=False, motion_ready=False)
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            robot = sdk.DevClient(URL, target='hardware')
            robot.acquire()
            self.assertFalse(robot.preflight('dog/action').ok)
            sdk.set_default_strict(False)
            self.assertTrue(robot.preflight('dog/action').ok)
            self.assertTrue(robot.preflight('dog/toggle-crawl').ok)
            self.assertFalse(robot.preflight('dog/stand-up').ok)
            robot.dog_action('forward', duration=.1)
            self.assertIs(endpoint.bodies('dog/action')[0]['strict'], False)

    def test_direct_wait_reports_the_submitted_mode_even_if_the_default_changes(self):
        sdk.set_default_strict(False)
        robot = sdk.DevClient(URL, target='hardware')
        robot.acquire()
        with self.assertLogs('lite3.sdk.diagnostics', 'WARNING') as logs:
            operation = robot.arm_action(self.actions[0].targets).arm.hardware_operation
            sdk.set_default_strict(True)
            observed = robot.wait_arm_operation(operation.operation_id, poll_interval=.003)
            sdk.flush_logging()
        robot.release()
        self.assertEqual(observed.phase, 'failed')
        self.assertEqual([item.levelname for item in logs.records], ['WARNING'])
        self.assertIn('hand target 9°', logs.output[0])
        self.assertIn('measured 0°', logs.output[0])

    def test_movement_at_the_deadline_warns_once_even_when_the_position_passes(self):
        current = self.transport.read_state()
        current.update(moving=True, position_deg=self.transport.position)
        self.transport.read_state.return_value = current
        with sdk.ManagedClient(URL, startup_hook=None, poll_interval=.003) as robot:
            with self.assertLogs('lite3.sdk.diagnostics', 'WARNING') as logs:
                result = robot.run(sdk.ArmAction(self.actions[0].targets, timeout=.01))
            self.assertEqual(result.phase, 'completed')
            self.assertTrue(result.operation.observed_moving)
            self.assertEqual([item.levelname for item in logs.records], ['WARNING'])
            self.assertIn('movement', logs.output[0])

    def test_lost_tolerance_after_an_initial_skip_cannot_prove_delivery(self):
        sdk.set_default_strict(False)
        start = self.transport.read_state()
        start['position_deg']['h'] = 9
        start['moving'] = True
        self.transport.read_state.side_effect = [start, FakeTransport().read_state()]
        with sdk.ManagedClient(URL, startup_hook=None, poll_interval=.003) as robot:
            result = robot.run_sequence([sdk.ArmAction(self.actions[0].targets, timeout=.01), sdk.Stall(.001)])
        self.assertEqual(result.trace[0].operation.writes, 0)
        self.assertEqual(result.status, sdk.SequenceStatus.FAILED)
        self.assertIsNone(result.trace[1])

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
        self.walk = sdk.DogAction('forward', duration=.2)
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

    def test_hold_release_timeout_obeys_the_snapshot_and_keeps_the_stop_status(self):
        self.packet = state_packet()
        self.robot.run(sdk.SetHolding(True))
        sdk.set_default_strict(True)
        with self.assertRaises(sdk.ExecutionError) as caught:
            self.robot.run(sdk.SetHolding(False, timeout=1e-9))
        self.assertEqual(caught.exception.result.reason_code, sdk.ReasonCode.ACTION_TIMEOUT)
        self.assertFalse(caught.exception.result.status.lease_active)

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

    def test_held_and_timed_standing_preserve_the_unverified_result(self):
        for action in (sdk.SetHolding(True), sdk.StandStill(.01)):
            result = self.robot.run(action)
            self.assertEqual(result.phase, 'commanded_unverified')
            self.assertEqual(result.reason_code, sdk.ReasonCode.FEEDBACK_UNAVAILABLE)
            self.assertTrue(self.control.status()['lease_active'])
        self.robot.run(sdk.SetHolding(False))
        self.assertFalse(self.control.status()['lease_active'])
        self.assertNotIn(POSTURE_TOGGLE, [item[0] for item in self.sink.packets])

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

    def test_preparation_rejection_has_a_reason_without_an_action_id(self):
        self.packet = state_packet(need_move=1)
        with self.assertLogs('lite3.sdk.diagnostics', 'ERROR') as logs:
            result = self.robot.run_sequence([self.walk, self.arm])
        self.assertEqual(result.reason_code, sdk.ReasonCode.DOG_UNBALANCED)
        self.assertEqual(result.trace, (None, None))
        self.assertEqual(len(logs.records), 1)
        self.assertIn('DogAction [1/2]', logs.output[0])

    def test_explicit_posture_timeout_keeps_the_single_toggle_and_action_id(self):
        self.packet = state_packet()
        with patch('lite3.server.dog.posture.POSTURE_TIMEOUT', .25):
            sdk.set_default_strict(True)
            with self.assertRaises(sdk.VerificationError) as caught:
                self.robot.run(sdk.DogPosture('lieDown'))
            result = caught.exception.result
            self.assertTrue(result.action_id)
            self.assertEqual(result.reason_code, sdk.ReasonCode.FEEDBACK_UNAVAILABLE)
            sdk.set_default_strict(False)
            outcome = self.robot.run_sequence([sdk.DogPosture('lieDown'), self.arm])
            self.assertEqual(outcome.status, sdk.SequenceStatus.FINISHED)
            self.assertEqual(outcome.trace[0].phase, 'commanded_unverified')
        self.assertEqual(sum(item[0] == POSTURE_TOGGLE for item in self.sink.packets), 2)
        self.assertEqual(len(self.transport.targets), 1)

    def test_direct_client_reports_balance_fault_once_when_status_is_polled(self):
        self.packet = state_packet()
        direct = sdk.DevClient(URL, target='hardware')
        direct.acquire()
        direct.stand_up_if_not()
        deadline = time.monotonic() + 1
        while direct.heartbeat().dog.phase != 'ready':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.004)
        action_id = direct.dog_action('forward', duration=1).dog.action.id
        self.packet = state_packet(need_move=1)
        with self.assertLogs('lite3.sdk.diagnostics', 'ERROR') as logs:
            self.assertEqual(direct.status().dog.action.reason_code, 'dog_unbalanced')
            direct.status()
            direct.dog_action_status(action_id)
            sdk.flush_logging()
        self.assertEqual(len(logs.records), 1)
        self.assertIn('balance', logs.output[0])

    def test_a_stop_during_preparation_preserves_the_cause(self):
        self.packet = state_packet()

        def lose_balance(code, value):
            self.packet = state_packet(need_move=1)

        self.sink.after_send = lose_balance
        result = self.robot.run(self.walk)
        self.assertEqual(result.reason_code, sdk.ReasonCode.DOG_UNBALANCED)
        self.assertIsNone(result.action_id)
        self.assertEqual(self.control.status()['dog']['phase'], 'disarmed')
