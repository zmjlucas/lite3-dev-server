"""Shared capture sessions and viewer source selection."""
import argparse
import hashlib
import math
import os
import threading
import time

if __package__:
    from . import wide_angle
    from .camera_sources import SOURCE_KINDS, discover_sources
else:
    import wide_angle
    from camera_sources import SOURCE_KINDS, discover_sources


class _CaptureSession:
    def __init__(self, options, frames, stop, producer):
        self.options = options
        self.frames = frames
        self.stop = stop
        self.producer = producer


class CaptureController:
    """Own one reusable capture per source and a default viewer selection."""

    def __init__(self, options, discover=None, capture_fn=None, stop_timeout=3.0):
        if __package__:
            from .camera import LatestFrame, capture
        else:
            from camera import LatestFrame, capture
        self._frame_type = LatestFrame
        self.options = options
        self.discover = discover or discover_sources
        self.capture_fn = capture_fn or capture
        self.stop_timeout = stop_timeout
        self.frames = self._frame_type(options.source)
        self._sessions = []
        self._initial = None
        self._pending = {}
        self._source_locks = {}
        self._lock = threading.RLock()
        self._changed = threading.Condition(self._lock)
        self._stopping = threading.Event()
        self._startup_workers = []
        self._usb_sources = []
        self._wide_sources = []
        self._usb_ready = False
        self._wide_ready = not bool(options.wide_angle_host)
        self._started = False
        self._closed = False

    def _find_session(self, source_id):
        return next((session for session in self._sessions
                     if session.frames.snapshot()[0]["source_id"] == source_id), None)

    @staticmethod
    def _usable(session):
        return (session.producer.is_alive() and not session.stop.is_set()
                and session.frames.snapshot()[0]["status"] in ("live", "starting"))

    def _catalog(self, detected):
        public = []
        for entry in detected:
            session = self._find_session(entry["id"])
            live = session is not None and session.frames.snapshot()[0]["status"] == "live"
            public.append({"id": entry["id"], "label": entry["label"], "device": entry["device"],
                           "backend": self._backend(entry), "available": live or entry["available"],
                           "error": None if live else entry["error"], "kind": self._kind(entry)})
        source_id = self.frames.snapshot()[0]["source_id"]
        selected = source_id if any(entry["id"] == source_id for entry in detected) else None
        return {"sources": public, "selected": selected}

    @staticmethod
    def _kind(entry):
        return SOURCE_KINDS[entry["kind"]]

    def _backend(self, entry):
        if entry["kind"] == "rtsp":
            return "rtsp"
        return "realsense" if entry["kind"] == "d435i" and self.options.source == "realsense" else "v4l2"

    def _source_options(self, entry):
        options = argparse.Namespace(**vars(self.options))
        options.source = self._backend(entry)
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

    def _switchable_sources(self):
        detected = self.discover()
        host = self.options.wide_angle_host
        if not host:
            return detected
        identity = hashlib.sha256(wide_angle.endpoint(host).encode("ascii")).hexdigest()[:24]
        error = None
        try:
            wide_angle.probe(host)
        except RuntimeError as failure:
            error = str(failure)
        return [*detected, {"id": "camera-" + identity, "kind": "rtsp", "label": wide_angle.LABEL,
                           "device": host, "available": error is None, "error": error}]

    def _launch(self, options, selected, detected, initial=False):
        options = argparse.Namespace(**vars(options))
        options.camera_sources = detected
        options.camera_source_id = selected
        entry = next((item for item in detected if item["id"] == selected), None)
        kind = self._kind(entry) if entry else ("depth" if options.source == "realsense" else None)
        frames = self._frame_type(options.source, source_id=selected, kind=kind)
        stop = threading.Event()
        # The RTSP owner must finish reaping its child even if shutdown times out.
        producer = threading.Thread(target=self.capture_fn, args=(options, frames, stop),
                                    daemon=options.source != "rtsp")
        session = _CaptureSession(options, frames, stop, producer)
        self._sessions.append(session)
        if initial:
            self._initial = session
            self.frames = frames
        producer.start()
        return session

    def start(self):
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
            if self.options.source != "v4l2":
                self._launch(self.options, None, [], initial=True)
            workers = [threading.Thread(target=self._prewarm_usb, daemon=True)]
            if self.options.wide_angle_host:
                workers.append(threading.Thread(target=self._prewarm_wide, daemon=True))
            self._startup_workers.extend(workers)
            for worker in workers:
                worker.start()

    def _prewarm_usb(self, once=False):
        while not self._stopping.is_set():
            try:
                detected = self.discover()
            except (OSError, RuntimeError):
                detected = []
            with self._changed:
                if self._closed:
                    return
                self._usb_sources = [entry for entry in detected if entry["kind"] != "rtsp"]
                self._usb_ready = True
                initial = self._initial
                if initial is None and self.options.source == "v4l2":
                    matches = [entry for entry in self._usb_sources
                               if os.path.realpath(entry["device"]) == os.path.realpath(self.options.device)]
                    entry = matches[0] if len(matches) == 1 else None
                    options = self._source_options(entry) if entry else self.options
                    options.device = self.options.device
                    self._launch(options, entry["id"] if entry else None, self._usb_sources, initial=True)
                sources = self._usb_sources + self._wide_sources
                self._changed.notify_all()
            arms = [entry for entry in sources if entry["kind"] == "sxw"]
            if len(arms) == 1 and arms[0]["available"]:
                try:
                    self._activate(arms[0]["id"], False, sources)
                except (OSError, RuntimeError, ValueError):
                    pass
            if once or not getattr(self.options, "retry_camera", False) or self._stopping.wait(5):
                return

    def _prewarm_wide(self, once=False):
        host = self.options.wide_angle_host
        identity = hashlib.sha256(wide_angle.endpoint(host).encode("ascii")).hexdigest()[:24]
        while not self._stopping.is_set():
            error = None
            try:
                wide_angle.probe(host)
            except RuntimeError as failure:
                error = str(failure)
            entry = {"id": "camera-" + identity, "kind": "rtsp", "label": wide_angle.LABEL,
                     "device": host, "available": error is None, "error": error}
            with self._changed:
                if self._closed:
                    return
                self._wide_sources = [entry]
                self._wide_ready = True
                sources = self._usb_sources + self._wide_sources
                self._changed.notify_all()
            if entry["available"]:
                try:
                    self._activate(entry["id"], False, sources)
                except (OSError, RuntimeError, ValueError):
                    pass
            if once or not getattr(self.options, "retry_camera", False) or self._stopping.wait(5):
                return

    def catalog(self):
        detected = self._switchable_sources()
        with self._changed:
            self._usb_sources = [entry for entry in detected if entry["kind"] != "rtsp"]
            self._wide_sources = [entry for entry in detected if entry["kind"] == "rtsp"]
            self._usb_ready = self._wide_ready = True
            self._changed.notify_all()
            return self._catalog(detected)

    def _unidentified_initial(self, entry):
        session = self._initial
        if session is None or session not in self._sessions or session.frames.snapshot()[0]["source_id"] is not None:
            return None
        if session.options.source == "realsense" and entry["kind"] == "d435i":
            return session
        if session.options.source == "v4l2" and self._backend(entry) == "v4l2":
            if os.path.realpath(session.options.device) == os.path.realpath(entry["device"]):
                return session
        return None

    def _resolve_source_serial(self, entry, deadline):
        """Match a USB path to its RealSense SDK serial within the read deadline."""
        result = []
        done = threading.Event()

        def resolve():
            try:
                import pyrealsense2 as rs
                if __package__:
                    from .camera import realsense_serial_for_source
                else:
                    from camera import realsense_serial_for_source
                result.append(realsense_serial_for_source(rs, entry["usb_path"]))
            except Exception as error:
                result.append(error)
            finally:
                done.set()

        threading.Thread(target=resolve, daemon=True).start()
        remaining = None if deadline is None else max(0, deadline - time.monotonic())
        if not done.wait(remaining):
            raise TimeoutError("Timed out waiting for camera identity")
        if isinstance(result[0], Exception):
            raise RuntimeError("Cannot identify the selected RealSense camera: {}".format(result[0]))
        return result[0]

    def _activate(self, source_id, select, detected=None, deadline=None):
        if detected is None:
            detected = self._switchable_sources()
        entry = next((item for item in detected if item["id"] == source_id), None)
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
                session = self._find_session(source_id)
                if session is not None and self._usable(session):
                    if select:
                        self.frames = session.frames
                    return self._catalog(detected)
                if not entry["available"]:
                    raise RuntimeError(entry["error"] or "That camera is unavailable. Refresh the source list.")
                initial = self._unidentified_initial(entry) if session is None else None
                needs_serial = (initial is not None and initial.options.source == "realsense" and
                                bool(self.options.serial))
            if needs_serial and self._resolve_source_serial(entry, deadline) != self.options.serial:
                initial = None
            with self._lock:
                if self._closed:
                    raise RuntimeError("The camera server is stopping")
                session = self._find_session(source_id) or session
                if session is not None and self._usable(session):
                    if select:
                        self.frames = session.frames
                    return self._catalog(detected)
                if initial is not None and self._unidentified_initial(entry) is not initial:
                    initial = None
                if initial is not None and self._usable(initial):
                    if select:
                        raise RuntimeError("The initial camera is still being identified. Try again shortly.")
                    self._pending[source_id] = initial
                    return self._catalog(detected)
                if session is None:
                    session = initial
                if session is None and entry.get("usb_path"):
                    session = next((active for active in self._sessions
                                    if getattr(active.options, "usb_path", None) == entry["usb_path"]), None)
                if session is not None:
                    if not select and session.frames.source_id not in (None, source_id):
                        raise RuntimeError("This source shares an existing camera capture")
                    session.frames.retire("Camera capture is restarting")
                    session.stop.set()
            if session is not None:
                wait = self.stop_timeout if deadline is None else min(
                    self.stop_timeout, max(0, deadline - time.monotonic()))
                session.producer.join(wait)
                if session.producer.is_alive():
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
                was_initial = session is not None and self._initial is session
                session = self._launch(self._source_options(entry), source_id, detected)
                if was_initial:
                    self._initial = session
                self._pending.pop(source_id, None)
                if select or was_default:
                    self.frames = session.frames
                return self._catalog(detected)
        finally:
            source_lock.release()

    def select(self, source_id):
        """Select a source for legacy viewer routes, starting it if needed."""
        return self._activate(source_id, True)

    def activate(self, source_id):
        """Start a source for named reads without changing the viewer selection."""
        return self._activate(source_id, False)

    def frames_for(self, source_id):
        with self._lock:
            session = self._find_session(source_id)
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

    def _refresh(self, wide):
        if wide:
            self._wide_ready = False
        else:
            self._usb_ready = False
        self._startup_workers = [worker for worker in self._startup_workers if worker.is_alive()]
        target = self._prewarm_wide if wide else self._prewarm_usb
        worker = threading.Thread(target=target, args=(True,), daemon=True)
        self._startup_workers.append(worker)
        worker.start()

    def read_frame(self, kind=None, source_id=None, timeout=10.0):
        """Return a current frame from one named kind or verified source."""
        if (kind is None) == (source_id is None):
            raise ValueError("Choose one camera kind or source ID")
        if kind is not None and kind not in ("wide_angle", "arm", "depth"):
            raise ValueError("Unknown camera kind")
        if kind == "depth" and self.options.source != "realsense":
            raise RuntimeError("Depth data requires the RealSense backend")
        if source_id is not None and (not isinstance(source_id, str) or not 1 <= len(source_id) <= 128):
            raise ValueError("Invalid camera source ID")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or
                not math.isfinite(timeout) or not 0 < timeout <= 60):
            raise ValueError("Camera timeout must be finite, positive and at most 60 seconds")
        deadline = time.monotonic() + timeout
        retried_wide = False
        retried_usb = False
        activated = set()
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for the camera")
            with self._changed:
                if self._closed:
                    raise RuntimeError("The camera server is stopping")
                sources = self._usb_sources + self._wide_sources
                initial = self._initial
                configured = (initial is not None and kind is not None and
                              ((kind == "depth" and initial.options.source == "realsense" and
                                bool(getattr(self.options, "serial", None))) or
                               (initial.options.source == "v4l2" and initial.frames.kind == kind)))
                known = self._find_session(source_id) if source_id is not None else None
                if known is not None and self._usable(known):
                    frames = known.frames
                    selected_id = source_id
                    activate = False
                elif configured:
                    frames = initial.frames
                    selected_id = None
                    activate = False
                else:
                    matches = ([entry for entry in sources if entry["id"] == source_id] if source_id else
                               [entry for entry in sources if self._kind(entry) == kind])
                    pending = ((not self._wide_ready if kind == "wide_angle" else not self._usb_ready)
                               if kind else not (self._usb_ready and self._wide_ready))
                    if not matches and pending:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("Timed out waiting for camera discovery")
                        self._changed.wait(remaining)
                        continue
                    if len(matches) > 1:
                        raise ValueError("Multiple {} cameras found; select a source ID".format(kind))
                    if not matches:
                        if kind != "wide_angle" and not retried_usb:
                            self._refresh(False)
                            retried_usb = True
                            continue
                        raise ValueError("That camera is unavailable. Refresh the source list.")
                    entry = matches[0]
                    if kind == "depth" and self._backend(entry) != "realsense":
                        raise RuntimeError("Depth data requires the RealSense backend")
                    selected_id = entry["id"]
                    session = self._find_session(selected_id)
                    if session is None:
                        session = self._unidentified_initial(entry)
                    needs_identity = (session is initial and session is not None and
                                      session.frames.snapshot()[0]["source_id"] is None and
                                      session.options.source == "realsense" and bool(self.options.serial) and
                                      selected_id not in activated)
                    if needs_identity:
                        frames = None
                        activate = True
                    elif session is not None and (self._usable(session) or selected_id in activated):
                        frames = session.frames
                        activate = False
                    else:
                        if not entry["available"] and entry["kind"] == "rtsp":
                            if not self._wide_ready:
                                self._changed.wait(max(0, deadline - time.monotonic()))
                                continue
                            if not retried_wide:
                                self._refresh(True)
                                retried_wide = True
                                continue
                        if not entry["available"] and entry["kind"] != "rtsp":
                            if not self._usb_ready:
                                self._changed.wait(max(0, deadline - time.monotonic()))
                                continue
                            if not retried_usb:
                                self._refresh(False)
                                retried_usb = True
                                continue
                        if not entry["available"]:
                            raise RuntimeError(entry["error"] or "That camera is unavailable")
                        frames = None
                        activate = True
            if activate:
                self._activate(selected_id, False, sources, deadline)
                activated.add(selected_id)
                continue
            data = frames.wait_for_data(deadline, selected_id)
            health = data[0]
            if selected_id is not None and health["source_id"] not in (None, selected_id):
                continue
            if (selected_id is not None and health["source_id"] is None and health["status"] == "error"
                    and selected_id not in activated):
                continue
            if data[2] is None and health["status"] == "starting" and time.monotonic() >= deadline:
                return (dict(health, error=health["error"] or "Timed out waiting for the camera frame"),) + data[1:]
            return data

    def shutdown(self):
        with self._changed:
            self._closed = True
            self._stopping.set()
            sessions = list(self._sessions)
            workers = list(self._startup_workers)
            for session in sessions:
                session.stop.set()
                session.frames.retire("The server stopped")
            self._changed.notify_all()
        deadline = time.monotonic() + self.stop_timeout
        for session in sessions:
            session.producer.join(max(0, deadline - time.monotonic()))
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))
        return all(not session.producer.is_alive() for session in sessions) and all(
            not worker.is_alive() for worker in workers)
