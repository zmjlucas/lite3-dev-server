"""Offline source discovery, capture lifecycles, and trusted HTTP access."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from lite3.server.camera import controller as camera, wide_angle
from lite3.server.camera.sessions import LatestFrame
from lite3.server.camera.sources import discover_sources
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


class UsbSourceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.nodes = self.root / "video4linux"
        self.nodes.mkdir()

    def attach(self, port, number, video, serial="", model=("0bda", "525a")):
        parent = self.root / port
        target = parent / "video4linux" / video
        target.mkdir(parents=True, exist_ok=True)
        for key, value in (("idVendor", model[0]), ("idProduct", model[1]), ("serial", serial),
                           ("busnum", "2"), ("devnum", str(number))):
            (parent / key).write_text(value)
        (self.nodes / video).symlink_to(target)

    def discover(self, camera_ports=()):
        return discover_sources(self.nodes, lambda _path: {"MJPG", "YUYV"},
                                self.root / "proc", camera_ports=camera_ports)

    def test_serial_tracks_the_camera_across_ports_and_device_numbers(self):
        self.attach("2-1", 3, "video4", serial="camera-a")
        first = self.discover(["arm=2-1"])[0]
        (self.nodes / "video4").unlink()
        self.attach("2-7.1", 9, "video8", serial="camera-a")
        moved = self.discover()[0]
        self.assertEqual((moved["id"], moved["usb_port"], moved["device"]),
                         (first["id"], "2-7.1", "/dev/video8"))
        self.attach("2-2", 10, "video4", serial="camera-a")
        ambiguous = self.discover()
        self.assertEqual(len(ambiguous), 2)
        for source in ambiguous:
            self.assertFalse(source["available"])
            self.assertIn("Multiple", source["error"])

    def test_only_a_compatible_replacement_on_an_assigned_port_keeps_the_id(self):
        self.attach("2-1", 3, "video4")
        options = server.parse_args(["--camera-port", "arm=2-1", "--camera-port", "depth=2-7.2"])
        before = self.discover()[0]
        assigned = self.discover(options.camera_port)[0]
        (self.nodes / "video4").unlink()
        self.attach("2-1", 7, "video4")
        self.assertNotEqual(self.discover()[0]["id"], before["id"])
        self.assertEqual(self.discover(options.camera_port)[0]["id"], assigned["id"])
        (self.nodes / "video4").unlink()
        self.attach("2-1", 8, "video8", model=("8086", "0b3a"))
        self.assertNotEqual(self.discover(options.camera_port)[0]["id"], assigned["id"])

    def test_server_rejects_conflicting_port_assignments(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            server.parse_args(["--camera-port", "arm=2-1", "--camera-port", "depth=2-1"])

    def test_unassigned_replacement_can_be_read_only_by_its_new_id(self):
        self.attach("2-1", 3, "video4")
        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4"])
        options.wide_angle_host = None

        def capture(config, frames, stop):
            frames.publish(config.device.encode())
            stop.wait()

        controller = camera.CaptureController(options, discover=self.discover, capture_fn=capture)
        self.addCleanup(controller.shutdown)
        controller.start()
        old_id = controller.read_frame(kind="arm", timeout=.5)[0]["source_id"]
        viewer = controller.frames
        viewer.fail("Disconnected")
        (self.nodes / "video4").unlink()
        self.attach("2-1", 7, "video12")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            controller.read_frame(source_id=old_id, timeout=.5)
        current = controller.catalog()["sources"][0]
        self.assertNotEqual(current["id"], old_id)
        self.assertEqual(controller.read_frame(source_id=current["id"], timeout=.5)[2], b"/dev/video12")
        self.assertIs(controller.frames, viewer)

    def test_recovery_uses_the_new_device_and_keeps_the_other_viewer(self):
        self.attach("2-1", 3, "video4")
        self.attach("2-7", 4, "video8", serial="front", model=("8086", "0b3a"))
        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4",
                                     "--camera-port", "arm=2-1"])
        options.wide_angle_host = None
        starts = []

        def capture(config, frames, stop):
            starts.append(config.device)
            frames.publish(config.device.encode())
            stop.wait()

        with patch.object(camera, "discover_sources", side_effect=self.discover):
            controller = camera.CaptureController(options, capture_fn=capture)
            self.addCleanup(controller.shutdown)
            controller.start()
            first = controller.read_frame(kind="arm", timeout=.5)
            arm_id = first[0]["source_id"]
            self.assertEqual(first[2], b"/dev/video4")
            arm, front = controller.catalog()["sources"]
            self.assertEqual((arm["id"], arm["usb_port"]), (arm_id, "2-1"))
            controller.select(front["id"])
            viewer = controller.frames
            self.assertEqual(controller.read_frame(source_id=front["id"], timeout=.5)[2], b"/dev/video8")

            controller.frames_for(arm_id).fail("Disconnected")
            (self.nodes / "video4").unlink()
            self.attach("2-1", 7, "video12")
            recovered = controller.read_frame(source_id=arm_id, timeout=.5)
            self.assertEqual((recovered[0]["source_id"], recovered[2]), (arm_id, b"/dev/video12"))
            self.assertEqual(controller.read_frame(kind="arm", timeout=.5)[2], b"/dev/video12")
            self.assertIs(controller.frames, viewer)
            self.assertEqual(viewer.snapshot()[1], b"/dev/video8")
            self.assertEqual(controller.catalog()["selected"], front["id"])
            self.assertEqual(starts, ["/dev/video4", "/dev/video8", "/dev/video12"])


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
