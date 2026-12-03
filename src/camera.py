"""Independent camera captures and shared latest frames."""
import contextlib
import math
import os
from pathlib import Path
import sys
import threading
import time

if __package__:
    from . import wide_angle
    from .camera_sources import SOURCE_KINDS, discover_sources
else:
    import wide_angle
    from camera_sources import SOURCE_KINDS, discover_sources


class LatestFrame:
    """Share the latest frame between the capture thread and all viewer requests."""

    def __init__(self, source, stale_after=2.0, source_id=None, kind=None):
        self.source = source
        self.source_id = source_id
        self.kind = kind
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

    def publish(self, jpeg, image=None, depth=None):
        with self._changed:
            if self._retired:
                return
            age = self._age()
            if self._error or (age is not None and age >= self.stale_after):
                self._generation += 1
            self._frame = jpeg
            self._image = jpeg if image is None else image
            self._depth = depth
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


def _report_capture_error(frames, message):
    if frames.fail(message):
        print(message, file=sys.stderr, flush=True)


def encode_jpeg(cv2, image, quality):
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return jpeg.tobytes()


def _physical_port_matches(physical_port, usb_path):
    if not physical_port or not usb_path:
        return False
    port, parent = Path(physical_port), Path(usb_path)
    return port == parent or parent in port.parents


def _realsense_physical_port(rs, device):
    try:
        return device.get_info(rs.camera_info.physical_port)
    except RuntimeError:
        return None


def realsense_serial_for_source(rs, usb_path, serial=None):
    """Map a Linux USB parent to its SDK serial; sysfs USB serials are not SDK IDs."""
    matches = set()
    for device in rs.context().query_devices():
        if not _physical_port_matches(_realsense_physical_port(rs, device), usb_path):
            continue
        try:
            sdk_serial = device.get_info(rs.camera_info.serial_number)
        except RuntimeError:
            continue
        if sdk_serial and (serial is None or sdk_serial == serial):
            matches.add(sdk_serial)
    if len(matches) != 1:
        raise RuntimeError("Cannot uniquely match the selected USB camera to a RealSense SDK device. "
                           "Check the connection and any explicit --serial option.")
    return next(iter(matches))


def realsense_frames(options, frames, stop):
    if getattr(options, "_realsense_identity_missing", False):
        raise RuntimeError("Cannot retry an unidentified RealSense camera. Check its SDK serial number.")
    try:
        import pyrealsense2 as rs
        import numpy as np
        import cv2
    except ImportError as error:
        raise RuntimeError(
            "Cannot load the RealSense Python dependencies (pyrealsense2, numpy, cv2): {}".format(error)
        ) from error

    config = rs.config()
    usb_path = getattr(options, "usb_path", None)
    serial = realsense_serial_for_source(rs, usb_path, options.serial) if usb_path else options.serial
    if serial:
        config.enable_device(serial)
        options.serial = serial
    config.enable_stream(rs.stream.color, options.width, options.height, rs.format.bgr8, options.fps)
    # The RGB sensor can support resolutions that the depth sensor does not.
    # Let librealsense choose a Z16 depth resolution for the requested frame rate.
    config.enable_stream(rs.stream.depth, 0, 0, rs.format.z16, options.fps)

    pipeline = rs.pipeline()
    depth_enabled = True
    try:
        profile = pipeline.start(config)
    except RuntimeError as error:
        if options.depth:
            raise RuntimeError(
                "Cannot start RealSense. Check the device connection, other camera users, and stream profile. "
                "{}".format(error)
            ) from error
        # Preserve the existing RGB viewer when this device cannot stream depth
        # alongside the configured color profile. Named depth reads report this.
        config.disable_stream(rs.stream.depth)
        try:
            profile = pipeline.start(config)
        except RuntimeError as fallback_error:
            raise RuntimeError(
                "Cannot start RealSense. Check the device connection, other camera users, and stream profile. "
                "{}".format(fallback_error)
            ) from fallback_error
        depth_enabled = False
        print("RealSense depth unavailable; using RGB only: {}".format(error), file=sys.stderr, flush=True)
    try:
        if depth_enabled:
            depth_scale = profile.get_device().first_depth_sensor().get_depth_scale()
            if not math.isfinite(depth_scale) or depth_scale <= 0:
                raise RuntimeError("The RealSense depth scale is invalid")
            align = rs.align(rs.stream.color)
            colorizer = rs.colorizer() if options.depth else None
        physical_port = _realsense_physical_port(rs, profile.get_device())
        if usb_path and not _physical_port_matches(physical_port, usb_path):
            raise RuntimeError("The RealSense SDK started a different physical camera; capture was stopped.")
        if not serial:
            try:
                sdk_serial = profile.get_device().get_info(rs.camera_info.serial_number)
            except (AttributeError, RuntimeError):
                sdk_serial = None
            if isinstance(sdk_serial, str) and sdk_serial:
                options.serial = sdk_serial
            else:
                options._realsense_identity_missing = True
        matching = [entry["id"] for entry in getattr(options, "camera_sources", [])
                    if entry["kind"] == "d435i" and _physical_port_matches(physical_port, entry["usb_path"])]
        frames.identify(matching[0] if len(matching) == 1 else None, "depth")
        next_discovery = 0.0
        while not stop.is_set():
            if frames.snapshot()[0]["source_id"] is None and time.monotonic() >= next_discovery:
                next_discovery = time.monotonic() + 2.0
                try:
                    detected = discover_sources()
                except (OSError, RuntimeError):
                    detected = []
                matching = [entry["id"] for entry in detected if entry["kind"] == "d435i"
                            and _physical_port_matches(physical_port, entry["usb_path"])]
                if len(matching) == 1:
                    frames.identify(matching[0], "depth")
            try:
                captured = pipeline.wait_for_frames(1000)
                if depth_enabled:
                    captured = align.process(captured)
                color = captured.get_color_frame()
                if not color:
                    raise RuntimeError("The camera returned no RGB frame")
                image = np.asanyarray(color.get_data())
                raw_depth = None
                if depth_enabled:
                    depth = captured.get_depth_frame()
                    if not depth:
                        raise RuntimeError("The camera returned no depth frame")
                    depth_array = np.asanyarray(depth.get_data()).astype("<u2", copy=False)
                    height, width = depth_array.shape
                    raw_depth = (depth_array.tobytes(), width, height, depth_scale)
                color_jpeg = encode_jpeg(cv2, image, options.quality)
                if options.depth:
                    depth_rgb = np.asanyarray(colorizer.colorize(depth).get_data())
                    depth_bgr = cv2.cvtColor(depth_rgb, cv2.COLOR_RGB2BGR)
                    jpeg = encode_jpeg(cv2, np.hstack((image, depth_bgr)), options.quality)
                else:
                    jpeg = color_jpeg
            except Exception as error:
                _report_capture_error(frames, "Cannot read the RealSense frame: {}".format(error))
                stop.wait(0.25)
                continue
            if not stop.is_set():
                yield jpeg, color_jpeg, raw_depth
    finally:
        pipeline.stop()


def v4l2_frames(options, stop):
    try:
        import cv2
    except ImportError as error:
        raise RuntimeError("Cannot load OpenCV (cv2) for V4L2: {}".format(error)) from error

    device = options.device
    camera = cv2.VideoCapture(device, cv2.CAP_V4L2)
    try:
        if not camera.isOpened():
            raise RuntimeError("Cannot open V4L2 device {}. Check the device connection, other camera users, and permissions.".format(device))
        settings = (
            ("pixel format", cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*getattr(options, "pixel_format", "YUYV"))),
            ("width", cv2.CAP_PROP_FRAME_WIDTH, options.width),
            ("height", cv2.CAP_PROP_FRAME_HEIGHT, options.height),
            ("frame rate", cv2.CAP_PROP_FPS, options.fps),
        )
        for name, prop, value in settings:
            if not camera.set(prop, value):
                raise RuntimeError("Cannot set {} on V4L2 device {}".format(name, device))
        while not stop.is_set():
            ok, image = camera.read()
            if not ok or image is None:
                raise RuntimeError("Cannot read a frame from V4L2 device {}".format(device))
            if not stop.is_set():
                yield encode_jpeg(cv2, image, options.quality)
    finally:
        camera.release()


def capture(options, frames, stop):
    while not stop.is_set():
        try:
            if options.source == "v4l2" and (options.retry_camera or getattr(options, "camera_source_id", None)):
                # A supported USB camera may appear after the initial boot-time scan.
                # Refresh its format and identity, but continue opening the configured
                # by-id path so device renumbering cannot redirect capture to another node.
                try:
                    detected = discover_sources()
                except (OSError, RuntimeError):
                    detected = []
                source_id = getattr(options, "camera_source_id", None)
                matching = ([entry for entry in detected if entry["id"] == source_id] if source_id else
                            [entry for entry in detected
                             if os.path.realpath(entry["device"]) == os.path.realpath(options.device)])
                if source_id and len(matching) != 1:
                    raise RuntimeError("The selected camera is unavailable. Refresh the source list.")
                if len(matching) == 1:
                    options.pixel_format = matching[0]["pixel_format"]
                    frames.identify(matching[0]["id"], SOURCE_KINDS[matching[0]["kind"]])
                    options.camera_source_id = matching[0]["id"]
            if options.source == "rtsp":
                source = wide_angle.capture_frames(options.wide_angle_host, options.quality, stop,
                                                   lambda message: _report_capture_error(frames, message))
            elif options.source == "v4l2":
                source = v4l2_frames(options, stop)
            else:
                source = realsense_frames(options, frames, stop)
            with contextlib.closing(source):
                for frame in source:
                    if isinstance(frame, tuple):
                        frames.publish(*frame)
                    else:
                        frames.publish(frame)
        except Exception as error:
            _report_capture_error(frames, str(error) or type(error).__name__)
        # A boot service can start before USB enumeration finishes. Keep HTTP available
        # and retry capture; Event.wait also lets source changes and shutdown stop promptly.
        if not options.retry_camera or stop.wait(5):
            return



if __package__:
    from .camera_sessions import CaptureController
else:
    from camera_sessions import CaptureController
