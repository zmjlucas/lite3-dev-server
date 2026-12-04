"""Offline source discovery, capture lifecycles, and trusted HTTP access."""
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.camera import controller as camera, wide_angle
from lite3.server.camera.sessions import LatestFrame
from lite3.server import main as server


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
    def controller(self, sdk=False, wide=False, discover=sources):
        arguments = ["--depth", "--serial", "fixture-front"] if sdk else [
            "--source", "v4l2", "--device", "/dev/video4"]
        if wide:
            arguments.extend(["--wide-angle-host", MOTION_HOST])
        self.started = threading.Event()
        self.ready = {name: threading.Event() for name in ("realsense", "v4l2", "rtsp")}
        self.events = []
        def capture(options, frames, stop):
            self.events.append(("start", options.device, options.source,
                                options.depth, options.serial, getattr(options, "pixel_format", None),
                                getattr(options, "camera_source_id", None)))
            if options.source == "realsense" and frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(options.device.encode() if options.device else b"sdk")
            self.started.set()
            self.ready[options.source].set()
            stop.wait()
            self.events.append(("release", options.device))
        options = server.parse_args(arguments)
        if not wide:
            options.wide_angle_host = None
        probe = patch.object(wide_angle, "probe", return_value=None)
        probe.start()
        self.addCleanup(probe.stop)
        controller = camera.CaptureController(options, discover=discover,
                                              capture_fn=capture, stop_timeout=0.05)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(self.started.wait(1))
        return controller

    def test_selection_reuses_live_captures_until_shutdown(self):
        controller = self.controller(sdk=True, wide=True)
        for ready in self.ready.values():
            self.assertTrue(ready.wait(1))
        with patch.object(wide_angle, "probe"):
            entry = controller.catalog()["sources"][-1]
            self.assertEqual(entry, {"id": entry["id"], "label": "Lite3 wide-angle camera", "device": MOTION_HOST,
                                     "backend": "rtsp", "available": True, "error": None, "kind": "wide_angle"})
            self.assertRegex(entry["id"], r"^camera-[0-9a-f]{24}$")
            front = controller.frames
            saved = {"front": front}
            for camera_id, backend in ((entry["id"], "rtsp"), ("arm", "v4l2"), ("front", "realsense")):
                with self.subTest(backend=backend):
                    selected = controller.select(camera_id)
                    if camera_id != "front":
                        saved[camera_id] = controller.frames
                    else:
                        self.assertIs(controller.frames, front)
                    self.assertEqual(selected["selected"], camera_id)
                    self.assertEqual(controller.frames.snapshot()[0]["source"], backend)
                    for frames in saved.values():
                        self.assertEqual(frames.snapshot()[0]["status"], "live")
        self.assertCountEqual(self.events, [
            ("start", None, "realsense", True, "fixture-front", None, None),
            ("start", None, "rtsp", False, None, None, entry["id"]),
            ("start", "/dev/video8", "v4l2", False, None, "MJPG", "arm"),
        ])
        self.assertTrue(controller.shutdown())
        self.assertCountEqual([event for event in self.events if event[0] == "release"],
                              [("release", None), ("release", None), ("release", "/dev/video8")])
        for frames in saved.values():
            frames.publish(b"late")
            self.assertIsNone(frames.snapshot()[1])

    def test_unavailable_selection_keeps_current_capture_and_refresh_can_recover(self):
        detected = sources()
        detected[1].update(available=False, error="Camera is busy: realsense-viewer")
        controller = self.controller(discover=lambda: detected)
        old = controller.frames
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

    def test_source_selection_does_not_reuse_the_initial_realsense_serial(self):
        controller = self.controller(sdk=True)
        detected = sources()
        detected.append(dict(detected[0], id="second", device="/dev/video10",
                             usb_path="/sys/devices/fixture/usb2/2-10"))
        controller.discover = lambda: detected
        controller.select("second")
        controller.frames.wait_for_data(time.monotonic() + 1, "second")
        second = next(event for event in self.events if len(event) > 6 and event[6] == "second")
        self.assertIsNone(second[4])

    def test_first_frame_wait_wakes_when_identity_arrives_after_publication(self):
        frames = LatestFrame("realsense", kind="depth")
        frames.publish(b"preview", b"image", (b"\x01\x00", 1, 1, .001))
        self.assertTrue(callable(getattr(frames, "wait_for_data", None)))
        waiting = threading.Event()
        returned = []

        def wait_for_identity():
            with frames._changed:
                waiting.set()
                returned.append(frames.wait_for_data(time.monotonic() + 1, "front"))

        worker = threading.Thread(target=wait_for_identity)
        worker.start()
        self.assertTrue(waiting.wait(1))
        frames.identify("front", "depth")
        worker.join(1)
        self.assertFalse(worker.is_alive())
        health, kind, image, depth = returned[0]
        self.assertEqual((health["source_id"], kind, image), ("front", "depth", b"image"))
        self.assertEqual(depth, (b"\x01\x00", 1, 1, .001))


if __name__ == "__main__":
    unittest.main()
