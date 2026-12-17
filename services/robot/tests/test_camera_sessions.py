"""Capture-session startup and direct reads with controlled camera producers."""
import sys
import threading
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from lite3.server import main as server
from lite3.server.camera import controller as camera
from lite3.server.camera.capture import realsense_frames
from lite3.server.camera.sessions import LatestFrame

SOURCES = [
    {"id": "front", "label": "Front", "device": "/dev/video4", "kind": "d435i",
     "usb_path": "/sys/front", "pixel_format": "YUYV", "available": True, "error": None},
    {"id": "arm", "label": "Arm", "device": "/dev/video8", "kind": "sxw",
     "usb_path": "/sys/arm", "pixel_format": "MJPG", "available": True, "error": None},
]


class CameraSessionTests(unittest.TestCase):
    def test_realsense_capture_reports_identity_with_paired_depth(self):
        stopped = threading.Event()
        depth = SimpleNamespace(shape=(1, 2), astype=lambda *_args, **_kwargs: depth,
                                tobytes=lambda: b"\x01\x00\x02\x00")
        captured = SimpleNamespace(get_color_frame=lambda: SimpleNamespace(get_data=lambda: b"rgb"),
                                   get_depth_frame=lambda: SimpleNamespace(get_data=lambda: depth))
        device = SimpleNamespace(get_info=lambda key: {"port": "/sys/front/interface", "serial": "sdk-front"}[key],
                                 first_depth_sensor=lambda: SimpleNamespace(get_depth_scale=lambda: .001))
        pipeline = SimpleNamespace(start=lambda _config: SimpleNamespace(get_device=lambda: device),
                                   wait_for_frames=lambda _timeout: captured, stop=stopped.set)
        config = SimpleNamespace(enable_stream=lambda *_args: None)
        rs = SimpleNamespace(config=lambda: config, pipeline=lambda: pipeline,
                             camera_info=SimpleNamespace(physical_port="port", serial_number="serial"),
                             stream=SimpleNamespace(color="color", depth="depth"),
                             format=SimpleNamespace(bgr8="bgr8", z16="z16"),
                             align=lambda _stream: SimpleNamespace(process=lambda frames: frames))
        cv2 = SimpleNamespace(IMWRITE_JPEG_QUALITY=1,
                              imencode=lambda *_args: (True, SimpleNamespace(tobytes=lambda: b"jpeg")))
        np = SimpleNamespace(asanyarray=lambda value: value)
        frames = LatestFrame("realsense", discover=lambda: SOURCES[:1])
        options = server.parse_args([])
        options.camera_sources = []
        with patch.dict(sys.modules, {"pyrealsense2": rs, "numpy": np, "cv2": cv2}):
            with closing(realsense_frames(options, frames, threading.Event())) as source:
                preview, image, paired_depth, device_time = next(source)
                frames.publish(preview, image, paired_depth)
        self.assertTrue(stopped.is_set())
        health, kind, image, paired_depth = frames.frame_data()
        self.assertEqual((health["source_id"], kind, image), ("front", "depth", b"jpeg"))
        self.assertEqual(paired_depth, (b"\x01\x00\x02\x00", 2, 1, .001))

    def test_kind_read_reports_ambiguity_including_unavailable_sources(self):
        discovered = threading.Event()
        sources = SOURCES + [dict(SOURCES[1], id="other-arm", device="/dev/video9",
                                  usb_path="/sys/other-arm", available=False, error="Camera busy")]

        def discover():
            discovered.set()
            return sources

        def capture(options, frames, stop):
            frames.identify("front", "depth")
            frames.publish(b"depth")
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=discover, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(discovered.wait(.5))
        with self.assertRaisesRegex(ValueError, "Multiple"):
            controller.read_frame(kind="arm", timeout=.5)
