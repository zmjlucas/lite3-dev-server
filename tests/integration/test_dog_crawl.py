"""Exercise crawl control through the real control writer and packet sink."""
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lite3.sdk._client import DevClient
from lite3.bundle import read_bundle
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from tests.fixtures.control import DatagramSink, ManualClock, state_packet
from tests.fixtures.http_connection import ControlEndpoint


class CrawlBundleTests(unittest.TestCase):
    def test_deployment_bundle_can_import_the_control_service(self):
        files, unavailable = read_bundle(Path(__file__).resolve().parents[2])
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


class ExplicitCrawlClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.receiver = DogStateReceiver('127.0.0.1', clock=self.clock)
        self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
        self.sink = DatagramSink()
        transport = patch('lite3.server.control.service.socket.socket', return_value=self.sink)
        transport.start()
        self.addCleanup(transport.stop)
        self.service = ControlService(clock=self.clock, dog_host='127.0.0.1', dog_state=self.receiver)
        self.addCleanup(self.service.close)
        self.endpoint = ControlEndpoint(self.service)
        client_transport = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        client_transport.start()
        self.addCleanup(client_transport.stop)
        self.client = DevClient('http://127.0.0.1:8080', target='hardware')
        self.addCleanup(self.client.close)
        self.client.acquire()
        self.client.stand_up_if_not()
        for _ in range(6):
            self.service._tick()
            self.clock.advance(.21)
            self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            self.client.heartbeat()
        self.assertEqual(self.client.status()['dog']['phase'], 'ready')

    def test_toggle_keeps_the_lease_and_exposes_dispatch_evidence(self):
        snapshot = self.client.status()
        self.assertTrue(self.client.preflight('dog/toggle-crawl')['ok'])
        self.assertTrue(self.client.preflight('dog/toggle-crawl', status=snapshot)['ok'])
        accepted = self.client.toggle_crawl()['dog']['crawl_action']
        self.assertEqual(accepted['phase'], 'running')
        self.service._tick()
        done = self.client.status()['dog']['crawl_action']
        self.assertEqual((done['id'], done['phase'], done['verified']), (accepted['id'], 'completed', False))
        self.assertIsNotNone(self.client.lease)
        packet = bytearray(state_packet())
        struct.pack_into('<i', packet, 16, 77)
        self.receiver._accept_datagram(packet, ('127.0.0.1', 50000))
        self.client.toggle_crawl()
        self.service._tick()
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 2)
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 2)
