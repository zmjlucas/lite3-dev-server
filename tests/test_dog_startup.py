"""Cold boot state 98 must permit one guarded stand before managed movement."""
import asyncio
from contextlib import redirect_stderr
from io import StringIO
import unittest
from unittest.mock import patch
from urllib.error import URLError

from src import control, dog_state
from src.lite3_dev_server import AsyncManagedClient, DogAction, flush_logging
from src.lite3_dev_server.preflight import check_preflight
from tests.dog_hardware_fixture import captured_startup, hardware_controller
from test_control import Clock, DatagramSink
from test_dog_state import legacy_state_packet, state_packet


class StartupPostureTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.receiver = dog_state.DogStateReceiver('127.0.0.1', clock=self.clock)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.sink = DatagramSink()
        transport = patch.object(control.socket, 'socket', return_value=self.sink)
        transport.start()
        self.addCleanup(transport.stop)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'startup-test'})['lease']
        self.observe(captured_startup())

    def observe(self, packet):
        self.receiver._accept_datagram(packet, ('127.0.0.1', 43893))

    def stand(self):
        try:
            return self.service.dispatch('dog/stand-up-if-not', dict(lease=self.lease, seq=1))
        except control.ControlError as error:
            self.fail('Fresh captured cold-start feedback must allow a guarded stand: {}'.format(error))

    def toggles(self):
        return [p for p in self.sink.packets if p[0] == 0x21010202]

    def test_captured_startup_stands_once_and_requires_new_standing_feedback(self):
        feedback = self.receiver.snapshot()
        self.assertEqual(feedback.get('initialization'), 'awaiting_first_stand')
        self.assertEqual(feedback['posture'], 'unknown')
        self.assertFalse(feedback['motion_ready'])
        self.stand()
        self.service._tick()
        self.assertEqual(len(self.toggles()), 1)
        # The firmware clears its first-stand marker before physical completion.
        self.clock.advance(.21)
        self.observe(legacy_state_packet(basic=1))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'preparing')
        for _ in range(6):
            self.clock.advance(.21)
            self.service.dispatch('control/heartbeat', {'lease': self.lease})
            self.observe(legacy_state_packet(basic=6))
            self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'ready')
        self.assertEqual(len(self.toggles()), 1)

    def test_startup_source_change_before_actual_send_cancels_toggle(self):
        self.stand()
        original = self.service._send
        def send(packet, generation=None, **kwargs):
            if packet[:4] == b'\x02\x02\x01\x21':
                self.observe(legacy_state_packet(basic=6))
            return original(packet, generation, **kwargs)
        self.service._send = send
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')

    def test_deadline_expiring_while_waiting_for_feedback_lock_prevents_toggle(self):
        self.stand()
        guarded = self.receiver.guarded_posture_send

        def delayed(expected, send, destination=None):
            # Simulate receiver-lock contention after the control-lock check.
            self.clock.advance(2.01)
            self.observe(captured_startup())
            return guarded(expected, send, destination)

        self.receiver.guarded_posture_send = delayed
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertFalse(self.service.status()['lease_active'])

    def test_posture_preparation_requires_feedback_newer_than_gait_dispatch(self):
        self.stand()
        self.service._tick()
        self.clock.advance(.1)
        self.observe(legacy_state_packet(basic=6))
        self.service._tick()  # movement mode
        self.clock.advance(.2)
        self.observe(legacy_state_packet(basic=6))  # sample before gait write
        self.clock.advance(.001)
        self.service._tick()  # low gait
        for _ in range(2):
            self.clock.advance(.21)
            self.service._tick()
        self.assertTrue(self.receiver.snapshot()['fresh'])
        self.assertEqual(self.service.status()['dog']['phase'], 'preparing')
        self.clock.advance(.051)
        self.observe(legacy_state_packet(basic=6))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['phase'], 'ready')

    def test_direct_preflight_allows_startup_stand_and_keeps_motion_blocked(self):
        state = self.service.status()
        result = check_preflight(state, 'dog/stand-up', 'hardware', owns_lease=True)
        self.assertTrue(result['ok'], result['reasons'])
        for route in ('dog/lie-down-if-not', 'dog/action'):
            result = check_preflight(state, route, 'hardware', owns_lease=True)
            self.assertFalse(result['ok'])

    def test_startup_does_not_authorize_lying_or_unverified_sources(self):
        for route in ('lie-down', 'lie-down-if-not'):
            with self.assertRaises(control.ControlError):
                self.service.dispatch('dog/' + route, dict(lease=self.lease, seq=1))
        for packet in (state_packet(98), legacy_state_packet(98, motion=1),
                       legacy_state_packet(98, need_move=1), legacy_state_packet(97)):
            self.observe(packet)
            with self.assertRaises(control.ControlError):
                self.service.dispatch('dog/stand-up', dict(lease=self.lease, seq=1))
        self.observe(captured_startup())
        self.clock.advance(.501)
        with self.assertRaises(control.ControlError):
            self.service.dispatch('dog/stand-up-if-not', dict(lease=self.lease, seq=1))
        self.assertEqual(self.toggles(), [])

    def test_startup_expiry_or_stop_before_dispatch_never_toggles(self):
        self.stand()
        self.clock.advance(.501)
        self.service._tick()
        self.assertEqual(self.toggles(), [])
        self.assertEqual(self.service.status()['dog']['posture_action']['phase'], 'fault')


class StartupManagedTests(unittest.TestCase):
    def test_transport_failure_retains_connection_hint(self):
        with hardware_controller() as (_, _, endpoint):
            diagnostic = StringIO()
            failure = URLError(ConnectionRefusedError(61, 'connection refused'))
            with redirect_stderr(diagnostic), patch.object(endpoint, 'open', side_effect=failure):
                async def run():
                    async with AsyncManagedClient('http://offline.invalid') as robot:
                        return await robot.run(DogAction('forward'), timeout=1)
                result = asyncio.run(run())
                self.assertEqual(result.phase, 'unknown')
                self.assertEqual(result.reason, 'Control request failed: ' + str(failure))
                self.assertTrue(flush_logging(timeout=1))
            self.assertIn('SSH tunnel', diagnostic.getvalue())

    def test_async_forward_from_captured_startup_waits_for_standing(self):
        with hardware_controller() as (service, sink, endpoint):
            async def run():
                async with AsyncManagedClient('http://offline.invalid') as robot:
                    return await robot.run(DogAction('forward', duration=.08), timeout=5)
            result = asyncio.run(run())
            self.assertEqual(result.phase, 'completed', result)
            self.assertEqual(len([p for p in sink.packets if p[0] == 0x21010202]), 1)
            moved = [p for p in sink.packets if p[0] in (0x140, 0x21010130) and p[1] != 0]
            self.assertTrue(moved)
            self.assertTrue(all(p[3] == 6 for p in moved))
            self.assertFalse(service.status()['lease_active'])

    def test_http_posture_rejection_keeps_diagnosis_without_connection_hint(self):
        with hardware_controller() as (service, sink, endpoint):
            async def run():
                async with AsyncManagedClient('http://offline.invalid') as robot:
                    return await robot.lieDownIfNot(timeout=1)
            result = asyncio.run(run())
            self.assertEqual(result.phase, 'fault', result)
            self.assertIn('98', result.reason)
            self.assertNotIn('SSH tunnel', result.reason)
            self.assertEqual([p for p in sink.packets if p[0] == 0x21010202], [])
