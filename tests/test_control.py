"""Control safety checks use a deterministic clock and an in-memory UDP sink."""
import threading
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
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

    def test_raw_feedback_loss_cancels_a_shared_arm_operation(self):
        from lite3.server.arm.motion import ArmMotionGateway
        from tests.fixtures.arm import FakeTransport, finish

        transport = FakeTransport()
        transport.read_release = threading.Event()
        gateway = ArmMotionGateway('/dev/testR5', clock=self.clock, transport=transport)
        service = hardware_service(self.clock, gateway)
        self.addCleanup(service.close)
        self.addCleanup(transport.read_release.set)
        lease = self.ready(service)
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
        self.assertTrue(self.service.status()['lease_active'])
        self.assertEqual(self.service.status()['dog']['phase'], 'preparing')
        self.service.dispatch('dog/stop', {'lease': current})
        self.assertFalse(self.service.status()['lease_active'])

    def test_staged_stand_protocol_and_velocity_wire_format(self):
        service, sink = self.hardware()
        service.dispatch('dog/stop', {})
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
                service.dispatch('dog/stop', {})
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
