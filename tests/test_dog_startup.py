"""Cold boot state 98 must permit one guarded stand before managed movement."""
import unittest
from unittest.mock import patch

from lite3.server.control import service as control
from lite3.server.dog import state as dog_state
from tests.dog_hardware_fixture import captured_startup
from test_control import TestClock, DatagramSink
from test_dog_state import legacy_state_packet


class StartupPostureTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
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
