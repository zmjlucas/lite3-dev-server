"""Check passive packet copies independently of a live robot or ROS install."""
from pathlib import Path
import socket
import struct
import unittest

from lite3.server.dog import state_capture as capture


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


class PacketDecodeTests(unittest.TestCase):
    def test_real_capture_and_ip_options_keep_original_udp_source(self):
        captured = bytes.fromhex(FIXTURE.read_text())
        expected = (captured[28:], ('192.168.1.120', 33736))
        self.assertEqual(capture.decode_udp_packet(captured, '192.168.1.120', 43897), expected)
        packet = ip_packet(captured[28:], options=b'\x01\x01\x01\x01')
        self.assertEqual(capture.decode_udp_packet(packet, '192.168.1.120', 43897), expected)
