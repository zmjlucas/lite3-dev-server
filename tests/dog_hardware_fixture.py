"""Real controller and SDK transport seam with synthetic firmware and no network."""
from contextlib import contextmanager
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import socket
import struct
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import patch

from src.control import ControlError, ControlService
from src.dog_state import DogStateReceiver
from src.lite3_dev_server.api import PROTOCOL_HEADER, PROTOCOL_VERSION


def captured_startup():
    return bytes.fromhex((Path(__file__).parent / 'fixtures' /
                          'dog-state-sz0udr-ipv4.hex').read_text())[28:]


class FirmwareSink:
    def __init__(self, receiver):
        self.receiver = receiver
        self.lock = threading.Lock()
        self.packets = []
        self.basic, self.gait = 98, 0
        self.axes = {}
        self.standing_at = None
        self.raw = captured_startup()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.publish, daemon=True)
        self.worker.start()

    def settimeout(self, timeout):
        pass

    def sendto(self, packet, target):
        code, value, kind = struct.unpack('<III', packet[:12])
        amount = struct.unpack('<d', packet[12:])[0] if len(packet) == 20 else struct.unpack('<i', packet[4:8])[0]
        with self.lock:
            self.packets.append((code, amount, time.monotonic(), self.basic, self.gait))
            if code == 0x21010202:
                self.basic = 5
                self.standing_at = time.monotonic() + .03
            elif code in (0x21010300, 0x21010307, 0x21010303):
                self.gait = {0x21010300: 0, 0x21010307: 4, 0x21010303: 5}[code]
            elif code in (0x140, 0x141, 0x145, 0x21010130, 0x21010131, 0x21010135):
                self.axes[code] = amount
        return len(packet)

    def publish(self):
        while not self.stop.is_set():
            with self.lock:
                if self.standing_at is not None and time.monotonic() >= self.standing_at:
                    self.basic = 6
                    self.standing_at = None
                raw = bytearray(self.raw)
                struct.pack_into('<ii', raw, 12, self.basic, self.gait)
                struct.pack_into('<i', raw, 12 + 164, int(any(self.axes.values())))
            self.receiver._accept_datagram(raw, ('127.0.0.1', 43893))
            self.stop.wait(.005)

    def close(self):
        self.stop.set()
        self.worker.join(1)


class ControllerHTTP:
    def __init__(self, control):
        self.control = control
        self.calls = []

    def open(self, request, timeout=None):
        route = urlsplit(request.full_url).path.split('/api/', 1)[1]
        body = json.loads(request.data) if request.data else None
        self.calls.append((route, body))
        headers = Message()
        headers[PROTOCOL_HEADER] = PROTOCOL_VERSION
        try:
            result = self.control.status() if route == 'status' else self.control.dispatch(route, body)
        except ControlError as error:
            raise HTTPError(request.full_url, 409, str(error), headers,
                            BytesIO(json.dumps(dict(error=str(error), code=error.code)).encode()))
        response = BytesIO(json.dumps(result).encode())
        response.headers = headers
        return response


@contextmanager
def hardware_controller():
    receiver = DogStateReceiver('127.0.0.1')
    receiver._accept_datagram(captured_startup(), ('127.0.0.1', 43893))
    service = ControlService(dog_host='127.0.0.1', dog_state=receiver)
    sink = FirmwareSink(receiver)
    endpoint = ControllerHTTP(service)
    original_socket = socket.socket
    def create_socket(family=socket.AF_INET, type=socket.SOCK_STREAM, *args, **kwargs):
        if type == socket.SOCK_DGRAM:
            return sink
        # asyncio uses a local wake-up socket pair (TCP on some platforms).
        return original_socket(family, type, *args, **kwargs)
    with patch.object(receiver, 'start', return_value=receiver), \
            patch('src.control.socket.socket', side_effect=create_socket), \
            patch('src.lite3_dev_server.client.build_opener', return_value=endpoint):
        service.start()
        try:
            yield service, sink, endpoint
        finally:
            service.close()
            sink.close()
