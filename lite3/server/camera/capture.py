"""Camera capture adapters for RealSense, V4L2, and RTSP."""
import contextlib
import logging
import math
import time

from lite3.server.camera import wide_angle
from lite3.server.camera.sources import physical_port_matches as _physical_port_matches

LOG = logging.getLogger(__name__)


def _report_capture_error(frames, message):
    if frames.fail(message):
        LOG.error('%s', message)


def encode_jpeg(cv2, image, quality):
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return jpeg.tobytes()


def _realsense_physical_port(rs, device):
    try:
        return device.get_info(rs.camera_info.physical_port)
    except RuntimeError:
        return None


def realsense_serial_for_source(rs, usb_path, serial=None):
    """Map a Linux USB parent to its SDK serial; sysfs USB serials are not SDK IDs."""
    matches = []
    for device in rs.context().query_devices():
        if not _physical_port_matches(_realsense_physical_port(rs, device), usb_path):
            continue
        try:
            sdk_serial = device.get_info(rs.camera_info.serial_number)
        except RuntimeError:
            continue
        if sdk_serial and (serial is None or sdk_serial == serial):
            matches.append(sdk_serial)
    if len(matches) != 1:
        raise RuntimeError("Cannot uniquely match the selected USB camera to a RealSense SDK device. "
                           "Check the connection and any explicit --serial option.")
    return matches[0]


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
        LOG.warning("RealSense depth unavailable; using RGB only: %s", error)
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
        frames.observe_usb_port(physical_port, getattr(options, "camera_sources", []))
        next_discovery = 0.0
        while not stop.is_set():
            if frames.snapshot()[0]["source_id"] is None and time.monotonic() >= next_discovery:
                next_discovery = time.monotonic() + 2.0
                frames.observe_usb_port(physical_port)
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
                yield jpeg, color_jpeg, raw_depth, color.get_timestamp() if hasattr(color, "get_timestamp") else None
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
    requested_serial = getattr(options, "serial", None)
    while not stop.is_set():
        try:
            source_id = getattr(options, "camera_source_id", None) or frames.snapshot()[0]["source_id"]
            if options.source != "rtsp" and (source_id or (options.source == "v4l2" and options.retry_camera)):
                entry = frames.observe_usb_source(options.device, source_id)
                if entry is not None:
                    options.camera_source_id = entry["id"]
                    options.usb_path = entry["usb_path"]
                    if options.source == "v4l2":
                        options.device = entry["device"]
                        options.pixel_format = entry["pixel_format"]
                    else:
                        options.camera_sources = [entry]
                        options.serial = requested_serial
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
