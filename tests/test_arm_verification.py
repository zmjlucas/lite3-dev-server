"""R5 command delivery and position checks at the serial and SDK boundaries."""
import os
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.sdk import ArmElasticityOperation, ArmHardwareOperation, _records
from lite3.server.arm import worker
from lite3.server.arm.gateway import ArmGateway
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from tests.test_arm_action_skip import SerialPort
from tests.test_arm_motion import ManualClock
from tests.test_r5_full_control import FakeTransport, finish


GOAL = dict(b=10, s=20, e=30, w=40, h=6)


class TimedPort(SerialPort):
    def __init__(self, clock, missing=()):
        super().__init__(dict(GOAL, h=0))
        self.clock = clock
        self.missing = missing
        self.queries = []

    def reset_input_buffer(self):
        self.queries.append(self.clock())
        super().reset_input_buffer()

    def read(self, count):
        if len(self.queries) in self.missing:
            self.clock.now += 2.
            return b''
        return super().read(count)


class ArmVerificationTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        timer = patch.object(worker, 'time', SimpleNamespace(monotonic=self.clock))
        timer.start()
        self.addCleanup(timer.stop)

    def gateway(self, transport):
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        self.addCleanup(gateway.close)
        return gateway

    def serial_gateway(self, port):
        # Use the worker protocol over pipes with a controlled serial port.
        session = SerialSession('/dev/testR5')
        session._port = port
        serial = patch.object(worker, 'SerialSession', return_value=session)
        serial.start()
        self.addCleanup(serial.stop)
        incoming, request = os.pipe()
        response, outgoing = os.pipe()
        reader, writer = os.fdopen(incoming, 'rb'), os.fdopen(outgoing, 'wb')
        self.addCleanup(reader.close)
        self.addCleanup(writer.close)
        thread = threading.Thread(target=worker.serve, args=('/dev/testR5', reader, writer), daemon=True)
        thread.start()
        self.addCleanup(thread.join, .5)
        transport = ArmGateway('/dev/testR5', clock=self.clock)
        transport._process = SimpleNamespace(stdin=os.fdopen(request, 'wb'), stdout=os.fdopen(response, 'rb'),
                                             poll=lambda: 0, wait=thread.join)
        return self.gateway(transport)

    def test_unanswered_query_keeps_the_worker_available_for_the_next_command(self):
        port = TimedPort(self.clock, missing={1})
        gateway = self.serial_gateway(port)
        with self.assertRaises((OSError, RuntimeError)):
            gateway.read_state()
        self.assertFalse(gateway.status()['reconnect_required'])
        result = finish(gateway, gateway.action(GOAL, 200))
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual([frame['T'] for frame in port.commands], [105, 105, 122, 105])

    def test_missing_required_feedback_stops_a_default_full_move_before_writing(self):
        port = TimedPort(self.clock, missing={1})
        gateway = self.serial_gateway(port)
        result = finish(gateway, gateway.action(GOAL, 200))
        self.assertEqual((result['phase'], result.get('reason_code')), ('failed', 'feedback_unavailable'))
        self.assertFalse(result['action_started'])
        self.assertEqual([frame['T'] for frame in port.commands], [105])
        self.assertFalse(gateway.status()['reconnect_required'])
        public = _records.from_wire(ArmHardwareOperation, _records.arm_operation(result))
        self.assertEqual(public.reason_code, 'feedback_unavailable')
        self.assertIsNone(public.target_position_deg)

    def test_relaxed_full_move_can_start_after_a_missing_read_and_verify_the_goal(self):
        port = TimedPort(self.clock, missing={1})
        gateway = self.serial_gateway(port)
        operation = gateway.action(GOAL, 200, strict=False, timeout=.5)
        result = finish(gateway, operation)
        self.assertEqual([frame['T'] for frame in port.commands], [105, 122, 105])
        self.assertEqual(result['phase'], 'completed')
        public = _records.from_wire(ArmHardwareOperation, _records.arm_operation(result))
        self.assertTrue(public.initial_feedback_unavailable)
        self.assertAlmostEqual(public.observed_position_deg.hand, 6.)
        self.assertTrue(public.action_started)
        self.assertFalse(public.stop_verified)

    def test_a_relaxed_partial_target_quintic_or_jog_needs_its_own_starting_sample(self):
        port = TimedPort(self.clock, missing={2, 3, 4})
        gateway = self.serial_gateway(port)
        gateway.read_state()
        for command, args, options in ((gateway.action, ({'h': 6}, 200), {}),
                                       (gateway.action, (GOAL, 200), {'interpolation': 'quintic'}),
                                       (gateway.jog, ('h', 6, 30, 200), {})):
            with self.subTest(action=command.__name__, options=options):
                operation = command(*args, strict=False, **options)
                result = _records.arm_operation(finish(gateway, operation, timeout=.25))
                self.assertEqual((result['phase'], result['reason_code']), ('failed', 'feedback_unavailable'))
                self.assertFalse(result['action_started'])
                self.assertEqual(result['writes'], 0)
                self.assertIsNone(result['observed_position_deg'])
        self.assertEqual([frame['T'] for frame in port.commands], [105, 105, 105, 105])

    def test_relaxed_preparation_budget_still_stops_a_late_read_before_the_first_write(self):
        port = TimedPort(self.clock, missing={1})
        gateway = self.serial_gateway(port)
        operation = gateway.action(GOAL, 200, strict=False, preparation_timeout=1.)
        result = _records.arm_operation(finish(gateway, operation))
        self.assertEqual((result['phase'], result.get('reason_code')), ('timed_out', 'preparation_timeout'))
        self.assertEqual(result['writes'], 0)
        self.assertEqual([frame['T'] for frame in port.commands], [105])
        self.assertFalse(gateway.status()['reconnect_required'])

    def test_gateway_rejects_numeric_strict_before_using_serial(self):
        transport = FakeTransport()
        gateway = self.gateway(transport)
        for command, args in ((gateway.action, (GOAL, 200)), (gateway.jog, ('h', 6, 30, 200))):
            with self.subTest(action=command.__name__):
                with self.assertRaisesRegex((TypeError, ValueError), 'boolean'):
                    command(*args, strict=0)
        self.assertFalse(transport.read_entered.is_set())

    def test_missing_final_feedback_keeps_the_full_write_and_waits_through_the_deadline(self):
        for strict, missing, starts in ((True, {2, 3, 4}, [100., 100., 102., 104.]),
                                        (False, {1, 2, 3, 4}, [100., 102., 104., 106.])):
            with self.subTest(strict=strict):
                self.clock.now = 100.
                port = TimedPort(self.clock, missing=missing)
                gateway = self.serial_gateway(port)
                operation = gateway.action(GOAL, 200, strict=strict, timeout=2.5)
                result = finish(gateway, operation)
                self.assertEqual(port.queries, starts)
                self.assertEqual((result['phase'], result.get('reason_code')),
                                 ('commanded_unverified', 'feedback_unavailable'))
                public = _records.from_wire(ArmHardwareOperation, _records.arm_operation(result))
                self.assertEqual(public.writes, 1)
                self.assertEqual(public.commanded_position_deg.hand, 6.)
                self.assertEqual(public.initial_feedback_unavailable, not strict)
                if strict:
                    self.assertEqual(public.observed_position_deg.hand, 0.)
                else:
                    self.assertIsNone(public.observed_position_deg)
                self.assertFalse(gateway.status()['reconnect_required'])
                followup = finish(gateway, gateway.action(GOAL, 200, strict=False))
                self.assertEqual((followup['phase'], followup['writes']), ('completed', 0))
                self.assertEqual([frame['T'] for frame in port.commands], [105, 122, 105, 105, 105, 105])

    def test_stale_feedback_cannot_verify_a_relaxed_direct_target(self):
        clock = self.clock

        class Stale(FakeTransport):
            def read_state(self):
                clock.now += 2.1
                return super().read_state()

        transport = Stale()
        gateway = self.gateway(transport)
        operation = gateway.action(GOAL, 200, strict=False, timeout=.1)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'commanded_unverified')
        self.assertEqual([target for target, _, _ in transport.targets], [GOAL])
        self.assertIsNone(_records.arm_operation(result)['observed_position_deg'])
        self.assertFalse(gateway.status()['reconnect_required'])

    def test_missing_feedback_after_a_moving_skip_cannot_confirm_a_write(self):
        clock = self.clock

        class Moving(FakeTransport):
            def read_state(self):
                clock.now += .1
                if self.read_entered.is_set():
                    raise worker.FeedbackUnavailable()
                return dict(super().read_state(), moving=True)

        transport = Moving()
        gateway = self.gateway(transport)
        result = finish(gateway, gateway.action({'h': 5}, 200, strict=False, timeout=.15))
        self.assertEqual((result['phase'], result.get('reason_code')), ('failed', 'feedback_unavailable'))
        self.assertIsNone(_records.arm_operation(result)['commanded_position_deg'])
        self.assertEqual(transport.targets, [])
        self.assertTrue(result['observed_moving'])

    def test_an_incomplete_trajectory_stays_failed_even_if_the_measurement_reaches_the_goal(self):
        clock = self.clock

        class Interrupted(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                self.position['h'] = 6
                clock.now += 1.

        transport = Interrupted()
        gateway = self.gateway(transport)
        operation = gateway.action(GOAL, 200, strict=False, interpolation='quintic', timeout=.5)
        result = finish(gateway, operation)
        self.assertEqual((result['phase'], result.get('reason_code')), ('failed', 'incomplete_command'))
        public = _records.from_wire(ArmHardwareOperation, _records.arm_operation(result))
        self.assertEqual(public.writes, 1)
        self.assertEqual(public.commanded_position_deg.hand, 0)
        self.assertEqual(public.observed_position_deg.hand, 6)
        self.assertFalse(gateway.status()['reconnect_required'])

    def test_unverified_delivery_requires_a_complete_goal_and_a_valid_start(self):
        port = TimedPort(self.clock, missing={1, 2, 3})
        gateway = self.serial_gateway(port)
        result = finish(gateway, gateway.action(GOAL, 200, strict=False, timeout=1))
        self.assertEqual(_records.arm_operation(result)['phase'], 'commanded_unverified')
        for changes in (dict(requested_targets={'h': 6}), dict(interpolation='quintic'),
                        dict(writes=0, commanded_position_deg=None), dict(action_started=False),
                        dict(commanded_position_deg=dict(GOAL, h=0)),
                        dict(reason_code='target_outside_tolerance')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                _records.arm_operation(dict(result, **changes))

    def test_a_measured_miss_cannot_hide_an_incomplete_command(self):
        clock = self.clock

        class Interrupted(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                clock.now += 1.

        gateway = self.gateway(Interrupted())
        operation = gateway.action(GOAL, 200, interpolation='quintic', timeout=.5)
        result = _records.arm_operation(finish(gateway, operation))
        self.assertEqual(result['reason_code'], 'incomplete_command')
        with self.assertRaises(ValueError):
            _records.arm_operation(dict(result, reason_code='target_outside_tolerance'))

    def test_broken_io_latches_a_transport_fault_without_resending(self):
        for failure, expected in (('query', [105]), ('read', [105]), ('write', [105, 122]),
                                  ('final', [105, 122, 105])):
            class BrokenPort(TimedPort):
                def write(self, data):
                    count = super().write(data)
                    if (failure == 'query' and len(self.commands) == 1 or
                            failure == 'write' and self.commands[-1]['T'] == 122):
                        return count - 1
                    return count

                def read(self, count):
                    if failure == 'read' or failure == 'final' and len(self.queries) == 2:
                        raise TimeoutError('Serial device failed')
                    return super().read(count)

            with self.subTest(failure=failure):
                port = BrokenPort(self.clock)
                gateway = self.serial_gateway(port)
                result = finish(gateway, gateway.action(GOAL, 200, strict=False))
                self.assertEqual([frame['T'] for frame in port.commands], expected)
                self.assertEqual((result['phase'], result.get('reason_code')), ('fault', 'transport_error'))
                self.assertTrue(gateway.status()['reconnect_required'])
                self.assertEqual(result['writes'], int(failure == 'final'))

    def test_shared_stop_preserves_the_balance_fault_through_cancellation(self):
        for record in (ArmHardwareOperation, ArmElasticityOperation):
            entered, release = threading.Event(), threading.Event()

            class PausedPort(TimedPort):
                def write(self, data):
                    count = super().write(data)
                    if self.commands[-1]['T'] != 105:
                        entered.set()
                        release.wait(1)
                    return count

            with self.subTest(record=record.__name__):
                gateway = self.serial_gateway(PausedPort(self.clock))
                operation = (gateway.action(GOAL, 200) if record is ArmHardwareOperation
                             else gateway.set_adaptive_elasticity(True, 200))
                try:
                    self.assertTrue(entered.wait(.5))
                    stopped = gateway.stop('Dog lost balance.', reason_code='dog_unbalanced')
                    self.assertEqual(stopped['phase'], 'stopping')
                    gateway.stop('release')
                finally:
                    release.set()
                result = _records.from_wire(record, _records.arm_operation(finish(gateway, operation)))
                self.assertEqual((result.phase, result.reason_code), ('cancelled', 'dog_unbalanced'))
                self.assertEqual(result.writes, 1)
                self.assertFalse(result.stop_verified)

    def test_public_operation_distinguishes_invalid_jog_from_a_measured_miss(self):
        class Missed(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                self.position['h'] = 0

        gateway = self.gateway(Missed())
        rejected = finish(gateway, gateway.jog('h', 46, 5, 200))
        missed = finish(gateway, gateway.action(GOAL, 200))
        for result, code, writes in ((rejected, 'command_construction_failed', 0),
                                     (missed, 'target_outside_tolerance', 1)):
            with self.subTest(reason=code):
                self.assertEqual((result['phase'], result.get('reason_code')), ('failed', code))
                public = _records.from_wire(ArmHardwareOperation, _records.arm_operation(result))
                self.assertEqual((public.reason_code, public.writes), (code, writes))
                self.assertEqual(public.observed_position_deg.hand, 0)
        with self.assertRaises(ValueError):
            _records.arm_operation(dict(rejected, reason_code='target_outside_tolerance'))
        with self.assertRaises(ValueError):
            _records.arm_operation(dict(missed, writes=0, commanded_position_deg=None,
                                        initial_feedback_unavailable=True))
