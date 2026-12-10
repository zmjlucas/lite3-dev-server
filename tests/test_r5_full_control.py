"""Offline contract for normal R5 hardware control."""
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.arm.gateway import ArmGatewayError
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlError, ControlService


class FakeTransport:
    def __init__(self):
        self.position = {'b': 10., 's': 20., 'e': 30., 'w': 40., 'h': 0.}
        self.targets = []
        self.failed = False
        self.closed = False
        self.read_entered = threading.Event()
        self.read_release = None

    def read_state(self):
        self.read_entered.set()
        if self.read_release:
            self.read_release.wait(2)
        return {'position_deg': dict(self.position), 'moving': False,
                'observed': True, 'motion_enabled': True, 'reason': None}

    def write_targets(self, targets, speed, acceleration=10):
        if self.failed:
            raise ArmGatewayError('partial write')
        self.targets.append((dict(targets), speed, acceleration))
        self.position.update(targets)

    def status(self):
        return {'connected': True, 'reconnect_required': self.failed, 'cached_feedback': None}

    def reconnect(self):
        self.failed = False
        return {'connected': False, 'reconnect_required': False, 'motion_enabled': True, 'reason': None}

    def close(self):
        self.closed = True


def finish(gateway, operation, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = gateway.operation(operation['operation_id'])
        if result['phase'] in ('completed', 'commanded_unverified', 'commanded_out_of_tolerance', 'fault', 'cancelled'):
            return result
        time.sleep(.005)
    raise AssertionError('operation did not finish')


def initialized_gateway():
    transport = FakeTransport()
    transport.position = dict.fromkeys('bsewh', 0.)
    gateway = ArmMotionGateway('/dev/testR5', transport=transport)
    with patch('lite3.server.arm.motion.VERIFY_INTERVAL', .001):
        initial = gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
        if finish(gateway, initial)['phase'] != 'completed':
            gateway.close()
            raise AssertionError('Initial arm target was not acknowledged')
    return gateway, transport


class R5HardwareTests(unittest.TestCase):
    def setUp(self):
        interval = patch('lite3.server.arm.motion.VERIFY_INTERVAL', .005)
        interval.start()
        self.addCleanup(interval.stop)
        self.transport = FakeTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.addCleanup(self.gateway.close)

    def test_next_absolute_action_sends_one_complete_target_by_default(self):
        initial = self.gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, initial)['phase'], 'completed')
        self.transport.targets.clear()
        try:
            operation = self.gateway.action({'s': -60, 'e': 45}, lease_deadline=time.monotonic() + 2,
                                            speed=10, acceleration=10)
        except TypeError as error:
            self.fail('An arm action must not require duration: {}'.format(error))
        result = finish(self.gateway, operation)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(self.transport.targets, [({'b': 0., 's': -60., 'e': 45., 'w': 0., 'h': 0.},
                                                   10., 10.)])

    def test_interpolation_without_saved_targets_sends_no_command(self):
        try:
            self.gateway.action(dict.fromkeys('bsewh', 0.), lease_deadline=time.monotonic() + 2,
                                interpolation='quintic')
        except ArmGatewayError:
            pass
        except TypeError as error:
            self.fail('An arm action must accept optional interpolation: {}'.format(error))
        else:
            self.fail('Interpolation requires a saved starting target')
        self.assertEqual(self.transport.targets, [])

    def test_first_absolute_action_enables_all_joints_and_verifies_feedback(self):
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('s', 25, 25, time.monotonic() + 2)
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.action({'h': -30}, time.monotonic() + 2)
        operation = self.gateway.action({'b': 170, 's': -80, 'e': 80, 'w': -80, 'h': -30}, time.monotonic() + 2, speed=55, acceleration=23)
        final = finish(self.gateway, operation)
        self.assertEqual(final['phase'], 'completed')
        self.assertFalse(final['stop_verified'])
        self.gateway.stop()
        self.assertEqual(self.gateway.operation(final['operation_id'])['hold_status'], 'unavailable')
        self.assertEqual(self.transport.targets[-1][0],
                         {'b': 170, 's': -80, 'e': 80, 'w': -80, 'h': -30})
        self.assertEqual(len(self.transport.targets), 1)
        self.assertEqual(self.transport.targets[0][1:], (55, 23))
        self.transport.position.update(b=165, s=-96, e=124, w=-118)
        self.assertEqual(self.gateway.read_state()['position_deg']['h'], -30)
        operation = self.gateway.jog('s', 25, 359, time.monotonic() + 2, acceleration=100000)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'completed')
        self.assertEqual(self.transport.targets[-1][0]['s'], -55)
        self.assertEqual(self.transport.targets[-1][0]['h'], -30)
        self.assertEqual(self.transport.targets[-1][0]['e'], 80)
        self.assertEqual(self.transport.targets[-1][0]['b'], 170)


    def test_failed_write_requires_reconnect_and_new_gripper_target(self):
        self.transport.failed = True
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=15), time.monotonic() + 2)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'fault')
        self.gateway.reconnect()
        with self.assertRaisesRegex(ArmGatewayError, 'five'):
            self.gateway.jog('b', 1, 1, time.monotonic() + 2)

    def test_control_action_waits_for_an_inflight_observation(self):
        self.transport.read_release = threading.Event()
        service = ControlService(arm_gateway=self.gateway, dog_enabled=False)
        self.addCleanup(service.close)
        app = ControlApplication(service, self.gateway)
        reader = threading.Thread(target=app.observe_arm)
        reader.start()
        self.addCleanup(lambda: (self.transport.read_release.set(), reader.join(1)))
        self.assertTrue(self.transport.read_entered.wait(.5))
        lease = service.dispatch('control/acquire', {'owner': 'operator'})['lease']
        try:
            result = service.dispatch('arm/action', {
                'lease': lease, 'seq': 1, 'targets': dict(b=0, s=0, e=0, w=0, h=0),
            })
        except ControlError as error:
            self.fail('A read blocked the control action: {}'.format(error))
        self.assertTrue(result['lease_active'])
        self.assertEqual(self.transport.targets, [])
        operation = result['arm']['hardware_operation']
        self.transport.read_release.set()
        reader.join(1)
        self.assertEqual(finish(self.gateway, operation)['phase'], 'completed')
        self.assertEqual(len(self.transport.targets), 1)

    def test_stopping_an_action_queued_behind_observation_sends_no_targets(self):
        self.transport.read_release = threading.Event()
        reader = threading.Thread(target=self.gateway.read_state)
        reader.start()
        self.addCleanup(lambda: (self.transport.read_release.set(), reader.join(1)))
        self.assertTrue(self.transport.read_entered.wait(.5))
        try:
            operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=0), time.monotonic() + 2)
        except ArmGatewayError as error:
            self.fail('A read blocked the control action: {}'.format(error))
        self.gateway.stop('operator stop')
        self.assertEqual(finish(self.gateway, operation, timeout=.5)['phase'], 'cancelled')
        self.transport.read_release.set()
        reader.join(1)
        self.assertEqual(self.transport.targets, [])

    def test_queued_action_expires_while_observation_is_blocked(self):
        self.transport.read_release = threading.Event()
        reader = threading.Thread(target=self.gateway.read_state)
        reader.start()
        self.addCleanup(lambda: (self.transport.read_release.set(), reader.join(1)))
        self.assertTrue(self.transport.read_entered.wait(.5))
        operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=0), time.monotonic() + .05)
        result = finish(self.gateway, operation, timeout=.5)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.transport.read_release.set()
        reader.join(1)
        self.assertEqual(self.transport.targets, [])

    def test_failed_observation_faults_queued_action_without_a_write(self):
        entered, release = threading.Event(), threading.Event()
        errors = []

        def fail_read():
            entered.set()
            release.wait(1)
            raise ArmGatewayError('Read failed')

        def read():
            try:
                self.gateway.read_state()
            except ArmGatewayError as error:
                errors.append(error)

        with patch.object(self.transport, 'read_state', side_effect=fail_read):
            reader = threading.Thread(target=read)
            reader.start()
            try:
                self.assertTrue(entered.wait(.5))
                operation = self.gateway.action(dict(b=0, s=0, e=0, w=0, h=0), time.monotonic() + 2)
                release.set()
                reader.join(1)
                self.assertEqual(finish(self.gateway, operation)['phase'], 'fault')
                self.assertTrue(errors)
                self.assertEqual(self.transport.targets, [])
            finally:
                release.set()
                reader.join(1)

    def test_dashboard_observation_respects_an_existing_control_lease(self):
        service = ControlService(arm_gateway=self.gateway, dog_enabled=False)
        self.addCleanup(service.close)
        app = ControlApplication(service, self.gateway)
        service.dispatch('control/acquire', {'owner': 'operator'})
        self.assertTrue(callable(getattr(app, 'observe_arm', None)))
        self.assertEqual(app.observe_arm(), {'observed': False, 'busy': True})
        self.assertFalse(self.transport.read_entered.is_set())
        self.assertTrue(service.snapshot()['lease_active'])

    def test_multiple_dashboard_observers_share_one_inflight_read(self):
        service = ControlService(arm_gateway=self.gateway, dog_enabled=False)
        self.addCleanup(service.close)
        app = ControlApplication(service, self.gateway)
        self.assertTrue(callable(getattr(app, 'observe_arm', None)))
        self.transport.read_release = threading.Event()
        results = []
        reader = threading.Thread(target=lambda: results.append(app.observe_arm()))
        reader.start()
        try:
            self.assertTrue(self.transport.read_entered.wait(.5))
            self.assertEqual(app.observe_arm(), {'observed': False, 'busy': True})
            self.transport.read_release.set()
            reader.join(1)
            self.assertEqual(results, [{'observed': True, 'busy': False}])
        finally:
            self.transport.read_release.set()
            reader.join(1)


if __name__ == '__main__':
    unittest.main()
