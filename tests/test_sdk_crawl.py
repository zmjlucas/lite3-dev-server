"""Crawl requests cross the real SDK and control writer without robot I/O."""
import struct
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import lite3.sdk as sdk
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from tests.test_continuous_managed import ControlEndpoint
from tests.test_control import DatagramSink, TestClock
from tests.test_dog_state import state_packet
from tests.test_managed_client import ManagedEndpoint


class ExplicitCrawlClientTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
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
        self.client = sdk.DevClient('http://127.0.0.1:8080', target='hardware')
        self.client.acquire()
        self.client.stand_up_if_not()
        for _ in range(6):
            self.service._tick()
            self.clock.advance(.21)
            self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 50000))
            self.client.heartbeat()
        self.assertEqual(self.client.status().dog.phase, 'ready')

    def test_toggle_keeps_the_lease_and_exposes_dispatch_evidence(self):
        snapshot = self.client.status()
        self.assertTrue(self.client.preflight('dog/toggle-crawl').ok)
        self.assertTrue(self.client.preflight('dog/toggle-crawl', status=snapshot).ok)
        accepted = self.client.toggle_crawl().dog.crawl_action
        self.assertEqual(accepted.phase, 'running')
        self.service._tick()
        done = self.client.status().dog.crawl_action
        self.assertEqual((done.id, done.phase, done.verified), (accepted.id, 'completed', False))
        self.assertIsNotNone(self.client.lease)
        packet = bytearray(state_packet())
        struct.pack_into('<i', packet, 16, 77)
        self.receiver._accept_datagram(packet, ('127.0.0.1', 50000))
        self.client.toggle_crawl()
        self.service._tick()
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 2)
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 2)

    def test_lost_response_does_not_retry_the_toggle(self):
        original = self.endpoint.open

        def lose_reply(request, timeout):
            response = original(request, timeout)
            if request.full_url.endswith('/api/dog/toggle-crawl'):
                self.service._tick()
                raise URLError('response lost after dispatch')
            return response

        self.endpoint.open = lose_reply
        with self.assertRaises(sdk.DevClientError):
            self.client.toggle_crawl()
        self.assertEqual(len(self.endpoint.bodies('dog/toggle-crawl')), 1)
        self.assertEqual(sum(packet[0] == 0x21010406 for packet in self.sink.packets), 1)


class ManagedCrawlClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_toggle_returns_unverified_dispatch_and_releases_control(self):
        clock = lambda: time.monotonic() * 12
        receiver = DogStateReceiver('127.0.0.1', clock=clock)
        snapshot = receiver.snapshot

        def fresh_feedback():
            packet = bytearray(state_packet())
            struct.pack_into('<i', packet, 16, 77)
            receiver._accept_datagram(packet, ('127.0.0.1', 50000))
            return snapshot()

        sink = DatagramSink()
        with patch.object(receiver, 'snapshot', side_effect=fresh_feedback), patch.object(receiver, 'start'), \
                patch('lite3.server.control.service.socket.socket', return_value=sink), \
                patch('lite3.server.control.service.STOP_BURSTS', 1):
            service = ControlService(clock=clock, dog_host='127.0.0.1', dog_state=receiver)
            service.start()
            try:
                endpoint = ControlEndpoint(service)
                with patch('lite3.sdk._client.build_opener', return_value=endpoint):
                    async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.003,
                                                      heartbeat_interval=.02, startup_hook=None) as client:
                        results = [await client.run(sdk.ToggleCrawl(timeout=2)) for _ in range(2)]
                for result in results:
                    self.assertEqual(result.phase, 'commanded_unverified', result)
                    self.assertFalse(result.status.dog.crawl_action.verified)
                    self.assertEqual(result.status.dog.crawl_action.id, result.action_id)
                self.assertFalse(service.status()['lease_active'])
                self.assertEqual(len(endpoint.bodies('dog/toggle-crawl')), 2)
                self.assertEqual(sum(packet[0] == 0x21010406 for packet in sink.packets), 2)
                self.assertNotIn(0x21010300, [packet[0] for packet in sink.packets])
            finally:
                service.close()

    async def test_unavailable_crawl_is_rejected_before_control_acquisition(self):
        endpoint = ManagedEndpoint()
        endpoint.state['dog']['crawl_supported'] = False
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', startup_hook=None) as client:
                with self.assertRaises(sdk.ExecutionError) as caught:
                    await client.run(sdk.ToggleCrawl())
                result = caught.exception.result
        self.assertEqual(result.phase, 'fault')
        self.assertEqual(endpoint.acquisitions, 0)

    async def test_direct_client_checks_crawl_support_before_submission(self):
        endpoint = ManagedEndpoint()
        endpoint.state['dog']['crawl_supported'] = False
        with patch('lite3.sdk._client.build_opener', return_value=endpoint):
            client = sdk.DevClient('http://127.0.0.1:8080')
            client.acquire()
            with self.assertRaises(sdk.DevClientError):
                client.toggle_crawl()
        self.assertEqual(endpoint.bodies('dog/toggle-crawl'), [])


if __name__ == '__main__':
    unittest.main()
