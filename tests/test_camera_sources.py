"""Offline source discovery, capture lifecycles, and trusted HTTP access."""
import threading
import unittest
from unittest.mock import patch

from src import camera, server, wide_angle


MOTION_HOST = "192.168.1.120"


def sources():
    return [
        {"id": "front", "label": "/dev/video4 — D435i RGB", "device": "/dev/video4",
         "backend": "v4l2", "kind": "d435i", "serial": "fixture-usb-not-sdk",
         "usb_path": "/sys/devices/fixture/usb2/2-7", "pixel_format": "YUYV", "available": True, "error": None},
        {"id": "arm", "label": "/dev/video8 — Arm camera (SXW USB Camera)", "device": "/dev/video8",
         "backend": "v4l2", "kind": "sxw", "serial": "",
         "usb_path": "/sys/devices/fixture/usb2/2-9", "pixel_format": "MJPG", "available": True, "error": None},
    ]


class CaptureControllerTests(unittest.TestCase):
    def controller(self, sdk=False, wide=False):
        arguments = ["--depth", "--serial", "fixture-front"] if sdk else [
            "--source", "v4l2", "--device", "/dev/video4"]
        if wide:
            arguments.extend(["--wide-angle-host", MOTION_HOST])
        self.started = threading.Event()
        self.events = []
        def capture(options, frames, stop):
            self.events.append(("start", options.device, options.source,
                                options.depth, options.serial, getattr(options, "pixel_format", None)))
            if options.source == "realsense" and frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(options.device.encode() if options.device else b"sdk")
            self.started.set()
            stop.wait()
            self.events.append(("release", options.device))
        controller = camera.CaptureController(server.parse_args(arguments), discover=sources,
                                              capture_fn=capture, stop_timeout=0.05)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(self.started.wait(1))
        return controller

    def test_selection_reuses_live_captures_until_shutdown(self):
        controller = self.controller(sdk=True, wide=True)
        with patch.object(wide_angle, "probe") as probe:
            entry = controller.catalog()["sources"][-1]
            self.assertEqual(entry, {"id": entry["id"], "label": "Lite3 wide-angle camera", "device": MOTION_HOST,
                                     "backend": "rtsp", "available": True, "error": None, "kind": "wide_angle"})
            self.assertRegex(entry["id"], r"^camera-[0-9a-f]{24}$")
            front = controller.frames
            saved = {"front": front}
            for camera_id, backend in ((entry["id"], "rtsp"), ("arm", "v4l2"), ("front", "realsense")):
                with self.subTest(backend=backend):
                    self.started.clear()
                    selected = controller.select(camera_id)
                    if camera_id != "front":
                        self.assertTrue(self.started.wait(1))
                        saved[camera_id] = controller.frames
                    else:
                        self.assertIs(controller.frames, front)
                    self.assertEqual(selected["selected"], camera_id)
                    self.assertEqual(controller.frames.snapshot()[0]["source"], backend)
                    for frames in saved.values():
                        self.assertEqual(frames.snapshot()[0]["status"], "live")
            self.assertEqual(probe.call_count, 4)
        self.assertEqual(self.events, [
            ("start", None, "realsense", True, "fixture-front", None),
            ("start", None, "rtsp", False, None, None),
            ("start", "/dev/video8", "v4l2", False, None, "MJPG"),
        ])
        self.assertTrue(controller.shutdown())
        self.assertCountEqual([event for event in self.events if event[0] == "release"],
                              [("release", None), ("release", None), ("release", "/dev/video8")])
        for frames in saved.values():
            frames.publish(b"late")
            self.assertIsNone(frames.snapshot()[1])

    def test_unavailable_selection_keeps_current_capture_and_refresh_can_recover(self):
        controller = self.controller()
        old = controller.frames
        detected = sources()
        detected[1].update(available=False, error="Camera is busy: realsense-viewer")
        controller.discover = lambda: detected
        catalog = controller.catalog()
        self.assertFalse(catalog["sources"][1]["available"])
        self.assertIn("realsense-viewer", catalog["sources"][1]["error"])
        with self.assertRaisesRegex(RuntimeError, "realsense-viewer"):
            controller.select("arm")
        self.assertIs(controller.frames, old)
        self.assertEqual(old.snapshot()[0]["status"], "live")
        self.assertEqual(len(self.events), 1)
        detected[1].update(available=True, error=None)
        self.assertEqual(controller.select("arm")["selected"], "arm")


if __name__ == "__main__":
    unittest.main()
