"""Speaker commands and feedback through the robot's documented UDP interface."""
import ctypes
from email.parser import BytesParser
import errno
from io import BytesIO
import socket
import struct
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request

import lite3.sdk as sdk
from lite3.provenance import UNKNOWN_BUILD
from lite3.server.camera.sessions import LatestFrame
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from lite3.server.dog import state_capture
from lite3.server.http.server import CameraHttpServer, CameraRequestHandler
from tests.fixtures.http_connection import MemoryConnection
from tests.test_control import DatagramSink, TestClock
from tests.test_dog_state import state_packet
from tests.test_dog_state_capture import ip_packet


class _BpfInstruction(ctypes.Structure):
    _fields_ = [('code', ctypes.c_ushort), ('jt', ctypes.c_ubyte),
                ('jf', ctypes.c_ubyte), ('k', ctypes.c_uint32)]


class _BpfProgram(ctypes.Structure):
    _fields_ = [('length', ctypes.c_ushort), ('instructions', ctypes.POINTER(_BpfInstruction))]


class _FilterCapture:
    def setsockopt(self, level, option, value):
        if option == state_capture.SO_ATTACH_FILTER:
            program = _BpfProgram.from_buffer_copy(value)
            self.instructions = [(i.code, i.jt, i.jf, i.k)
                                 for i in program.instructions[:program.length]]


def _execute_bpf(instructions, packet):
    """Execute the classic BPF operations used by the production socket filter."""
    accumulator = index = pc = 0
    while pc < len(instructions):
        code, jt, jf, value = instructions[pc]
        if code in (0x30, 0x20, 0x28, 0x48, 0x40):
            offset = value + (index if code in (0x48, 0x40) else 0)
            width = {0x30: 1, 0x20: 4, 0x28: 2, 0x48: 2, 0x40: 4}[code]
            if offset + width > len(packet):
                return 0
            accumulator = int.from_bytes(packet[offset:offset + width], 'big')
        elif code == 0xb1:
            index = (packet[value] & 15) * 4
        elif code == 0x15:
            pc += jt if accumulator == value else jf
        elif code == 0x45:
            pc += jt if accumulator & value else jf
        elif code == 0x06:
            return value
        else:
            raise AssertionError('Unexpected BPF instruction: {}'.format(code))
        pc += 1
    raise AssertionError('BPF filter did not return')


class SpeakerTransportTests(unittest.TestCase):
    def setUp(self):
        self.clock = TestClock()
        self.sink = DatagramSink()
        socket_patch = patch('socket.socket', return_value=self.sink)
        socket_patch.start()
        self.addCleanup(socket_patch.stop)
        self.receiver = DogStateReceiver('127.0.0.1', clock=self.clock)
        self.service = ControlService(dog_host='127.0.0.1', dog_port=43893,
                                      clock=self.clock, dog_state=self.receiver)
        self.addCleanup(self.service.close)

    def test_switch_and_query_send_vendor_packets_without_claiming_observation(self):
        self.assertEqual(self.service.speaker.status(), {'enabled': None, 'age_s': None})
        for command, value in ((lambda: self.service.speaker.set_enabled(True), 1),
                               (lambda: self.service.speaker.set_enabled(False), 0),
                               (self.service.speaker.query, 2)):
            command()
            self.assertEqual(self.sink.packets[-1], (0x2101030D, value, 0, ('127.0.0.1', 43893)))
            self.assertEqual(self.service.speaker.status(), {'enabled': None, 'age_s': None})

    def test_response_updates_speaker_without_changing_dog_posture_feedback(self):
        self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 43893))
        before = self.receiver.snapshot()
        self.receiver._accept_datagram(struct.pack('<III', 0x11050F08, 1, 0), ('127.0.0.1', 43893))
        self.clock.advance(.2)
        self.assertTrue(self.service.speaker.status()['enabled'])
        self.assertAlmostEqual(self.service.speaker.status()['age_s'], .2)
        self.assertEqual(self.receiver.snapshot()['sample_monotonic'], before['sample_monotonic'])
        self.assertTrue(self.receiver.snapshot()['standing'])
        self.receiver._accept_datagram(struct.pack('<III', 0x11050F08, 0, 0), ('127.0.0.1', 43893))
        self.assertEqual(self.service.speaker.status()['enabled'], False)
        self.service.speaker.query()
        self.assertEqual(self.service.speaker.status(), {'enabled': None, 'age_s': None})

    def test_ignores_wrong_source_and_malformed_speaker_feedback(self):
        self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 43893))
        for payload, source in ((struct.pack('<III', 0x11050F08, 1, 0), '127.0.0.2'),
                                (struct.pack('<III', 0x11050F08, 2, 0), '127.0.0.1'),
                                (struct.pack('<III', 0x11050F08, 1, 1), '127.0.0.1'),
                                (struct.pack('<II', 0x11050F08, 1), '127.0.0.1')):
            self.receiver._accept_datagram(payload, (source, 43893))
            self.assertIsNone(self.service.speaker.status()['enabled'])
            self.assertTrue(self.receiver.snapshot()['standing'])

    def test_unavailable_modes_and_send_errors_leave_motion_ownership_unchanged(self):
        lease = self.service.dispatch('control/acquire', {'owner': 'speaker test'})['lease']
        self.receiver._accept_datagram(struct.pack('<III', 0x11050F08, 1, 0), ('127.0.0.1', 43893))
        with patch('socket.socket', side_effect=OSError('send unavailable')):
            with self.assertRaises(OSError):
                self.service.speaker.set_enabled(True)
        self.assertTrue(self.service.speaker.status()['enabled'])
        self.assertTrue(self.service.status()['lease_active'])
        self.service.dispatch('control/heartbeat', {'lease': lease})
        for mode in ('readonly', 'disabled'):
            other = ControlService(mode=mode, dog_host='127.0.0.1', dog_port=43893)
            self.addCleanup(other.close)
            with self.assertRaises(RuntimeError):
                other.speaker.set_enabled(True)
            with self.assertRaises(RuntimeError):
                other.speaker.query()
        self.assertEqual(self.sink.packets, [])

    def test_delayed_speaker_reply_survives_stale_posture_backlog(self):
        receiver, clock = self.receiver, self.clock
        receiver._accept_datagram(state_packet(), ('127.0.0.1', 43893))

        class DelayedSocket:
            def __init__(self):
                self.packets = [struct.pack('<III', 0x11050F08, 1, 0), state_packet(),
                                struct.pack('<III', 0x11050F08, 0, 0)]
                self.first = True

            def settimeout(self, timeout):
                pass

            def recvfrom(self, size):
                if self.first:
                    self.first = False
                    clock.advance(.51)
                if self.packets:
                    return self.packets.pop(0), ('127.0.0.1', 43893)
                receiver._stop.set()
                raise BlockingIOError(errno.EAGAIN, 'queue is empty')

        receiver._receive(DelayedSocket())
        observed = self.service.speaker.status()
        self.assertIs(observed['enabled'], False)
        self.assertAlmostEqual(observed['age_s'], .51)
        self.assertFalse(receiver.snapshot()['observed'])

    def test_passive_filter_accepts_speaker_and_state_but_keeps_other_packets_out(self):
        captured = _FilterCapture()
        state_capture._filter(captured, '192.168.1.120', 43897)
        cases = ((ip_packet(state_packet()), True),
                 (ip_packet(struct.pack('<III', 0x11050F08, 1, 0)), True),
                 (ip_packet(struct.pack('<III', 0x0902, 1, 0)), False),
                 (ip_packet(state_packet(), source='192.168.1.121'), False),
                 (ip_packet(state_packet(), port=43898), False))
        for packet, accepted in cases:
            with self.subTest(payload=packet[28:32], accepted=accepted):
                self.assertEqual(bool(_execute_bpf(captured.instructions, packet)), accepted)

    def test_sdk_switch_and_query_through_http_preserve_the_motion_lease(self):
        application = ControlApplication(self.service)

        def respond(request, timeout):
            path = urlsplit(request.full_url).path
            body = request.data or b''
            headers = 'Host: localhost:8080\r\n'
            if request.get_method() == 'POST':
                headers += 'Content-Type: application/json\r\nContent-Length: {}\r\n'.format(len(body))
            raw = '{} {} HTTP/1.1\r\n{}\r\n'.format(request.get_method(), path, headers).encode() + body
            connection = MemoryConnection(raw)
            host = SimpleNamespace(frames=LatestFrame('none'), application=application, build_info=UNKNOWN_BUILD)
            CameraRequestHandler(connection, ('127.0.0.1', 1), host)
            head, payload = bytes(connection.output).split(b'\r\n\r\n', 1)
            status = int(head.split()[1])
            response_headers = BytesParser().parsebytes(head.split(b'\r\n', 1)[1] + b'\r\n\r\n')
            if status >= 400:
                raise HTTPError(request.full_url, status, 'HTTP error', response_headers, BytesIO(payload))
            response = BytesIO(payload)
            response.headers = response_headers
            return response

        with patch('lite3.sdk._client.build_opener', return_value=SimpleNamespace(open=respond)):
            client = sdk.DevClient('http://127.0.0.1:8080')
            lease = client.acquire('speaker integration').lease
            self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 43893))
            crawl = client.toggle_crawl().dog.crawl_action
            self.service._tick()
            self.clock.advance(.21)
            self.receiver._accept_datagram(state_packet(), ('127.0.0.1', 43893))
            client.heartbeat()
            self.service._tick()
            completed = client.status().dog.crawl_action
            self.assertEqual((completed.id, completed.phase, completed.verified), (crawl.id, 'completed', False))
            self.assertIsNone(client.speaker_status().enabled)
            client.set_speaker(True)
            self.assertEqual(self.sink.packets[-1], (0x2101030D, 1, 0, ('127.0.0.1', 43893)))
            client.query_speaker()
            self.assertEqual(self.sink.packets[-1], (0x2101030D, 2, 0, ('127.0.0.1', 43893)))
            self.receiver._accept_datagram(struct.pack('<III', 0x11050F08, 1, 0), ('127.0.0.1', 43893))
            self.assertTrue(client.speaker_status().enabled)
            invalid = Request('http://127.0.0.1:8080/api/speaker/set', data=b'{"enabled":1}')
            with self.assertRaises(HTTPError) as rejected:
                respond(invalid, .1)
            self.assertEqual(rejected.exception.code, 400)
            with patch('socket.socket', side_effect=OSError('speaker transport failed')):
                with self.assertRaises(sdk.DevClientError):
                    client.set_speaker(False)
            self.assertEqual(client.lease, lease)
            self.assertTrue(client.heartbeat().lease_active)

    def test_sdk_rejects_nonboolean_switch_values(self):
        client = sdk.DevClient('http://127.0.0.1:8080')
        for value in (1, 0, 'on', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                client.set_speaker(value)


class SpeakerSocketIntegrationTests(unittest.TestCase):
    def test_real_loopback_http_udp_commands_and_feedback(self):
        sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sink.bind(('127.0.0.1', 0))
        sink.settimeout(.5)
        self.addCleanup(sink.close)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.bind(('127.0.0.1', 0))
        feedback_port = probe.getsockname()[1]
        probe.close()
        receiver = DogStateReceiver('127.0.0.1', port=feedback_port)
        control = ControlService(dog_host='127.0.0.1', dog_port=sink.getsockname()[1], dog_state=receiver)
        self.addCleanup(control.close)
        receiver.start()
        server = CameraHttpServer(0, LatestFrame('none'), bind='127.0.0.1', control=control)
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = sdk.DevClient('http://127.0.0.1:{}'.format(server.server_port))

        client.set_speaker(True)
        self.assertEqual(sink.recvfrom(64)[0], struct.pack('<III', 0x2101030D, 1, 0))
        client.query_speaker()
        self.assertEqual(sink.recvfrom(64)[0], struct.pack('<III', 0x2101030D, 2, 0))
        sink.sendto(struct.pack('<III', 0x11050F08, 1, 0), ('127.0.0.1', feedback_port))
        deadline = time.monotonic() + 1.0
        state = client.speaker_status()
        while state.enabled is None and time.monotonic() < deadline:
            threading.Event().wait(.01)
            state = client.speaker_status()
        self.assertIs(state.enabled, True)
        self.assertIsNotNone(state.age_s)
