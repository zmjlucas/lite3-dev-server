#!/usr/bin/env python3
"""R5 serial worker; Python 3.6 and pySerial 3.4 compatible."""
import argparse
import json
import math
import re
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Dict
    from lite3.protocol.arm import ArmFeedbackJoint, ObservedArmState

MOTION_BLOCK_REASON = "Hardware arm motion is disabled."
LIMITS_DEG: 'Dict[ArmFeedbackJoint, float]' = {"b": 180.0, "s": 90.0, "e": 90.0, "w": 90.0, "h": 45.0}
MAX_SPEED_DEG_S = 360.0
MAX_LINE = 4096
MAX_QUERY_BYTES = 16384
MAX_REQUEST = 512


class FeedbackUnavailable(TimeoutError):
    """The port accepted the full T105 query but no reply arrived in time."""


def validate_device(device):
    if (not isinstance(device, str) or len(device) > 255 or
            not re.fullmatch(r"/dev/[A-Za-z0-9_./-]+", device) or
            any(part in ("", ".", "..") for part in device.split("/")[2:])):
        raise ValueError("Arm device must be a plain absolute path under /dev.")
    return device


def finite_angle(value, limit):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not math.isfinite(value) or abs(value) > limit):
        raise ValueError("Invalid or out-of-range arm feedback.")
    return float(value)


def finite_number(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not math.isfinite(value)):
        raise ValueError("Arm values must be finite numbers.")
    return float(value)


def command_target(axis, value):
    value = finite_number(value)
    if axis not in LIMITS_DEG or abs(value) > LIMITS_DEG[axis]:
        raise ValueError("Arm {} target is outside the permitted range.".format(axis))
    return value


def command_speed(value):
    value = finite_number(value)
    if not 0 < value < MAX_SPEED_DEG_S:
        raise ValueError("Arm speed must be greater than 0 and less than 360 degrees per second.")
    return value


def motion_targets(targets, speed, acceleration=10.0):
    if not isinstance(targets, dict) or set(targets) != set("bsewh"):
        raise ValueError("A complete five-joint target is required.")
    # Explicit goals are checked by the motion owner. A full serial command
    # also contains measured joint positions, which can exceed those limits.
    result = {axis: finite_number(value) for axis, value in targets.items()}
    speed = command_speed(speed)
    acceleration = finite_number(acceleration)
    if acceleration <= 0:
        raise ValueError("Arm acceleration must be positive.")
    return result, speed, acceleration


def observed_state(position: 'Dict[ArmFeedbackJoint, float]', moving: bool) -> 'ObservedArmState':
    return {
        "position_deg": position,
        "moving": moving,
        "observed": True,
        "motion_enabled": False,
        "reason": MOTION_BLOCK_REASON,
    }


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field.")
        result[key] = value
    return result


def decode_json(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)


class SerialSession:
    """Keep one serial port open until an I/O or protocol fault."""

    def __init__(self, device, timeout=2.0, strict_feedback=False):
        self.strict_feedback = strict_feedback
        self.device = validate_device(device)
        self.timeout = finite_angle(timeout, 10.0)
        if self.timeout <= 0:
            raise ValueError("Arm read timeout must be positive.")
        self._port = None
        self._failed = False
        self._closed = False

    @property
    def connected(self):
        """Local transport state, including failure cleanup still in progress."""
        return self._port is not None and not self._failed and not self._closed

    def _open(self):
        # Importing this module and constructing the gateway need no pySerial.
        import serial
        self._port = serial.Serial(port=None, baudrate=115200, timeout=0.05,
                                   write_timeout=0.2, exclusive=True)
        # pySerial 3.4 __enter__ opens port=None prematurely. Do not use it.
        self._port.dtr = False
        self._port.rts = False
        self._port.port = self.device
        self._port.open()

    def read_state(self) -> 'ObservedArmState':
        if self._closed or self._failed:
            raise RuntimeError("Arm session unavailable; explicit reconnect required.")
        try:
            if self._port is None:
                self._open()
            return self._query()
        except FeedbackUnavailable:
            raise
        except Exception:
            self._failed = True
            self._close_port()
            raise

    def _query(self) -> 'ObservedArmState':
        # Reject buffered observations from earlier reads; never return a cache.
        self._port.reset_input_buffer()
        request = b'{"T":105}\n'
        if self._port.write(request) != len(request):
            raise OSError("Incomplete arm query write.")
        deadline = time.monotonic() + self.timeout
        line = bytearray()
        received = 0
        while time.monotonic() < deadline:
            self._port.timeout = min(0.05, max(0.001, deadline - time.monotonic()))
            chunk = self._port.read(1)
            if not chunk:
                continue
            line.extend(chunk)
            received += len(chunk)
            if len(line) > MAX_LINE or received > MAX_QUERY_BYTES:
                raise ValueError("Arm feedback exceeded output limit.")
            if chunk != b"\n":
                continue
            try:
                value = decode_json(bytes(line))
            except (ValueError, UnicodeError):
                value = None
            line.clear()
            if (not isinstance(value, dict) or type(value.get("T")) is not int or
                    value["T"] != 1051):
                if self.strict_feedback:
                    raise ValueError("Unexpected arm feedback frame.")
                continue
            if self.strict_feedback and self._port.in_waiting:
                raise ValueError("Ambiguous additional arm feedback.")
            position: 'Dict[ArmFeedbackJoint, float]' = {}
            for axis in LIMITS_DEG:
                radians = finite_number(value.get("t" if axis == "h" else axis))
                # Shoulder feedback uses the opposite direction to its target.
                position[axis] = math.degrees(-radians if axis == "s" else radians)
                if not math.isfinite(position[axis]):
                    raise ValueError("Invalid arm feedback.")
            move = value.get("move")
            if type(move) is not int or move not in (0, 1):
                raise ValueError("Invalid arm movement feedback.")
            if time.monotonic() >= deadline:
                break
            return observed_state(position, bool(move))
        raise FeedbackUnavailable("Arm feedback timed out.")

    def write_targets(self, targets, speed, acceleration=10.0):
        targets, speed, acceleration = motion_targets(targets, speed, acceleration)
        self._write_command(dict(targets, T=122, spd=speed, acc=acceleration))

    def set_adaptive_elasticity(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        values = dict(b=60, s=100, e=35, w=35, h=35) if enabled else dict.fromkeys("bsewh", 1000)
        self._write_command(dict(values, T=112, mode=int(enabled)))

    def _write_command(self, command):
        if self._closed or self._failed:
            raise RuntimeError("Arm session unavailable; explicit reconnect required.")
        payload = (json.dumps(command, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")
        try:
            if self._port is None:
                self._open()
            if self._port.write(payload) != len(payload):
                raise OSError("Incomplete arm target write.")
        except Exception:
            self._failed = True
            self._close_port()
            raise

    def _close_port(self):
        port, self._port = self._port, None
        if port is not None:
            try:
                port.close()
            except Exception:
                pass

    def close(self):
        self._closed = True
        self._close_port()


def serve(device, incoming, outgoing):
    session = SerialSession(device)
    try:
        while True:
            line = incoming.readline(MAX_REQUEST + 1)
            if not line:
                return
            request_id = None
            oversized = len(line) > MAX_REQUEST or not line.endswith(b"\n")
            try:
                if oversized:
                    raise ValueError("Request exceeds limit.")
                request = decode_json(line)
                if (not isinstance(request, dict) or
                        type(request["id"]) is not int or
                        not 0 < request["id"] < 2 ** 53):
                    raise ValueError("Invalid request identifier.")
                request_id = request["id"]
                if request.get("action") == "read_state" and set(request) == {"id", "action"}:
                    reply = {"id": request_id, "ok": True, "state": session.read_state()}
                elif request.get("action") == "write_targets" and set(request) == {"id", "action", "targets", "speed", "acceleration"}:
                    session.write_targets(request["targets"], request["speed"], request["acceleration"])
                    reply = {"id": request_id, "ok": True}
                elif request.get("action") == "set_adaptive_elasticity" and set(request) == {"id", "action", "enabled"}:
                    session.set_adaptive_elasticity(request["enabled"])
                    reply = {"id": request_id, "ok": True}
                else:
                    raise ValueError("Invalid arm request.")
            except FeedbackUnavailable:
                reply = {"id": request_id, "ok": False, "error": "feedback_unavailable"}
            except Exception:
                # Do not forward serial/SSH exception text or environment details.
                reply = {"id": request_id, "ok": False,
                         "error": "Arm request unavailable or invalid; explicit reconnect required."}
            outgoing.write((json.dumps(reply, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8"))
            outgoing.flush()
            if oversized:
                return
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description="R5 serial worker")
    parser.add_argument("--device", required=True, type=validate_device)
    args = parser.parse_args()
    serve(args.device, sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    main()
