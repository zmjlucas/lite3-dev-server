"""Passive Lite3 posture feedback with bounded freshness and independent UDP IO.

The 208-byte native RobotState and 12-byte packed wrapper follow the vendor:
https://github.com/DeepRoboticsLab/Lite3_ROS/blob/e4ab5dc1c7f3ff46274162a1ef302253936578aa/src/transfer/include/protocol.hpp#L29-L55
The legacy 200-byte, pack(4) layout has no policy field and is still emitted
by sz0udr's firmware. Each layout uses its own verified offsets. Data starts
at packet byte 12. This receiver never transmits packets.
"""
import errno
import ipaddress
import math
import socket
import struct
import threading
import time

from lite3.protocol.verification import feedback_missing
from lite3.server.dog.speaker import SPEAKER_RESPONSE

STATE_CODE = 0x0901
STATE_SIZE = 208
MAX_AGE = 0.5
RECEIVE_TIMEOUT = 0.1
DRAIN_BATCH = 64
CAPTURE_RETRY_SECONDS = 1.0


def posture_source(feedback, destination=None):
    """Admission shared by the server request path and locked UDP send.

    The standalone deployed server has no SDK dependency. Keep the SDK's
    read-only preflight equivalent to this authoritative direction check.
    """
    if not feedback['fresh'] or not feedback['observed'] or feedback['simulated']:
        return None
    posture = feedback.get('posture', 'unknown')
    if posture in ('lying', 'standing'):
        return posture
    if (destination == 'standing' and feedback['observed'] and not feedback['simulated']
            and feedback.get('initialization') == 'awaiting_first_stand'
            and feedback['basic_state'] == 98 and feedback['gait_state'] == 0
            and feedback['motion_state'] == 0 and feedback.get('balanced') is True):
        return 'awaiting_first_stand'
    return None


class ModeGuard:
    """Recheck a mode change under the receiver lock before each mode write."""

    def __init__(self, source, strict):
        self.source = source
        self.strict = strict
        self.missing = source is None

    def accepts(self, feedback):
        if not self.strict and feedback_missing(feedback):
            self.missing = True
            return True
        current = posture_source(feedback)
        if current is None or (self.source is not None and current != self.source):
            return False
        self.source = current
        return True


def _decode(packet):
    """Decode the two supported wire layouts, preserving their C padding."""
    if len(packet) < 12:
        raise ValueError('Invalid dog state packet length')
    code, size, kind = struct.unpack_from('<III', packet)
    if code != STATE_CODE or size not in (200, 208) or kind != 1:
        raise ValueError('Invalid dog state packet header')
    if len(packet) != 12 + size:
        raise ValueError('Invalid dog state packet length')
    payload = memoryview(packet)[12:]
    basic, gait = struct.unpack_from('<ii', payload)
    if size == 200:
        policy = 0
        vectors, motion_offset, battery, balance, ultrasound = 8, 164, 168, 180, 184
    else:
        policy = struct.unpack_from('<i', payload, 8)[0]
        vectors, motion_offset, battery, balance, ultrasound = 16, 172, 176, 188, 192
    motion = struct.unpack_from('<i', payload, motion_offset)[0]
    need_move = payload[balance]
    if min(basic, gait, policy, motion) < 0 or need_move not in (0, 1):
        raise ValueError('Invalid dog state fields')
    values = (struct.unpack_from('<18d', payload, vectors)
              + struct.unpack_from('<d', payload, battery)
              + struct.unpack_from('<2d', payload, ultrasound))
    if not all(math.isfinite(value) for value in values):
        raise ValueError('Nonfinite dog state telemetry')
    # Deeprcs 2.0.153's verified legacy upload masks basic state with 98 until
    # its first stand command is accepted. The native layout has no verified
    # equivalent. This marker says nothing about physical stand completion.
    initialization = ('awaiting_first_stand' if size == 200 and basic == 98 else
                      'initialized' if basic in (1, 6) else 'unknown')
    return {'basic_state': basic, 'gait_state': gait, 'motion_state': motion,
            'balanced': need_move == 0, 'initialization': initialization,
            'orientation_deg': dict(zip(('roll', 'pitch', 'yaw'), values[0:3])),
            'angular_velocity_rad_s': dict(zip(('roll', 'pitch', 'yaw'), values[3:6])),
            'velocity_world': dict(zip(('vx', 'vy', 'yaw'), values[12:15])),
            'velocity_body': dict(zip(('vx', 'vy', 'yaw'), values[15:18]))}


class DogStateReceiver:
    """Receive UDP uploads or passive packet copies and expose cached feedback.

    ``start`` opens the socket. Transient capture-interface failures retry while
    motion stays blocked; ``close`` permanently clears the observed sample.
    The lifecycle mutex is separate from the short snapshot/state mutex.
    Feedback age uses the last proven empty UDP queue as an arrival lower bound,
    so queue and processing delays count toward age even before a long stall.
    """

    def __init__(self, host, port=43897, clock=time.monotonic, interface=None):
        try:
            address = ipaddress.IPv4Address(host) if isinstance(host, str) else None
        except ipaddress.AddressValueError:
            address = None
        if address is None or address.is_unspecified or address.is_multicast:
            raise ValueError('Dog state host must be a unicast numeric IPv4 address')
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Dog state port must be an integer from 1 to 65535')
        if interface is not None:
            from lite3.server.dog.state_capture import validate_interface
            validate_interface(interface)
        self._host = str(address)
        self._port = port
        self._interface = interface
        self._clock = clock
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._stop = threading.Event()
        self._socket = None
        self._thread = None
        self._started = False
        self._closed = False
        self._sample = None
        self._balance_lost = False
        self._received_at = None
        self._initial_empty_at = None
        self._reason = 'Dog state receiver has not started'
        self.speaker = None

    def start(self):
        with self._lifecycle_lock:
            if self._started or self._closed:
                return self
            self._started = True
            candidate = None
            try:
                candidate = self._open_socket()
            except OSError as error:
                self._socket_failure(error)
                if not self._retry_capture(error):
                    return self
            self._socket = candidate
            if candidate is not None:
                self._invalidate('Waiting for dog state feedback')
            self._thread = threading.Thread(target=self._run, name='lite3-dog-state')
            self._thread.daemon = True
            try:
                self._thread.start()
            except RuntimeError as error:
                self._thread = None
                if candidate is not None:
                    candidate.close()
                self._invalidate('Dog state receiver failed to start: {}'.format(error))
        return self

    def _open_socket(self):
        candidate = None
        self._initial_empty_at = self._clock()
        try:
            if self._interface is not None:
                from lite3.server.dog.state_capture import PacketSocket
                candidate = PacketSocket(self._host, self._port, self._interface)
            else:
                candidate = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                # Exclusive UDP ownership prevents stealing a ROS receiver's packets.
                candidate.bind(('0.0.0.0', self._port))
            candidate.settimeout(RECEIVE_TIMEOUT)
            return candidate
        except OSError:
            if candidate is not None:
                candidate.close()
            raise

    def _retry_capture(self, error):
        return self._interface is not None and error.errno in (
            errno.ENODEV, errno.ENETDOWN, errno.ENXIO, errno.EADDRNOTAVAIL, errno.ENETUNREACH)

    def _socket_failure(self, error):
        if self._interface is not None:
            permission = ' (Linux CAP_NET_RAW required)' if error.errno in (errno.EPERM, errno.EACCES) else ''
            self._invalidate('Dog state capture on {} failed{}: {}'.format(
                self._interface, permission, error))
        else:
            self._invalidate('Dog state receiver could not use UDP port {}: {}'.format(self._port, error))

    def close(self):
        with self._lifecycle_lock:
            with self._lock:
                self._closed = True
                self._sample = None
                self._received_at = None
                self._reason = 'Dog state receiver is closed'
            self._stop.set()
            worker = self._thread
            candidate = self._socket
            if candidate is not None:
                candidate.close()
        if worker is not None and worker is not threading.current_thread():
            worker.join(0.5)

    def snapshot(self):
        with self._lock:
            return self._snapshot_locked()

    def guarded_posture_send(self, expected, send, destination=None):
        """Hold telemetry publication until one bounded posture write completes.

        The caller owns the control lock first. The callback checks ownership
        deadlines and writes the datagram; it must not acquire this receiver
        lock or wait for feedback. It may return None without sending.
        """
        with self._lock:
            feedback = self._snapshot_locked()
            permitted = (expected.accepts(feedback) if isinstance(expected, ModeGuard)
                         else posture_source(feedback, destination) == expected)
            if not permitted:
                raise ValueError('Dog posture changed or feedback expired before toggle dispatch')
            return send()

    def _snapshot_locked(self):
        sample = self._sample
        age = None if sample is None else max(0.0, self._clock() - self._received_at)
        fresh = sample is not None and age <= MAX_AGE and not self._closed
        ready = bool(fresh and sample['basic_state'] == 6
                     and sample['gait_state'] in (0, 4, 5)
                     and sample['motion_state'] in (0, 1) and sample['balanced'])
        standing = bool(ready and sample['motion_state'] == 0)
        posture = 'unknown'
        if fresh and sample['motion_state'] == 0 and sample['balanced']:
            if sample['basic_state'] == 1:
                posture = 'lying'
            elif sample['basic_state'] == 6:
                posture = 'standing'
        reason = self._reason
        if sample is not None:
            if not fresh:
                reason = 'Dog state feedback is stale'
            elif sample['initialization'] == 'awaiting_first_stand':
                reason = 'Cold-start state 98 requires the first guarded stand request'
            elif not ready:
                reason = 'Dog must be balanced in a supported flat-gait standing or walking state'
        result = {
            'observed': sample is not None,
            'simulated': False,
            'fresh': fresh,
            'age_s': age,
            'basic_state': sample['basic_state'] if sample else None,
            'gait_state': sample['gait_state'] if sample else None,
            'motion_state': sample['motion_state'] if sample else None,
            'balanced': sample['balanced'] if sample else None,
            'balance_lost': self._balance_lost,
            'initialization': sample['initialization'] if sample else 'unknown',
            'standing': standing,
            'motion_ready': ready,
            'posture': posture,
            'sample_monotonic': self._received_at if sample else None,
            'reason': reason,
        }
        if sample is not None:
            for name in ('orientation_deg', 'angular_velocity_rad_s', 'velocity_world', 'velocity_body'):
                result[name] = dict(sample[name])
        return result

    def _invalidate(self, reason):
        with self._lock:
            if self._closed:
                return
            self._sample = None
            self._received_at = None
            self._reason = reason

    def _accept_datagram(self, packet, source, received_at=None, *, speaker_only=False):
        if received_at is None:
            received_at = self._clock()
        if source[0] != self._host:
            return
        if len(packet) >= 4 and struct.unpack_from('<I', packet)[0] == SPEAKER_RESPONSE:
            if self.speaker is not None:
                self.speaker.accept(packet, received_at)
            return
        if speaker_only:
            return
        # Other vendor channels carry joint/IMU data and cannot refresh posture.
        if len(packet) >= 4 and struct.unpack_from('<I', packet)[0] != STATE_CODE:
            return
        try:
            sample = _decode(packet)
        except (ValueError, struct.error):
            self._invalidate('Invalid dog state feedback received')
            return
        with self._lock:
            if self._closed:
                return
            self._sample = sample
            self._received_at = received_at
            # A stale packet or a gap in uploads cannot establish recovery.
            if self._clock() - received_at <= MAX_AGE:
                self._balance_lost = not sample['balanced']
            self._reason = None

    def _drain_queue(self, candidate, received_at, speaker_received_at=None):
        """Share one freshness bound across a backlog until the queue is empty.

        A None bound discards posture packets. Once a bound expires, remaining
        posture packets are discarded. Speaker replies retain the conservative
        queue bound when one is known. The returned time precedes the empty read.
        """
        if speaker_received_at is None:
            speaker_received_at = received_at
        candidate.settimeout(0.0)
        try:
            while not self._stop.is_set():
                for _ in range(DRAIN_BATCH):
                    if self._stop.is_set():
                        return None
                    checked_at = self._clock()
                    if received_at is not None and checked_at - received_at > MAX_AGE:
                        self._invalidate('Dog state backlog is stale; waiting for fresh feedback')
                        received_at = None
                    try:
                        packet, source = candidate.recvfrom(12 + STATE_SIZE + 1)
                    except BlockingIOError as error:
                        if error.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                            return checked_at
                        raise
                    if received_at is not None:
                        self._accept_datagram(packet, source, received_at=received_at)
                    elif speaker_received_at is not None:
                        self._accept_datagram(packet, source, received_at=speaker_received_at, speaker_only=True)
                # A flooded socket stays untrusted and yields between bounded batches.
                self._stop.wait(0.001)
            return None
        finally:
            try:
                candidate.settimeout(RECEIVE_TIMEOUT)
            except OSError:
                if not self._stop.is_set():
                    raise

    def _run(self):
        candidate = self._socket
        while not self._stop.is_set():
            if candidate is None:
                if self._stop.wait(CAPTURE_RETRY_SECONDS):
                    break
                with self._lifecycle_lock:
                    if self._stop.is_set():
                        break
                    try:
                        candidate = self._open_socket()
                    except OSError as error:
                        self._socket_failure(error)
                        if not self._retry_capture(error):
                            break
                        continue
                    self._socket = candidate
                    self._invalidate('Waiting for dog state feedback')
            retry = False
            try:
                self._receive(candidate)
            except OSError as error:
                if not self._stop.is_set():
                    self._socket_failure(error)
                    retry = self._retry_capture(error)
            finally:
                candidate.close()
                with self._lifecycle_lock:
                    if self._socket is candidate:
                        self._socket = None
            if not retry:
                break
            candidate = None

    def _receive(self, candidate):
        empty_at = (self._clock() if self._initial_empty_at is None
                    else self._initial_empty_at)
        while not self._stop.is_set():
            wait_started = self._clock()
            try:
                # One extra byte makes oversized datagrams fail length checks.
                packet, source = candidate.recvfrom(12 + STATE_SIZE + 1)
            except socket.timeout:
                # Retain pre-wait time in case scheduling delayed the timeout.
                empty_at = wait_started
                continue
            received_at = empty_at
            if self._clock() - empty_at > MAX_AGE:
                self._invalidate('Dog state receiver stalled; waiting for fresh feedback')
                self._accept_datagram(packet, source, received_at=empty_at, speaker_only=True)
                received_at = None
            else:
                # Only a previously empty queue bounds the packet's arrival.
                self._accept_datagram(packet, source, received_at=received_at)
            empty_at = self._drain_queue(candidate, received_at, speaker_received_at=empty_at)
            if empty_at is None:
                break
