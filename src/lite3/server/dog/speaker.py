"""Speaker switch commands and the last observed vendor response."""
import socket
import struct
import threading


SPEAKER_COMMAND = 0x2101030D
SPEAKER_RESPONSE = 0x11050F08


class SpeakerSwitch:
    """Send speaker commands independently of the motion writer and lease."""

    def __init__(self, target, available, clock):
        self._target = target
        self._available = available
        self._clock = clock
        self._lock = threading.Lock()
        self._closed = False
        self._enabled = None
        self._received_at = None

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError('enabled must be a boolean')
        self._send(int(enabled))

    def query(self):
        self._send(2)

    def _send(self, value):
        with self._lock:
            if self._closed or not self._available:
                raise RuntimeError('Speaker control is unavailable')
            packet = struct.pack('<III', SPEAKER_COMMAND, value, 0)
            candidate = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                candidate.settimeout(.01)
                if candidate.sendto(packet, self._target) != len(packet):
                    raise OSError('Incomplete speaker UDP datagram')
                self._enabled = None
                self._received_at = None
            finally:
                candidate.close()

    def accept(self, packet, received_at):
        if len(packet) != 12:
            return
        code, value, kind = struct.unpack('<III', packet)
        if code != SPEAKER_RESPONSE or value not in (0, 1) or kind != 0:
            return
        with self._lock:
            if not self._closed:
                self._enabled = bool(value)
                self._received_at = received_at

    def status(self):
        with self._lock:
            age = None if self._received_at is None else max(0.0, self._clock() - self._received_at)
            return {'enabled': self._enabled, 'age_s': age}

    def close(self):
        with self._lock:
            self._closed = True
