"""Speaker commands and feedback through the robot's documented UDP interface."""
import socket
import struct
import threading
import time
import unittest

import lite3.sdk as sdk

from lite3.server.camera.sessions import LatestFrame
from lite3.server.control.service import ControlService
from lite3.server.dog.state import DogStateReceiver
from lite3.server.http.server import CameraHttpServer


class SpeakerSocketIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_loopback_http_udp_commands_and_feedback(self):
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
        client = await self.enterAsyncContext(sdk.Robot('http://127.0.0.1:{}'.format(server.server_port)))

        await client.speaker.set_enabled(True)
        self.assertEqual(sink.recvfrom(64)[0], struct.pack('<III', 0x2101030D, 1, 0))
        await client.speaker.query()
        self.assertEqual(sink.recvfrom(64)[0], struct.pack('<III', 0x2101030D, 2, 0))
        sink.sendto(struct.pack('<III', 0x11050F08, 1, 0), ('127.0.0.1', feedback_port))
        deadline = time.monotonic() + 1.0
        state = await client.speaker.status()
        while state.enabled is None and time.monotonic() < deadline:
            threading.Event().wait(.01)
            state = await client.speaker.status()
        self.assertIs(state.enabled, True)
        self.assertIsNotNone(state.age_s)
