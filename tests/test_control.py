"""Control safety checks use a deterministic clock and an in-memory UDP sink."""
import threading
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.control.application import ControlApplication
from lite3.server.arm.motion import ArmMotionGateway
from tests.fixtures.arm import FakeTransport, finish
from tests.fixtures.control import (
    DatagramSink,
    ManualClock,
    finish_stop,
    hardware_service,
    prepare_dog,
    state_packet,
)


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.sink = DatagramSink()
        patcher = patch.object(control.socket, 'socket', return_value=self.sink)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = hardware_service(self.clock)
        self.addCleanup(self.service.close)

    def acquire(self, service=None):
        return (service or self.service).dispatch('control/acquire', {'owner': 'test'})['lease']

    def assert_error(self, code, action, body, service=None):
        with self.assertRaises(control.ControlError) as caught:
            (service or self.service).dispatch(action, body)
        self.assertEqual(caught.exception.code, code)

    def ready(self, service=None):
        service = service or self.service
        lease = self.acquire(service)
        prepare_dog(service, self.clock, lease)
        self.assertEqual(service.status()['dog']['phase'], 'ready')
        return lease

    def hardware(self):
        from lite3.server.dog.state import DogStateReceiver
        sink = DatagramSink()
        patched = patch.object(control.socket, 'socket', return_value=sink)
        patched.start()
        self.addCleanup(patched.stop)
        receiver = DogStateReceiver('127.0.0.1', clock=self.clock)
        receiver._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        service = control.ControlService(mode='hardware', dog_host='127.0.0.1', clock=self.clock,
                                         dog_state=receiver)
        self.addCleanup(service.close)
        return service, sink

    def test_heartbeat_does_not_extend_velocity_deadline(self):
        lease = self.ready()
        self.service.dispatch('dog/velocity', {'lease': lease, 'seq': 2, 'vx': .2, 'vy': -.1, 'yaw': .3, 'ttl': .5})
        self.clock.advance(.4)
        self.service.dispatch('control/heartbeat', {'lease': lease})
        self.clock.advance(.1)
        self.service._tick()
        finish_stop(self.service, self.clock)
        status = self.service.status()
        self.assertEqual(status['dog']['velocity'], {'vx': 0.0, 'vy': 0.0, 'yaw': 0.0})
        self.assertFalse(status['lease_active'])
        self.assertEqual(status['dog']['phase'], 'disarmed')

    def test_idle_renewal_and_explicit_lie_down_keep_the_same_owner(self):
        from lite3.sdk import _records, api

        lease = self.acquire()
        for _ in range(3):
            self.clock.advance(1.5)
            self.service._tick()
            status = self.service.dispatch('control/heartbeat', {'lease': lease})
        self.assertEqual(self.sink.packets, [])
        public = _records.from_wire(api.ControlStatus, _records.control_status(status))
        self.assertEqual(public.owner, 'test')
        self.assertTrue(public.capabilities.dog)
        self.assertFalse(public.capabilities.arm)
        self.assertNotIn(lease, repr(public))
        prepare_dog(self.service, self.clock, lease)
        self.service.dispatch('dog/lie-down', dict(lease=lease, seq=2))
        self.service._tick()
        self.clock.advance(.1)
        self.service._dog_state._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        self.service._tick()
        state = self.service.dispatch('control/heartbeat', {'lease': lease})
        self.assertEqual(state['owner'], 'test')
        self.assertEqual(state['dog']['posture_action']['phase'], 'completed')
        self.assertEqual(state['dog']['feedback']['posture'], 'lying')
        self.sink.packets.clear()
        for strict in (True, False):
            self.assert_error('dog_not_standing', 'dog/action', dict(
                lease=lease, seq=3, name='move_forward', duration=.1, strict=strict))
            self.assert_error('dog_not_standing', 'dog/prepare-drive', dict(lease=lease, seq=3, strict=strict))
        self.service._tick()
        self.assertEqual(self.sink.packets, [])
        self.assertIsNone(self.service.dispatch('control/release', {'lease': lease})['owner'])

    def test_end_drive_clears_all_axes_and_cancels_only_the_input_deadline(self):
        lease = self.ready()
        velocity = dict(lease=lease, seq=2, vx=.2, vy=-.1, yaw=.3, ttl=.3)
        self.service.dispatch('dog/velocity', velocity)
        self.clock.advance(.05)
        self.service._tick()
        self.sink.packets.clear()
        self.service.dispatch('dog/end-drive', dict(lease=lease, seq=3))
        self.service._tick()
        self.assertEqual({code for code, v, _, _ in self.sink.packets if v == 0},
                         {0x21040001, 0x21010130, 0x21010131, 0x21010135, 0x140, 0x145, 0x141})
        self.clock.advance(.4)
        status = self.service.dispatch('control/heartbeat', {'lease': lease})
        self.assertEqual(status['dog']['phase'], 'ready')
        self.assertEqual(status['dog']['velocity'], dict(vx=0, vy=0, yaw=0))
        self.assert_error('conflict', 'dog/velocity', velocity)
        self.service.dispatch('dog/velocity', dict(velocity, seq=4))
        self.assertEqual(self.service.status()['dog']['phase'], 'moving')

    def test_viewer_estop_and_revision_scoped_reset(self):
        lease = self.ready()
        old = self.service.status()['safety_revision']
        self.assert_error('conflict', 'control/reset', {'revision': old})
        for route in ('dog/stop', 'arm/stop'):
            self.assert_error('invalid_request', route, {})
        self.assertTrue(self.service.dispatch('control/heartbeat', {'lease': lease})['lease_active'])
        stopped = self.service.dispatch('control/estop', {})
        self.assertTrue(stopped['estop'])
        self.assertFalse(stopped['lease_active'])
        revision = stopped['safety_revision']
        self.assert_error('conflict', 'control/reset', {'revision': revision})
        finish_stop(self.service, self.clock)
        self.assert_error('conflict', 'control/reset', {'revision': old})
        self.assert_error('locked', 'control/acquire', {'owner': 'waiting'})
        reset = self.service.dispatch('control/reset', {'revision': revision})
        self.assertFalse(reset['lease_active'])
        self.assertFalse(reset['estop'])
        self.assert_error('conflict', 'control/reset', {'revision': revision})
        self.assertTrue(self.acquire())

    def test_active_sampling_and_reconnect_require_idle_control(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        service = hardware_service(self.clock, gateway)
        self.addCleanup(service.close)
        app = ControlApplication(service, gateway)
        lease = self.acquire(service)
        for action in ('arm/state', 'arm/reconnect'):
            with self.assertRaises(control.ControlError) as rejected:
                app.dispatch(action, {})
            self.assertEqual(rejected.exception.code, 'conflict')
        self.assertTrue(app.observe_arm()['busy'])
        self.assertFalse(transport.read_entered.is_set())
        service.dispatch('control/release', {'lease': lease})
        self.assertTrue(app.observe_arm()['busy'])
        finish_stop(service, self.clock)
        self.assertTrue(app.observe_arm()['observed'])
        service.dispatch('deployment/reserve', {})
        self.assertTrue(app.observe_arm()['busy'])

    def test_sequential_devices_reject_overlap_before_dispatch(self):
        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        service = hardware_service(self.clock, gateway)
        self.addCleanup(service.close)
        self.addCleanup(transport.read_release.set)
        lease = self.ready(service)
        self.assertFalse(service.status()['capabilities']['concurrent_dog_arm'])
        velocity = dict(lease=lease, seq=2, vx=.2, vy=0, yaw=0, ttl=.5)
        arm = dict(lease=lease, seq=3, targets={'s': 80.})
        service.dispatch('dog/velocity', velocity)
        self.assert_error('conflict', 'arm/action', arm, service)
        self.assertFalse(transport.read_entered.is_set())
        service.dispatch('dog/end-drive', dict(lease=lease, seq=3))
        service._tick()
        status = service.dispatch('arm/action', dict(arm, seq=4))
        self.assertTrue(transport.read_entered.wait(.5))
        self.assert_error('conflict', 'dog/velocity', dict(velocity, seq=5), service)
        self.assert_error('conflict', 'arm/action', dict(arm, seq=5), service)
        service.dispatch('control/estop', {})
        transport.read_release.set()
        self.assertEqual(finish(gateway, status['arm']['hardware_operation'])['phase'], 'cancelled')
        self.assertFalse(transport.targets)

    def test_raw_feedback_loss_cancels_a_shared_arm_operation(self):
        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', arm_gateway=gateway,
                                         dog_state=self.service._dog_state, concurrent_dog_arm=True)
        self.addCleanup(service.close)
        self.addCleanup(transport.read_release.set)
        lease = self.ready(service)
        self.assertTrue(service.status()['capabilities']['concurrent_dog_arm'])
        self.clock.advance(.35)
        service.dispatch('dog/velocity', dict(lease=lease, seq=2, vx=.2, vy=0., yaw=0., ttl=.5))
        accepted = service.dispatch('arm/action', dict(lease=lease, seq=3, targets={'s': 80.}))
        self.assertTrue(transport.read_entered.wait(.5))
        self.clock.advance(.16)
        service._tick()
        self.assertFalse(service.snapshot()['lease_active'])
        transport.read_release.set()
        operation = finish(gateway, accepted['arm']['hardware_operation'])
        self.assertEqual(operation['phase'], 'cancelled')
        self.assertEqual(transport.targets, [])

    def test_deployment_reservation_excludes_control_and_expires(self):
        self.service.dispatch('deployment/check', {})
        lease = self.acquire()
        self.assert_error('conflict', 'deployment/reserve', {})
        self.service.dispatch('control/release', {'lease': lease})
        self.assert_error('conflict', 'deployment/reserve', {})
        finish_stop(self.service, self.clock)
        reservation = self.service.dispatch('deployment/reserve', {})
        self.assert_error('conflict', 'control/acquire', {'owner': 'racing'})
        self.assert_error('conflict', 'deployment/reserve', {})
        self.clock.now = reservation['expires_at']
        self.assertTrue(self.acquire())

    def test_stale_scoped_stop_cannot_revoke_a_new_owner(self):
        old = self.acquire()
        self.service.dispatch('control/release', {'lease': old})
        finish_stop(self.service, self.clock)
        self.service._dog_state._accept_datagram(state_packet(basic=1), ('127.0.0.1', 50000))
        current = self.acquire()
        self.service.dispatch('dog/stand-up', {'lease': current, 'seq': 1})
        self.assert_error('conflict', 'dog/stop', {'lease': old})
        self.assert_error('conflict', 'arm/stop', {'lease': old})
        self.assert_error('conflict', 'control/release', {'lease': old})
        self.assert_error('conflict', 'dog/end-drive', {'lease': old, 'seq': 9})
        self.assertTrue(self.service.status()['lease_active'])
        self.assertEqual(self.service.status()['dog']['phase'], 'preparing')
        self.service.dispatch('dog/stop', {'lease': current})
        self.assertFalse(self.service.status()['lease_active'])

    def test_staged_stand_protocol_and_velocity_wire_format(self):
        service, sink = self.hardware()
        service.dispatch('dog/stop', {'lease': self.acquire(service)})
        finish_stop(service, self.clock)
        self.assertIn((0x21010C0A, 0, 0, ('127.0.0.1', 43893)), sink.packets)
        sink.packets.clear()
        lease = self.ready(service)
        stage_codes = [p[0] for p in sink.packets if p[0] not in (0x21040001, 0x0140, 0x0145, 0x0141, 0x21010130, 0x21010131, 0x21010135)]
        self.assertEqual(stage_codes, [0x21010D05, 0x21010202, 0x21010D06, 0x21010300,
                                       0x21010C02, 0x21010C03])
        self.assertIn((0x21010202, 0, 0, ('127.0.0.1', 43893)), sink.packets)
        velocity = {'lease': lease, 'seq': 2, 'vx': .2, 'vy': -.1, 'yaw': .3, 'ttl': .5}
        service.dispatch('dog/velocity', velocity)
        self.assert_error('conflict', 'dog/velocity', velocity, service)
        self.clock.advance(.05)
        service._tick()
        self.assertIn((0x0140, .2, 1, ('127.0.0.1', 43893)), sink.packets)
        self.assertIn((0x0145, -.1, 1, ('127.0.0.1', 43893)), sink.packets)
        self.assertIn((0x0141, .3, 1, ('127.0.0.1', 43893)), sink.packets)
        self.assertLessEqual(sink.timeout, .02)
        self.assertEqual(len(sink.threads), 1)

    def test_stop_cancels_all_later_stand_stages_and_attempts_each_packet(self):
        for failed_code in (0x0140, 0x21010C0A):
            with self.subTest(failed_code=hex(failed_code)):
                service, sink = self.hardware()
                lease = self.acquire(service)
                service.dispatch('dog/stand-up', {'lease': lease, 'seq': 1})
                service._tick()
                service.dispatch('dog/stop', {'lease': lease})
                sink.packets[:] = []
                sink.fail_codes.add(failed_code)
                for _ in range(10):
                    service._tick()
                    self.clock.advance(.051)
                codes = [packet[0] for packet in sink.packets]
                for code in (0x21010C0A, 0x21040001, 0x0140, 0x0145, 0x0141, 0x21010D05):
                    self.assertEqual(codes.count(code), 10, hex(code))
                self.assertTrue(all(p[1] == 0 for p in sink.packets))
                self.assertNotIn(0x21010D06, codes)
                self.assertNotIn(0x21010300, codes)
                self.assertEqual(service.status()['dog']['phase'], 'error')
                self.assertIsNotNone(service.status()['dog']['error'])
                self.assert_error('locked', 'control/acquire', {'owner': 'test'}, service)
                sink.fail_codes.clear()
                service.dispatch('control/reset', {'revision': service.status().get('safety_revision')})
                self.assertFalse(service.status()['lease_active'])
                self.assertIsNone(service.status()['dog']['error'])

    def test_worker_watchdog_expires_lease_without_any_further_api_calls(self):
        sink = DatagramSink()
        stopped = threading.Event()
        def observe(code, amount):
            if code == 0x21010D05:
                self.clock.advance(.051)
                service._wake.set()
                stopped.set()
        sink.after_send = observe
        with patch.object(control.socket, 'socket', return_value=sink):
            service = control.ControlService(mode='hardware', dog_host='127.0.0.1', clock=self.clock)
            self.addCleanup(service.close)
            service.start()
            self.acquire(service)
            self.clock.advance(2.01)
            self.assertTrue(stopped.wait(1.0), 'Watchdog did not send stationary after lease expiry')
            self.assertIn((0x21010C0A, 0, 0, ('127.0.0.1', 43893)), sink.packets)
            self.assertFalse(service.status()['lease_active'])
            service.close()
