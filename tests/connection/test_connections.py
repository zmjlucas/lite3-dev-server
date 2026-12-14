"""Real HTTP and OpenSSH connection checks. No motion requests are sent."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import logging
import os
import signal
import socket
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lite3.sdk import DevClient, DevClientError, PreflightError
from lite3.tools import launcher

from network_fixture import NetworkFixture
from launcher_fixture import LauncherProcess


class ConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        diagnostics = logging.getLogger('lite3.sdk.diagnostics')
        cls.addClassCleanup(diagnostics.setLevel, diagnostics.level)
        diagnostics.setLevel(logging.CRITICAL + 1)
        cls.network = NetworkFixture()
        cls.addClassCleanup(cls.network.close)
        cls.direct_tunnel = LauncherProcess(cls.network)
        cls.addClassCleanup(cls.direct_tunnel.close)
        cls.jump_tunnel = LauncherProcess(cls.network, jump=True)
        cls.addClassCleanup(cls.jump_tunnel.close)
        if cls.network.target.get_port() not in cls.network.forwards:
            raise AssertionError('The launcher did not use the SSH jump host')
        cls.urls = [cls.network.url, cls.direct_tunnel.url, cls.jump_tunnel.url]

    def tearDown(self):
        self.network.resume.set()
        self.network.fault = None
        lease = self.network.control._lease
        if lease is not None:
            self.network.control.dispatch('control/release', {'lease': lease})
        self.assertEqual(self.network.forbidden, [])

    def test_direct_and_ssh_connections_bypass_host_proxies(self):
        # Explicit proxy injection avoids dependence on runner-wide proxy bypass
        # lists, including macOS System Configuration settings.
        with patch('urllib.request.getproxies', return_value={'http': 'http://127.0.0.1:1'}), \
                patch('urllib.request.proxy_bypass', return_value=False):
            for url in self.urls:
                with self.subTest(url=url):
                    client = DevClient(url, timeout=.5)
                    self.assertFalse(client.status().lease_active)
                    self.assertTrue(client.acquire('connection-ci').status.lease_active)
                    self.assertTrue(client.heartbeat().lease_active)
                    self.assertFalse(client.release().lease_active)
                    self.assertIsNone(client.lease)

    def test_cleanup_reaps_launcher_when_signal_delivery_fails(self):
        tunnel = LauncherProcess(self.network)
        self.addCleanup(tunnel.close)
        original_signal = tunnel.process.send_signal
        stop_signal = signal.CTRL_BREAK_EVENT if os.name == 'nt' else signal.SIGTERM

        def fail_control_event(signum):
            if signum == stop_signal:
                raise OSError('Control event could not be delivered')
            original_signal(signum)

        with patch.object(tunnel.process, 'send_signal', side_effect=fail_control_event):
            with self.assertRaisesRegex(AssertionError, 'close its SSH session'):
                tunnel.close()
        self.assertIsNotNone(tunnel.process.poll())

    def test_parallel_clients_share_one_owner_and_keep_observers_connected(self):
        clients = [DevClient(self.urls[index % 3], timeout=.75) for index in range(9)]
        barrier = threading.Barrier(len(clients))

        def acquire(client):
            barrier.wait(timeout=1)
            try:
                client.acquire('connection-contender')
                return client, None
            except DevClientError as error:
                return client, error

        with ThreadPoolExecutor(max_workers=len(clients)) as executor:
            results = list(executor.map(acquire, clients))
            owners = [client for client in clients if client.lease is not None]
            self.assertEqual(len(owners), 1)
            owner = owners[0]
            for client, error in results:
                if client is owner:
                    self.assertIsNone(error)
                elif isinstance(error, PreflightError):
                    self.assertEqual([reason.code for reason in error.result.reasons], ['lease_busy'])
                else:
                    # A contender can pass preflight just before another client acquires control.
                    self.assertIsInstance(error, DevClientError)
                    self.assertEqual(error.status, 409)
            self.assertTrue(owner.heartbeat().lease_active)
            self.assertTrue(all(state.lease_active for state in executor.map(lambda c: c.status(), clients)))
            for client in clients:
                if client is not owner:
                    self.assertIsNone(client.lease)
                    self.assertIsNone(client.release())
            self.assertTrue(owner.heartbeat().lease_active)
            owner.release()
            successor = next(client for client in clients if client is not owner)
            self.assertTrue(successor.acquire('next-client').status.lease_active)
            self.assertIsNone(owner.release())
            self.assertTrue(successor.heartbeat().lease_active)
            successor.release()

    def test_dropped_reply_recovers_without_retry_or_stale_ownership(self):
        for url in self.urls:
            with self.subTest(url=url):
                client = DevClient(url, timeout=.25)
                client.acquire('dropped-heartbeat')
                old_lease = client.lease
                self.network.now += 1
                before = len(self.network.requests)
                self.network.fault = 'drop'
                with self.assertRaises(DevClientError):
                    client.heartbeat()
                self.assertIsNone(client.lease)
                self.assertEqual(self.network.requests[before:], ['/api/control/heartbeat'])
                self.network.now += 1.1
                contender = DevClient(self.network.url, timeout=.25)
                before = len(self.network.requests)
                with self.assertRaises(PreflightError) as conflict:
                    contender.acquire('blocked-after-lost-reply')
                self.assertEqual([reason.code for reason in conflict.exception.result.reasons], ['lease_busy'])
                self.assertEqual(self.network.requests[before:], ['/api/status'])
                # The heartbeat was applied before its response was lost. Its
                # renewed lease must expire before another client can acquire.
                self.network.now += 1
                self.assertFalse(client.status().lease_active)
                self.assertTrue(client.acquire('reconnected').status.lease_active)
                self.assertNotEqual(client.lease, old_lease)
                client.release()

    def test_readiness_retries_a_slow_refused_connection_within_its_budget(self):
        clock = [0.0]
        attempts = []

        class SlowFirstConnection(HTTPConnection):
            def connect(self):
                attempts.append(self.timeout)
                if len(attempts) == 1:
                    # Windows may use the entire connect timeout before it
                    # reports that the SSH listener has not opened yet.
                    clock[0] += self.timeout
                    raise TimeoutError('Listener is still starting')
                super().connect()

        timer = SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
        process = SimpleNamespace(poll=lambda: None)
        with patch.object(launcher, 'HTTPConnection', SlowFirstConnection), patch.object(launcher, 'time', timer):
            launcher.wait_for_existing_server(process, self.network.url, .6)
        self.assertEqual(len(attempts), 2)

    def test_stalled_client_does_not_block_another_connection(self):
        for url in self.urls:
            with self.subTest(url=url):
                self.network.entered.clear()
                self.network.resume.clear()
                self.network.fault = 'stall'
                slow = DevClient(url, timeout=.06, read_retries=0)
                with ThreadPoolExecutor(max_workers=1) as executor:
                    pending = executor.submit(slow.status)
                    self.assertTrue(self.network.entered.wait(.5))
                    self.assertFalse(DevClient(self.network.url, timeout=.3).status().lease_active)
                    with self.assertRaises(DevClientError):
                        pending.result(timeout=.5)
                self.network.resume.set()
                slow.timeout = 1.0
                self.assertFalse(slow.status().lease_active)

    def test_dropped_status_reply_recovers_through_the_configured_retry(self):
        for url in self.urls:
            with self.subTest(url=url):
                client = DevClient(url, timeout=.5, read_retries=1)
                before = len(self.network.requests)
                self.network.fault = 'drop'
                self.assertFalse(client.status().lease_active)
                self.assertEqual(self.network.requests[before:], ['/api/status', '/api/status'])

    def test_occupied_port_fails_without_stopping_another_tunnel(self):
        collision = LauncherProcess(self.network, port=self.direct_tunnel.port, ready=False)
        self.addCleanup(collision.close)
        self.assertEqual(collision.process.wait(timeout=1), 1)
        self.assertEqual(collision.output(), '')
        self.assertIn('--local-port', collision.errors())
        self.assertFalse(DevClient(self.direct_tunnel.url, timeout=.3).status().lease_active)

    def test_wrong_server_protocol_fails_before_printing_a_url(self):
        self.network.fault = 'protocol'
        tunnel = LauncherProcess(self.network, ready=False)
        self.addCleanup(tunnel.close)
        self.assertEqual(tunnel.process.wait(timeout=1.5), 1)
        self.assertEqual(tunnel.output(), '')
        self.assertIn('Incompatible X-Lite3-Dev-Protocol', tunnel.errors())

    def test_unreachable_remote_port_exits_at_the_readiness_deadline(self):
        tunnel = LauncherProcess(self.network, remote_port=1, ready=False)
        self.addCleanup(tunnel.close)
        self.assertEqual(tunnel.process.wait(timeout=1.5), 1)
        self.assertEqual(tunnel.output(), '')
        self.assertIn('did not become ready', tunnel.errors())
        self.assertFalse(DevClient(self.jump_tunnel.url, timeout=.3).status().lease_active)

    def test_disconnect_releases_the_port_and_same_client_reconnects(self):
        tunnel = LauncherProcess(self.network)
        self.addCleanup(tunnel.close)
        client = DevClient(tunnel.url, timeout=.15)
        self.assertFalse(client.status().lease_active)
        tunnel.close()
        self.assertEqual(tunnel.process.returncode, 130)
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE
                                if os.name == 'nt' else socket.SO_REUSEADDR, 1)
            listener.bind(('127.0.0.1', tunnel.port))
        with self.assertRaises(DevClientError):
            client.status()
        replacement = LauncherProcess(self.network, port=tunnel.port)
        self.addCleanup(replacement.close)
        self.assertFalse(client.status().lease_active)
        self.assertFalse(DevClient(self.jump_tunnel.url, timeout=.3).status().lease_active)
