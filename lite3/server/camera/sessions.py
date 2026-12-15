"""Capture session state, identity, and lifetime."""
import argparse
import os
import threading
import time

from lite3.server.camera.sources import SOURCE_KINDS, discover_sources, physical_port_matches, source_for_id


class LatestFrame:
    """Share the latest frame between the capture thread and all viewer requests."""

    def __init__(self, source, stale_after=2.0, source_id=None, kind=None, discover=None):
        self.source = source
        self.source_id = source_id
        self.kind = kind
        self._discover = discover or discover_sources
        self.stale_after = stale_after
        self._changed = threading.Condition()
        self._frame = None
        self._image = None
        self._depth = None
        self._captured_at = None
        self._sequence = 0
        self._generation = 0
        self._error = None
        self._retired = False

    def _age(self):
        if self._captured_at is not None:
            return time.monotonic() - self._captured_at
        return None

    def publish(self, jpeg, image=None, depth=None, device_timestamp_ms=None):
        with self._changed:
            if self._retired:
                return
            age = self._age()
            if self._error or (age is not None and age >= self.stale_after):
                self._generation += 1
            self._frame = jpeg
            self._image = jpeg if image is None else image
            self._depth = depth
            self._device_timestamp_ms = device_timestamp_ms
            self._captured_at = time.monotonic()
            self._error = None
            self._sequence += 1
            self._changed.notify_all()

    def fail(self, message):
        with self._changed:
            if self._retired:
                return False
            changed = message != self._error
            self._error = message
            self._changed.notify_all()
            return changed

    def retire(self, message):
        """End this capture generation permanently, including any late producer writes."""
        with self._changed:
            self._retired = True
            self._frame = None
            self._image = None
            self._depth = None
            self._error = message
            self._generation += 1
            self._changed.notify_all()

    def identify(self, source_id, kind=None):
        """Bind a discovered identity without replacing an established one."""
        with self._changed:
            if not self._retired and (self._sequence == 0 or
                                      (self.source_id is None and source_id is not None)):
                self.source_id = source_id
                if kind is not None:
                    self.kind = kind
                self._changed.notify_all()

    def observe_usb_port(self, physical_port, detected=None):
        """Identify a RealSense capture from the SDK's physical-port report."""
        initial = detected is not None
        if detected is None:
            try:
                detected = self._discover()
            except (OSError, RuntimeError):
                detected = []
        matching = [entry for entry in detected if entry["kind"] == "d435i"
                    and physical_port_matches(physical_port, entry["usb_path"])]
        if len(matching) > 1 or (matching and matching[0].get("ambiguous")):
            raise RuntimeError("Multiple USB nodes match the RealSense camera")
        if matching:
            source_id = matching[0]["id"]
            if self.source_id is not None and source_id != self.source_id:
                raise RuntimeError("The RealSense camera identity changed")
            self.identify(source_id, "depth")
        elif initial:
            self.identify(None, "depth")

    def observe_usb_source(self, device, source_id):
        """Resolve a USB source again before opening its current device."""
        try:
            detected = self._discover()
        except (OSError, RuntimeError):
            detected = []
        if source_id:
            entry = source_for_id(detected, source_id)
            if entry is None:
                raise RuntimeError("The selected camera is unavailable. Refresh the source list.")
        else:
            matching = [item for item in detected
                        if os.path.realpath(item["device"]) == os.path.realpath(device)]
            if len(matching) > 1:
                raise RuntimeError("Multiple USB nodes match this camera device")
            if not matching:
                return None
            entry = matching[0]
        if not entry["available"]:
            raise RuntimeError(entry["error"] or "The selected camera is unavailable")
        self.identify(entry["id"], SOURCE_KINDS[entry["kind"]])
        return entry

    def snapshot(self):
        with self._changed:
            age = self._age()
            error = self._error
            if error:
                status = "error"
            elif age is None:
                status = "starting"
            elif age >= self.stale_after:
                status = "stale"
                error = "No recent frames. The server will wait for video."
            else:
                status = "live"
            health = {
                "source": self.source,
                "source_id": self.source_id,
                "status": status,
                "frame_age_s": None if age is None else round(age, 3),
                "stale_after_s": self.stale_after,
                "error": error,
                "generation": self._generation,
            }
            return health, self._frame if status == "live" else None, self._sequence

    def frame_data(self):
        """Take one consistent snapshot of the source identity and paired images."""
        with self._changed:
            health, preview, _ = self.snapshot()
            if preview is None:
                return health, None, None, None
            health.update(sequence=self._sequence, published_monotonic=self._captured_at,
                          device_timestamp_ms=self._device_timestamp_ms)
            return health, self.kind, self._image, self._depth

    def wait_for_data(self, deadline, source_id=None):
        """Wait for a live frame and, when requested, its source identity."""
        with self._changed:
            while True:
                data = self.frame_data()
                health, _, image, _ = data
                identified = health["source_id"]
                if (health["status"] in ("error", "stale") or
                        (source_id is not None and identified is not None and identified != source_id) or
                        (image is not None and (source_id is None or identified == source_id))):
                    return data
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if source_id is not None and identified is None and image is not None:
                        return (dict(health, status="starting", error="Timed out waiting for camera identity"),
                                data[1], None, None)
                    return data
                self._changed.wait(remaining)

    def wait_for_frame(self, sequence, generation):
        with self._changed:
            while not self._error and generation == self._generation:
                age = self._age()
                if age is None or age >= self.stale_after:
                    break
                if sequence != self._sequence:
                    return self._frame, self._sequence
                self._changed.wait(self.stale_after - age)
            return None, sequence


class _CaptureSession(LatestFrame):
    def __init__(self, options, source_id, kind, capture_fn, discover):
        super().__init__(options.source, source_id=source_id, kind=kind, discover=discover)
        self.options = options
        self.frames = self
        self.stop = threading.Event()
        # The RTSP owner must finish reaping its child even if shutdown times out.
        self.producer = threading.Thread(target=capture_fn, args=(options, self, self.stop),
                                         daemon=options.source != "rtsp")

    def usable(self):
        return (self.producer.is_alive() and not self.stop.is_set()
                and self.snapshot()[0]["status"] in ("live", "starting"))

    def retire_capture(self, message):
        self.retire(message)
        self.stop.set()

    def wait_until_stopped(self, timeout):
        self.producer.join(timeout)
        return not self.producer.is_alive()

class _CaptureSessions:
    """Reuse, select, and retire captures under the controller's shared lock."""

    def __init__(self, options, discover, capture_fn, stop_timeout, lock):
        self.options = options
        self.discover = discover
        self.capture_fn = capture_fn
        self.stop_timeout = stop_timeout
        self._lock = lock
        self._frame_type = LatestFrame
        self.frames = LatestFrame(options.source)
        self._sessions = []
        self.initial = None
        self._pending = {}
        self._source_locks = {}
        self._closed = False

    def find(self, source_id):
        return next((session for session in self._sessions
                     if session.frames.snapshot()[0]["source_id"] == source_id), None)

    @staticmethod
    def kind_for(entry):
        return SOURCE_KINDS[entry["kind"]]

    def backend_for(self, entry):
        if entry["kind"] == "rtsp":
            return "rtsp"
        return "realsense" if entry["kind"] == "d435i" and self.options.source == "realsense" else "v4l2"

    def source_options(self, entry):
        options = argparse.Namespace(**vars(self.options))
        options.source = self.backend_for(entry)
        if options.source == "realsense":
            options.device = None
            options.usb_path = entry["usb_path"]
            options.serial = None
        else:
            options.depth = False
            options.serial = None
            if options.source == "v4l2":
                options.device = entry["device"]
                options.usb_path = entry.get("usb_path")
                options.pixel_format = entry["pixel_format"]
            else:
                options.device = None
        return options

    def launch(self, options, selected, detected, initial=False):
        options = argparse.Namespace(**vars(options))
        options.camera_sources = detected
        options.camera_source_id = selected
        entry = next((item for item in detected if item["id"] == selected), None)
        kind = self.kind_for(entry) if entry else ("depth" if options.source == "realsense" else None)
        session = _CaptureSession(options, selected, kind, self.capture_fn, self.discover)
        self._sessions.append(session)
        if initial:
            self.initial = session
            self.frames = session.frames
        session.producer.start()
        return session

    def unidentified_initial(self, entry):
        session = self.initial
        if session is None or session not in self._sessions or session.frames.snapshot()[0]["source_id"] is not None:
            return None
        if session.options.source == "realsense" and entry["kind"] == "d435i":
            return session
        if session.options.source == "v4l2" and self.backend_for(entry) == "v4l2":
            if os.path.realpath(session.options.device) == os.path.realpath(entry["device"]):
                return session
        return None

    def activate(self, source_id, select, detected, deadline, resolve_source_serial):
        entry = source_for_id(detected, source_id)
        if entry is None:
            raise ValueError("That camera is unavailable. Refresh the source list.")
        with self._lock:
            if self._closed:
                raise RuntimeError("The camera server is stopping")
            lock_key = ("usb", entry["usb_path"]) if entry.get("usb_path") else ("id", source_id)
            source_lock = self._source_locks.setdefault(lock_key, threading.Lock())
        if deadline is None:
            source_lock.acquire()
        elif not source_lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError("Timed out waiting for the camera")
        try:
            with self._lock:
                if self._closed:
                    raise RuntimeError("The camera server is stopping")
                session = self.find(source_id)
                if session is not None and session.usable():
                    if select:
                        self.frames = session.frames
                    return
                if not entry["available"]:
                    raise RuntimeError(entry["error"] or "That camera is unavailable. Refresh the source list.")
                initial = self.unidentified_initial(entry) if session is None else None
                needs_serial = (initial is not None and initial.options.source == "realsense" and
                                bool(self.options.serial))
            if needs_serial and resolve_source_serial(entry, deadline) != self.options.serial:
                initial = None
            with self._lock:
                if self._closed:
                    raise RuntimeError("The camera server is stopping")
                session = self.find(source_id) or session
                if session is not None and session.usable():
                    if select:
                        self.frames = session.frames
                    return
                if initial is not None and self.unidentified_initial(entry) is not initial:
                    initial = None
                if initial is not None and initial.usable():
                    if select:
                        raise RuntimeError("The initial camera is still being identified. Try again shortly.")
                    self._pending[source_id] = initial
                    return
                if session is None:
                    session = initial
                if entry.get("usb_path"):
                    related = {item["id"] for item in detected if item.get("usb_path") == entry["usb_path"]}
                    sibling = next((other for other in self._sessions if other is not session
                                    and (other.source_id in related or
                                         getattr(other.options, "usb_path", None) == entry["usb_path"])
                                    and other.usable()), None)
                    if sibling is not None:
                        if not select or session is not None:
                            raise RuntimeError("This source shares an existing camera capture")
                        session = sibling
                if session is not None:
                    session.retire_capture("Camera capture is restarting")
            if session is not None:
                wait = self.stop_timeout if deadline is None else min(
                    self.stop_timeout, max(0, deadline - time.monotonic()))
                if not session.wait_until_stopped(wait):
                    if deadline is not None and time.monotonic() >= deadline:
                        raise TimeoutError("Timed out waiting for the camera")
                    raise RuntimeError("The camera did not stop. Restart the server after resolving the device problem.")
            with self._lock:
                if self._closed:
                    raise RuntimeError("The camera server is stopping")
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for the camera")
                if session is not None and session in self._sessions:
                    self._sessions.remove(session)
                was_default = session is not None and self.frames is session.frames
                was_initial = session is not None and self.initial is session
                options = self.source_options(entry)
                if was_initial and options.source == "realsense":
                    options.serial = self.options.serial
                session = self.launch(options, source_id, detected)
                if was_initial:
                    self.initial = session
                self._pending.pop(source_id, None)
                if select or was_default:
                    self.frames = session.frames
                return
        finally:
            source_lock.release()

    def frames_for(self, source_id):
        with self._lock:
            session = self.find(source_id)
            if session is not None:
                return session.frames
            pending = self._pending.get(source_id)
            if pending is None or pending.frames.snapshot()[0]["source_id"] is not None:
                return None
            health = pending.frames.snapshot()[0]
            frames = self._frame_type(pending.frames.source, source_id=source_id, kind=pending.frames.kind)
            if health["status"] in ("error", "stale"):
                frames.fail(health["error"] or "The initial camera could not be identified.")
            return frames

    def close(self):
        with self._lock:
            self._closed = True
            sessions = list(self._sessions)
            for session in sessions:
                session.retire_capture("The server stopped")
            return sessions

