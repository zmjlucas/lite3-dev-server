"""Check passive packet copies independently of a live robot or ROS install."""
from collections import deque
import errno
from pathlib import Path
import socket
import struct
import sys
import time
import unittest
from unittest.mock import patch

from src import dog_state, dog_state_capture as capture
from tests.test_control import Clock
from tests.test_dog_state import legacy_state_packet, state_packet


FIXTURE = Path(__file__).parent / 'fixtures' / 'dog-state-sz0udr-ipv4.hex'


def checksum(data):
    words = [int.from_bytes(data[i:i + 2].ljust(2, b'\0'), 'big')
             for i in range(0, len(data), 2)]
    total = sum(words)
    while total > 65535:
        total = (total & 65535) + (total >> 16)
    return total ^ 65535


def ip_packet(payload, source='192.168.1.120', port=43897, options=b''):
    source = socket.inet_aton(source)
    target = socket.inet_aton('192.168.1.103')
    udp = struct.pack('!HHHH', 33736, port, len(payload) + 8, 0) + payload
    check = checksum(source + target + b'\0\x11' + struct.pack('!H', len(udp)) + udp)
    udp = udp[:6] + struct.pack('!H', check or 65535) + udp[8:]
    header = struct.pack('!BBHHHBBH4s4s', 0x45 + len(options) // 4, 0,
                         20 + len(options) + len(udp), 1, 0x4000, 64, 17, 0,
                         source, target) + options
    header = header[:10] + struct.pack('!H', checksum(header)) + header[12:]
    return header + udp


def repair_ip_header(packet):
    packet = bytearray(packet)
    packet[10:12] = b'\0\0'
    struct.pack_into('!H', packet, 10, checksum(packet[:(packet[0] & 15) * 4]))
    return bytes(packet)


class PacketDecodeTests(unittest.TestCase):
    def test_real_capture_and_ip_options_keep_original_udp_source(self):
        captured = bytes.fromhex(FIXTURE.read_text())
        expected = (captured[28:], ('192.168.1.120', 33736))
        self.assertEqual(capture.decode_udp_packet(captured, '192.168.1.120', 43897), expected)
        packet = ip_packet(captured[28:], options=b'\x01\x01\x01\x01')
        self.assertEqual(capture.decode_udp_packet(packet, '192.168.1.120', 43897), expected)

    def test_corruption_fragments_and_unrelated_datagrams_cannot_refresh_state(self):
        valid = bytes.fromhex(FIXTURE.read_text())
        bad = [valid[:10], valid[:-1], ip_packet(valid[28:], source='192.168.1.121'),
               ip_packet(valid[28:], port=43898)]
        for offset in (10, 22, 25, 26, 55):  # IP, port/length, UDP checksum and payload
            packet = bytearray(valid)
            packet[offset] ^= 1
            bad.append(bytes(packet))
        for offset, value in ((0, 0x65), (0, 0x44), (6, 0x20), (7, 1), (9, 6), (3, 239)):
            packet = bytearray(valid)
            packet[offset] = value
            bad.append(repair_ip_header(packet))
        packet = bytearray(valid)
        packet[24:28] = struct.pack('!HH', 219, 0)  # UDP length mismatch, checksum disabled
        bad.append(bytes(packet))
        for packet in bad:
            with self.subTest(prefix=packet[:28].hex(), size=len(packet)):
                self.assertIsNone(capture.decode_udp_packet(packet, '192.168.1.120', 43897))

    def test_ipv4_udp_checksum_may_be_omitted(self):
        packet = bytearray(ip_packet(legacy_state_packet()))
        packet[26:28] = b'\0\0'
        self.assertEqual(capture.decode_udp_packet(packet, '192.168.1.120', 43897),
                         (legacy_state_packet(), ('192.168.1.120', 33736)))


class RawSocket:
    def __init__(self, events):
        self.events = deque(events)
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def recvfrom(self, size):
        event = self.events.popleft()
        if callable(event):
            event = event()
        if isinstance(event, Exception):
            raise event
        packet, address = event
        return packet[:size], address

    def close(self):
        self.closed = True


def packet_adapter(raw):
    adapter = capture.PacketSocket.__new__(capture.PacketSocket)
    adapter._socket = raw
    adapter._host = '192.168.1.120'
    adapter._port = 43897
    adapter._local_addresses = {socket.inet_aton('192.168.1.103')}
    return adapter


class PacketReceiverTests(unittest.TestCase):
    def test_outgoing_packets_are_ignored_and_oversized_uploads_reach_validation(self):
        packet = ip_packet(state_packet())
        raw = RawSocket([(packet, ('eth0', 0x800, 4, 1, b'')),
                         (packet, ('eth0', 0x800, 0, 1, b'')),
                         (ip_packet(state_packet() + b'extra'), ('eth0', 0x800, 0, 1, b''))])
        adapter = packet_adapter(raw)
        self.assertEqual(adapter.recvfrom(221), (b'', ('0.0.0.0', 0)))
        self.assertEqual(adapter.recvfrom(221), (state_packet(), ('192.168.1.120', 33736)))
        receiver = dog_state.DogStateReceiver('192.168.1.120')
        self.addCleanup(receiver.close)
        receiver._accept_datagram(state_packet(), ('192.168.1.120', 33736))
        receiver._accept_datagram(*adapter.recvfrom(221))
        self.assertFalse(receiver.snapshot()['observed'])

    def test_forwarded_ip_destination_cannot_refresh_local_feedback(self):
        packet = bytearray(ip_packet(state_packet()))
        packet[16:20] = socket.inet_aton('192.168.1.200')
        packet[26:28] = b'\0\0'  # Valid IPv4 UDP checksum omission.
        packet = repair_ip_header(packet)
        raw = RawSocket([(packet, ('eth0', 0x800, 0, 1, b''))])
        self.assertEqual(packet_adapter(raw).recvfrom(221), (b'', ('0.0.0.0', 0)))

    def test_stalled_capture_queue_stays_untrusted_until_new_arrival(self):
        for recover in (False, True):
            with self.subTest(recover=recover):
                clock = Clock()
                receiver = dog_state.DogStateReceiver('192.168.1.120', clock=clock, interface='eth0')
                self.addCleanup(receiver.close)
                frame = (ip_packet(legacy_state_packet()), ('eth0', 0x800, 0, 1, b''))
                empty = BlockingIOError(errno.EAGAIN, 'empty')

                def stalled():
                    clock.now += 1
                    return frame

                def stop():
                    receiver._stop.set()
                    return socket.timeout()

                events = [frame, empty, stalled, frame, empty]
                if recover:
                    events += [frame, empty]
                raw = RawSocket(events + [stop])
                receiver._socket = packet_adapter(raw)
                receiver._initial_empty_at = clock()
                receiver._run()
                self.assertEqual(receiver.snapshot()['motion_ready'], recover)
                self.assertTrue(raw.closed)

    def test_capture_permission_error_leaves_actions_unavailable(self):
        receiver = dog_state.DogStateReceiver('192.168.1.120', interface='eth0')
        self.addCleanup(receiver.close)
        with patch.object(capture, 'PacketSocket', side_effect=PermissionError(errno.EPERM, 'denied')):
            receiver.start()
        feedback = receiver.snapshot()
        self.assertFalse(feedback['observed'])
        self.assertFalse(feedback['motion_ready'])
        self.assertIn('CAP_NET_RAW', feedback['reason'])
        self.assertIn('eth0', feedback['reason'])

    def test_transient_capture_failure_recovers_and_close_ends_retries(self):
        for fail_at_start in (False, True):
            with self.subTest(fail_at_start=fail_at_start):
                packet = legacy_state_packet()
                receiver = dog_state.DogStateReceiver('192.168.1.120', interface='eth0')
                self.addCleanup(receiver.close)
                class HealthySocket(RawSocket):
                    def recvfrom(self, size):
                        if self.events:
                            return super().recvfrom(size)
                        if self.timeout == 0:
                            raise BlockingIOError(errno.EAGAIN, 'empty')
                        time.sleep(.005)
                        raise socket.timeout()

                healthy = HealthySocket([(packet, ('192.168.1.120', 33736))])
                broken = (OSError(errno.ENODEV, 'interface absent') if fail_at_start else
                          RawSocket([OSError(errno.ENETDOWN, 'interface went down')]))
                with patch.object(capture, 'PacketSocket', side_effect=[broken, healthy]), \
                        patch.object(dog_state, 'CAPTURE_RETRY_SECONDS', .01, create=True):
                    receiver.start()
                    deadline = time.monotonic() + 1
                    while not receiver.snapshot()['observed'] and time.monotonic() < deadline:
                        time.sleep(.005)
                    self.assertTrue(receiver.snapshot()['motion_ready'], receiver.snapshot())
                    receiver.close()
                    self.assertFalse(receiver.snapshot()['observed'])
                    self.assertTrue(healthy.closed)


@unittest.skipUnless(sys.platform.startswith('linux'), 'AF_PACKET requires Linux')
class LinuxCoexistenceTests(unittest.TestCase):
    def test_udp_owner_and_passive_receiver_both_receive_each_state(self):
        owner = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(owner.close)
        owner.bind(('127.0.0.1', 0))
        owner.settimeout(1)
        port = owner.getsockname()[1]
        try:
            probe = capture.PacketSocket('127.0.0.1', port, 'lo')
        except PermissionError:
            self.skipTest('CAP_NET_RAW is required for the Linux integration check')
        probe.close()
        receiver = dog_state.DogStateReceiver('127.0.0.1', port, interface='lo').start()
        self.addCleanup(receiver.close)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(sender.close)
        # Linux may hand AF_PACKET an unfinished loopback checksum. IPv4 permits
        # omission; use that valid format while runtime validation stays strict.
        sender.setsockopt(socket.SOL_SOCKET, 11, 1)  # Linux SO_NO_CHECK
        for make in (legacy_state_packet, state_packet):
            sender.sendto(make(), ('127.0.0.1', port))
            self.assertEqual(owner.recvfrom(1024)[0], make())
            deadline = time.monotonic() + 1
            while not receiver.snapshot()['motion_ready'] and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertTrue(receiver.snapshot()['motion_ready'], receiver.snapshot())
            receiver._invalidate('wait for the next layout')
        receiver.close()
        sender.sendto(b'ROS2 still owns the port', ('127.0.0.1', port))
        self.assertEqual(owner.recvfrom(1024)[0], b'ROS2 still owns the port')
