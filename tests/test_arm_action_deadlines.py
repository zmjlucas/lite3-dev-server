"""Arm deadlines and feedback-derived goals through the hardware operation boundary."""
import threading
import time
import unittest

from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from lite3.server.control.service import ControlService
from tests.test_arm_action_skip import SerialPort
from tests.test_arm_motion import ManualClock
from tests.test_r5_full_control import FakeTransport, finish


class ArmActionDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()

    def gateway(self, transport):
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        self.addCleanup(gateway.close)
        return gateway

    def test_zero_write_wait_uses_a_new_sample_after_deadline(self):
        for final_elbow, phase in ((32, 'completed'), (33, 'failed')):
            with self.subTest(final_elbow=final_elbow):
                clock = self.clock
                entered, release = threading.Event(), threading.Event()

                class Moving(FakeTransport):
                    reads = 0

                    def read_state(self):
                        self.reads += 1
                        if self.reads == 1:
                            clock.now += 1  # Preparation takes longer than the action timeout.
                        elif self.reads == 2:
                            entered.set()
                            release.wait(1)
                            clock.now += .6
                        else:
                            self.position['e'] = final_elbow
                        return dict(super().read_state(), moving=True)

                transport = Moving()
                gateway = self.gateway(transport)
                operation = gateway.action({'s': 20}, 200, tolerance=2, timeout=.5,
                                           completion_frequency=1000)
                self.assertTrue(entered.wait(.5))
                try:
                    waiting = gateway.operation(operation['operation_id'])
                    self.assertTrue(waiting['action_started'])
                    self.assertEqual(waiting['timeout_s'], .5)
                    self.assertEqual(waiting['writes'], 0)
                finally:
                    release.set()
                result = finish(gateway, operation)
                self.assertEqual(result['phase'], phase)
                self.assertEqual(transport.reads, 3)
                self.assertEqual(result['observed_position_deg']['e'], final_elbow)
                self.assertIs(result['observed_moving'], True)
                self.assertIsNone(result['commanded_position_deg'])

    def test_stopped_after_a_partial_command_checks_the_omitted_joints(self):
        class Drifting(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                self.position['w'] += 6

        transport = Drifting()
        gateway = self.gateway(transport)
        initial = gateway.action(dict(transport.position), 200)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        operation = gateway.action({'s': 80}, 200)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'failed')
        self.assertEqual(result['observed_position_deg']['w'], 46)
        self.assertEqual(result['target_position_deg']['w'], 40)

    def test_interpolation_deadline_checks_final_goal_without_writing_it(self):
        clock = self.clock

        class Interrupted(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                clock.now += 1

            def read_state(self):
                return dict(super().read_state(), moving=True)

        transport = Interrupted()
        gateway = self.gateway(transport)
        operation = gateway.action({'s': 80}, 200, tolerance=0, timeout=.5, interpolation='quintic')
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'failed')
        self.assertEqual(result['target_position_deg']['s'], 80)
        self.assertEqual(result['commanded_position_deg']['s'], 20)
        self.assertEqual(result['observed_position_deg']['s'], 20)
        self.assertIs(result['observed_moving'], True)
        self.assertEqual(len(transport.targets), 1)

    def test_expired_lease_cancels_a_slow_completion_wait(self):
        class Moving(FakeTransport):
            def read_state(self):
                return dict(super().read_state(), moving=True)

        gateway = ArmMotionGateway('/dev/testR5', transport=Moving())
        self.addCleanup(gateway.close)
        operation = gateway.action({'s': 20}, time.monotonic() + .05, timeout=30, completion_frequency=.1)
        result = finish(gateway, operation, timeout=.3)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.assertEqual(result['writes'], 0)

    def test_first_quintic_starts_outside_limit_and_returns_to_explicit_goal(self):
        clock = self.clock

        class TimedPort(SerialPort):
            def write(self, data):
                count = super().write(data)
                if self.commands[-1]['T'] == 122:
                    clock.now += .1
                return count

        port = TimedPort(dict(b=0, s=-97, e=96, w=0, h=0))
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = self.gateway(session)
        with self.assertLogs('lite3.server.arm', level='WARNING'):
            action = gateway.action({'s': -80}, 200, timeout=2, interpolation='quintic',
                                    speed=100, acceleration=10000)
            result = finish(gateway, action)
        self.assertEqual(result['phase'], 'completed')
        commands = [frame for frame in port.commands if frame['T'] == 122]
        self.assertAlmostEqual(commands[0]['s'], -97)
        self.assertLess(commands[1]['s'], -90)
        self.assertEqual(commands[-1]['s'], -80)
        for frame in commands:
            self.assertAlmostEqual(frame['e'], 96)

    def test_deadline_read_failure_latches_transport_fault(self):
        clock = self.clock

        class ReadFailure(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                super().write_targets(targets, speed, acceleration)
                clock.now += 1

            def read_state(self):
                if self.targets:
                    raise OSError('Lost arm feedback')
                return super().read_state()

        transport = ReadFailure()
        gateway = self.gateway(transport)
        operation = gateway.action({'s': 80}, 200, timeout=.5)
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'fault')
        self.assertTrue(gateway.status()['reconnect_required'])
        self.assertEqual(result['observed_position_deg']['s'], 20)
        self.assertEqual(result['commanded_position_deg']['s'], 80)

    def test_partial_action_preserves_out_of_range_observation_on_the_wire(self):
        port = SerialPort(dict(b=10, s=20, e=96, w=40, h=0))
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = self.gateway(session)
        with self.assertLogs('lite3.server.arm', level='WARNING') as log:
            result = finish(gateway, gateway.action({'s': 45}, 200))
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual([frame['T'] for frame in port.commands], [105, 122, 105])
        self.assertAlmostEqual(port.commands[1]['e'], 96)
        self.assertTrue(any('e' in line and '96' in line for line in log.output))

    def test_invalid_first_jog_fails_and_next_jog_uses_new_position(self):
        transport = FakeTransport()
        gateway = self.gateway(transport)
        service = ControlService(arm_gateway=gateway, dog_enabled=False, clock=self.clock)
        self.addCleanup(service.close)
        lease = service.dispatch('control/acquire', {'owner': 'jog-test'})['lease']
        request = dict(lease=lease, joint='b', delta=171, speed=100, timeout=3)
        first = service.dispatch('arm/jog', dict(request, seq=1))
        failed = finish(gateway, first['arm']['hardware_operation'])
        self.assertEqual(failed['phase'], 'failed')
        self.assertIn('181', failed['reason'])
        self.assertIn('b', failed['reason'])
        self.assertEqual(failed['writes'], 0)
        self.assertEqual(failed['observed_position_deg']['b'], 10)
        self.assertFalse(gateway.status()['reconnect_required'])
        transport.position['b'] = -10
        # A zero delta still executes a jog through its normal command path.
        second = service.dispatch('arm/jog', dict(request, seq=2, delta=0))
        result = finish(gateway, second['arm']['hardware_operation'])
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(result['target_position_deg']['b'], -10)
        self.assertEqual(result['timeout_s'], 3)
        self.assertEqual(result['writes'], 1)
