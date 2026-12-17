"""R5 command delivery and position checks at the serial and SDK boundaries."""
import copy
import io
import json
import math
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lite3.sdk import ArmElasticityOperation, ArmHardwareOperation, _records
from lite3.server.arm import worker
from lite3.server.arm.gateway import ArmGateway
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from tests.fixtures.arm import FakeTransport, finish
from tests.fixtures.control import ManualClock

GOAL = dict(b=10, s=20, e=30, w=40, h=6)


class SerialPort:
    def __init__(self, position, moving=False):
        self.position = dict(position)
        self.moving = moving
        self.commands = []

    def reset_input_buffer(self):
        values = {joint: math.radians(-value if joint == 's' else value)
                  for joint, value in self.position.items()}
        values['t'] = values.pop('h')
        frame = dict(values, T=1051, move=int(self.moving))
        self.data = io.BytesIO((json.dumps(frame) + '\n').encode())
        self.moving = False

    def write(self, data):
        command = json.loads(data)
        self.commands.append(command)
        if command['T'] == 122:
            self.position = {joint: command[joint] for joint in 'bsewh'}
        return len(data)

    def read(self, count):
        return self.data.read(count)

    def close(self):
        pass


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


class ArmActionSkipTests(unittest.TestCase):
    def test_at_tolerance_boundary_waits_for_stopped_feedback_without_writing(self):
        port = SerialPort(dict(b=0, s=0, e=0, w=0, h=-40), moving=True)
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = ArmMotionGateway('/dev/testR5', transport=session)
        self.addCleanup(gateway.close)
        action = gateway.action(dict(b=0, s=0, e=0, w=0, h=-45), time.monotonic() + 2)
        result = finish(gateway, action)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual([command['T'] for command in port.commands], [105, 105])
        self.assertFalse(result['observed_moving'])
        self.assertEqual(result['writes'], 0)
        self.assertIsNone(result['commanded_position_deg'])
        self.assertEqual(result['hold_status'], 'not_needed')
        self.assertEqual(result['observed_position_deg']['h'], -40)
        self.assertEqual(_records.arm_operation(result)['phase'], 'completed')
        for field, value in (('writes', 1),
                             ('commanded_position_deg', dict.fromkeys('bsewh', 0.))):
            invalid = copy.deepcopy(result)
            invalid[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                _records.arm_operation(invalid)
        partial = gateway.action({'h': -44}, time.monotonic() + 2)
        self.assertEqual(finish(gateway, partial)['writes'], 0)
