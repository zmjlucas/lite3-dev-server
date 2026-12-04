"""Exercise crawl control through the real control writer and packet sink."""
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lite3.bundle import read_bundle
from lite3.server.control import service as control
from lite3.server.dog.state import DogStateReceiver
from tests.test_control import DatagramSink, TestClock, finish_stop, prepare_dog
from tests.test_dog_state import state_packet


class DogCrawlTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.receiver = DogStateReceiver('127.0.0.1', clock=self.clock)
        self.sink = DatagramSink()
        transport = patch.object(control.socket, 'socket', return_value=self.sink)
        transport.start()
        self.addCleanup(transport.stop)
        self.service = control.ControlService(clock=self.clock, dog_host='127.0.0.1',
                                              dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.lease = self.service.dispatch('control/acquire', {'owner': 'crawl-test'})['lease']
        prepare_dog(self.service, self.clock, self.lease)
        self.sink.packets.clear()

    def request(self, seq=2):
        return self.service.dispatch('dog/toggle-crawl', {'lease': self.lease, 'seq': seq})

    def test_each_request_sends_one_toggle_and_keeps_movement_available(self):
        first = self.request()['dog']['crawl_action']
        self.assertEqual(first['phase'], 'running')
        self.service._tick()
        result = self.service.status()['dog']['crawl_action']
        self.assertEqual((result['id'], result['phase'], result['verified']), (first['id'], 'completed', False))
        self.clock.advance(.06)
        self.service._tick()
        self.assertEqual([packet for packet in self.sink.packets if packet[0] == 0x21010406],
                         [(0x21010406, 0, 0, ('127.0.0.1', 43893))])
        self.assertTrue(self.service.status()['lease_active'])
        second = self.request(seq=3)['dog']['crawl_action']
        self.service._tick()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 2)
        self.service.dispatch('dog/action', dict(lease=self.lease, seq=4, name='forward', duration=.1))
        self.service._tick()
        self.assertNotIn(0x21010300, [packet[0] for packet in self.sink.packets])
        self.assertTrue(any(packet[0] == 0x0140 and packet[1] == .1 for packet in self.sink.packets))

    def test_rejects_a_toggle_during_motion(self):
        self.service.dispatch('dog/velocity', dict(lease=self.lease, seq=2, vx=.1, vy=0, yaw=0, ttl=.3))
        with self.assertRaises(control.ControlError) as caught:
            self.request(seq=3)
        self.assertEqual(caught.exception.code, 'conflict')
        self.assertNotIn(0x21010406, [packet[0] for packet in self.sink.packets])

    def test_return_toggle_accepts_an_unlisted_stationary_gait(self):
        self.request()
        self.service._tick()
        packet = bytearray(state_packet())
        struct.pack_into('<i', packet, 16, 77)
        self.receiver._accept_datagram(packet, ('127.0.0.1', 50000))
        self.request(seq=3)
        self.service._tick()
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 2)
        self.assertEqual(self.service.status()['dog']['crawl_action']['phase'], 'completed')

    def test_feedback_change_prevents_pending_toggle(self):
        self.request()
        self.receiver._accept_datagram(state_packet(motion=1), ('127.0.0.1', 50000))
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['crawl_action']['phase'], 'fault')
        self.assertNotIn(0x21010406, [packet[0] for packet in self.sink.packets])

    def test_stop_cancels_pending_toggle(self):
        self.request()
        self.service.dispatch('dog/stop', {})
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['crawl_action']['phase'], 'cancelled')
        self.assertNotIn(0x21010406, [packet[0] for packet in self.sink.packets])

    def test_lease_expiry_during_mode_preparation_prevents_toggle(self):
        self.service.dispatch('control/release', {'lease': self.lease})
        finish_stop(self.service, self.clock)
        self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.lease = self.service.dispatch('control/acquire', {'owner': 'next'})['lease']
        self.sink.packets.clear()
        self.request(seq=1)
        self.service._tick()
        self.assertIn(0x21010D06, [packet[0] for packet in self.sink.packets])
        self.clock.advance(2.01)
        self.service._tick()
        self.assertEqual(self.service.status()['dog']['crawl_action']['phase'], 'cancelled')
        self.assertNotIn(0x21010406, [packet[0] for packet in self.sink.packets])

    def test_udp_error_faults_without_retrying_the_toggle(self):
        self.sink.fail_codes.add(0x21010406)
        self.request()
        self.service._tick()
        self.clock.advance(.06)
        self.service._tick()
        operation = self.service.status()['dog']['crawl_action']
        self.assertEqual(operation['phase'], 'fault')
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 1)


class CrawlBundleTests(unittest.TestCase):
    def test_deployment_bundle_can_import_the_control_service(self):
        files, unavailable = read_bundle(Path(__file__).resolve().parents[1] / 'src')
        self.assertEqual(unavailable, [])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in files:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            result = subprocess.run([sys.executable, '-B', '-I', '-c',
                                     'import sys; sys.path.insert(0, sys.argv[1]); '
                                     'import lite3.server.control.service', str(root)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
