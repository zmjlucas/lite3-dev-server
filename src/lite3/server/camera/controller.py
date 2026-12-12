"""Camera source selection and shared capture coordination."""
import hashlib
import math
import os
import threading
import time

from lite3.server.camera import wide_angle
from lite3.server.camera.capture import capture, realsense_serial_for_source
from lite3.server.camera.sessions import _CaptureSessions
from lite3.server.camera.sources import discover_sources, source_for_id


class CaptureController:
    """Own one reusable capture per source and a default viewer selection."""

    def __init__(self, options, discover=None, capture_fn=None, stop_timeout=3.0):
        self.options = options
        ports = tuple(getattr(options, "camera_port", ()))
        self.discover = discover or (lambda: discover_sources(camera_ports=ports))
        self.capture_fn = capture_fn or capture
        self.stop_timeout = stop_timeout
        self._lock = threading.RLock()
        self._captures = _CaptureSessions(options, lambda: self.discover(), self.capture_fn,
                                           stop_timeout, self._lock)
        self._changed = threading.Condition(self._lock)
        self._stopping = threading.Event()
        self._startup_workers = []
        self._usb_sources = []
        self._wide_sources = []
        self._usb_ready = False
        self._wide_ready = not bool(options.wide_angle_host)
        self._started = False
        self._closed = False

    @property
    def frames(self):
        return self._captures.frames

    def _catalog(self, detected):
        public = []
        for entry in detected:
            session = self._captures.find(entry["id"])
            live = (not entry.get("ambiguous") and session is not None
                    and session.frames.snapshot()[0]["status"] == "live")
            source = {"id": entry["id"], "label": entry["label"], "device": entry["device"],
                      "backend": self._captures.backend_for(entry), "available": live or entry["available"],
                      "error": None if live else entry["error"], "kind": self._captures.kind_for(entry)}
            if entry.get("usb_port"):
                source["usb_port"] = entry["usb_port"]
            public.append(source)
        source_id = self.frames.snapshot()[0]["source_id"]
        selected = source_id if sum(entry["id"] == source_id for entry in detected) == 1 else None
        return {"sources": public, "selected": selected}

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

    def start(self):
        with self._lock:
            if self._started or self._closed:
                return
            self._started = True
            if self.options.source != "v4l2":
                self._captures.launch(self.options, None, [], initial=True)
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
                initial = self._captures.initial
                if initial is None and self.options.source == "v4l2":
                    matches = [entry for entry in self._usb_sources
                               if os.path.realpath(entry["device"]) == os.path.realpath(self.options.device)]
                    entry = matches[0] if len(matches) == 1 else None
                    options = self._captures.source_options(entry) if entry else self.options
                    options.device = self.options.device
                    self._captures.launch(options, entry["id"] if entry else None, self._usb_sources, initial=True)
                sources = self._usb_sources + self._wide_sources
                self._changed.notify_all()
            if once:
                # A named read starts only its requested capture after rediscovery.
                return
            arms = [entry for entry in sources if entry["kind"] == "sxw"]
            if len(arms) == 1 and arms[0]["available"]:
                try:
                    self._activate(arms[0]["id"], False, sources)
                except (OSError, RuntimeError, ValueError):
                    pass
            if not getattr(self.options, "retry_camera", False) or self._stopping.wait(5):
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

    def _resolve_source_serial(self, entry, deadline):
        """Match a USB path to its RealSense SDK serial within the read deadline."""
        result = []
        done = threading.Event()

        def resolve():
            try:
                import pyrealsense2 as rs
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
        self._captures.activate(source_id, select, detected, deadline, self._resolve_source_serial)
        with self._lock:
            return self._catalog(detected)

    def select(self, source_id):
        """Select a source for legacy viewer routes, starting it if needed."""
        return self._activate(source_id, True)

    def activate(self, source_id):
        """Start a source for named reads without changing the viewer selection."""
        return self._activate(source_id, False)

    def frames_for(self, source_id):
        return self._captures.frames_for(source_id)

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
                initial = self._captures.initial
                configured = (initial is not None and kind is not None and
                              ((kind == "depth" and initial.options.source == "realsense" and
                                bool(getattr(self.options, "serial", None))) or
                               (initial.options.source == "v4l2" and initial.frames.kind == kind)))
                target_id = initial.frames.snapshot()[0]["source_id"] if configured else source_id
                match = source_for_id(sources, target_id) if target_id else None
                known = self._captures.find(target_id) if target_id is not None else None
                if known is not None and known.usable():
                    frames = known.frames
                    selected_id = target_id
                    activate = False
                elif configured and target_id is None:
                    frames = initial.frames
                    selected_id = None
                    activate = False
                else:
                    if target_id:
                        matches = [match] if match else []
                    else:
                        matches = [entry for entry in sources if self._captures.kind_for(entry) == kind]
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
                    if kind == "depth" and self._captures.backend_for(entry) != "realsense":
                        raise RuntimeError("Depth data requires the RealSense backend")
                    selected_id = entry["id"]
                    identified = self._captures.find(selected_id)
                    session = identified or self._captures.unidentified_initial(entry)
                    needs_identity = (session is initial and session is not None and
                                      session.frames.snapshot()[0]["source_id"] is None and
                                      session.options.source == "realsense" and bool(self.options.serial) and
                                      selected_id not in activated)
                    if needs_identity:
                        frames = None
                        activate = True
                    elif session is not None and (session.usable() or selected_id in activated):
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
                        if entry["kind"] != "rtsp" and (not entry["available"] or identified is not None):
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
            sessions = self._captures.close()
            workers = list(self._startup_workers)
            self._changed.notify_all()
        deadline = time.monotonic() + self.stop_timeout
        for session in sessions:
            session.wait_until_stopped(max(0, deadline - time.monotonic()))
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))
        return all(not session.producer.is_alive() for session in sessions) and all(
            not worker.is_alive() for worker in workers)
