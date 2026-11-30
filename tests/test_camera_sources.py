"""Offline source discovery, capture lifecycles, and trusted HTTP access."""
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src import camera, camera_sources, server, wide_angle
from src.http_server import CameraRequestHandler
from src.application import ControlApplication
from src.control import ControlService
from fixtures.http_connection import MemoryConnection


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


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sysfs = self.root / "video4linux"
        self.sysfs.mkdir()
        self.proc = self.root / "proc"
        self.proc.mkdir()

    def node(self, number, vendor="8086", product="0b3a", name="Intel RealSense D435I"):
        usb = self.root / ("usb-" + str(number))
        usb.mkdir()
        for key, value in (("idVendor", vendor), ("idProduct", product), ("product", name),
                           ("serial", "fixture-usb")):
            (usb / key).write_text(value)
        node = usb / "interface" / "video4linux" / ("video" + str(number))
        node.mkdir(parents=True)
        (node / "index").write_text("0")
        (node / "name").write_text(name)
        (usb / "interface" / "interface").write_text(name + " RGB")
        try:
            (self.sysfs / node.name).symlink_to(node, target_is_directory=True)
        except OSError as error:
            if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows account lacks the symlink privilege needed for a sysfs fixture")
            raise

    def test_discovery_filters_unsupported_formats_and_hardware_and_sorts_numerically(self):
        self.node(10, "0bda", "525a", "SXW USB Camera")
        self.node(4)
        self.node(5)
        self.node(6)
        self.node(7, "1234", "5678", "Unrelated camera")
        formats = {"/dev/video4": {"YUYV"}, "/dev/video5": set(),
                   "/dev/video6": {"Z16 ", "Y8  "}, "/dev/video7": {"YUYV"},
                   "/dev/video10": {"MJPG", "YUYV"}}
        found = camera_sources.discover_sources(self.sysfs, probe=lambda device: formats[device], proc_root=self.proc)
        self.assertEqual([entry["device"] for entry in found], ["/dev/video4", "/dev/video10"])
        self.assertEqual([entry["pixel_format"] for entry in found], ["YUYV", "MJPG"])
        self.assertIn("D435i RGB", found[0]["label"])
        self.assertIn("SXW USB Camera", found[1]["label"])
        self.assertNotEqual(found[0]["id"], found[1]["id"])
        self.assertEqual(found[0].get("usb_path"), str((self.root / "usb-4").resolve()))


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

    def test_unidentified_initial_realsense_is_reused_after_identification(self):
        identify = threading.Event()
        started = threading.Event()
        starts = []

        def capture(options, frames, stop):
            starts.append(options.source)
            frames.publish(b"front")
            started.set()
            identify.wait(2)
            frames.identify("front", "depth")
            stop.wait()

        controller = camera.CaptureController(server.parse_args(["--serial", "fixture-front"]),
                                              discover=sources, capture_fn=capture)
        self.addCleanup(controller.shutdown)
        self.addCleanup(identify.set)
        controller.start()
        self.assertTrue(started.wait(1))
        controller.activate("front")
        self.assertEqual(controller.frames_for("front").snapshot()[0]["status"], "starting")
        self.assertEqual(starts, ["realsense"])
        identify.set()
        deadline = threading.Event()
        for _ in range(100):
            if controller.frames_for("front").snapshot()[1] == b"front":
                break
            deadline.wait(.01)
        self.assertEqual(controller.frames_for("front").snapshot()[1], b"front")
        controller.activate("front")
        self.assertEqual(starts, ["realsense"])

    def test_renumbered_source_releases_old_capture_before_opening_same_usb_port(self):
        detected = sources()
        events = []

        def capture(options, frames, stop):
            events.append(("start", options.device))
            frames.publish(options.device.encode())
            stop.wait()
            events.append(("release", options.device))

        controller = camera.CaptureController(
            server.parse_args(["--source", "v4l2", "--device", "/dev/video4"]),
            discover=lambda: detected, capture_fn=capture)
        self.addCleanup(controller.shutdown)
        controller.start()
        controller.activate("arm")
        old = controller.frames_for("arm")
        old.fail("Camera disconnected")
        detected[1] = dict(detected[1], id="arm-renumbered", device="/dev/video9")
        controller.activate("arm-renumbered")
        self.assertLess(events.index(("release", "/dev/video8")),
                        events.index(("start", "/dev/video9")))
        self.assertIsNone(old.snapshot()[1])

    def test_blocked_restart_does_not_block_other_capture_or_duplicate_device(self):
        stopped = threading.Event()
        release = threading.Event()
        starts = []
        errors = []

        def capture(options, frames, stop):
            starts.append(options.device)
            frames.publish(options.device.encode())
            stop.wait()
            if options.device == "/dev/video4":
                stopped.set()
                release.wait(2)

        controller = camera.CaptureController(
            server.parse_args(["--source", "v4l2", "--device", "/dev/video4"]),
            discover=sources, capture_fn=capture, stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        self.addCleanup(release.set)
        controller.start()
        controller.frames.fail("Camera disconnected")

        def restart():
            try:
                controller.activate("front")
            except RuntimeError as error:
                errors.append(str(error))

        worker = threading.Thread(target=restart, daemon=True)
        worker.start()
        self.assertTrue(stopped.wait(1))
        controller.activate("arm")
        self.assertEqual(controller.frames_for("arm").snapshot()[1], b"/dev/video8")
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertTrue(errors)
        self.assertEqual(starts.count("/dev/video4"), 1)
        self.assertFalse(controller.shutdown())
        release.set()
        self.assertTrue(controller.shutdown())

    def test_named_restart_does_not_overwrite_new_viewer_selection(self):
        stopping = threading.Event()
        release = threading.Event()
        restarts = []

        def capture(options, frames, stop):
            frames.publish(options.device.encode())
            stop.wait()
            if options.device == "/dev/video4" and not restarts:
                restarts.append(True)
                stopping.set()
                release.wait(2)

        controller = camera.CaptureController(
            server.parse_args(["--source", "v4l2", "--device", "/dev/video4"]),
            discover=sources, capture_fn=capture, stop_timeout=2)
        self.addCleanup(controller.shutdown)
        self.addCleanup(release.set)
        controller.start()
        controller.frames.fail("Camera disconnected")
        worker = threading.Thread(target=lambda: controller.activate("front"), daemon=True)
        worker.start()
        self.assertTrue(stopping.wait(1))
        controller.select("arm")
        release.set()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(controller.catalog()["selected"], "arm")


class SourceHTTPTests(unittest.TestCase):
    def setUp(self):
        control = ControlService(mode="disabled")
        self.addCleanup(control.close)
        self.application = ControlApplication(control)
        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4"])
        self.controller = camera.CaptureController(options, discover=sources,
                                                   capture_fn=lambda options, frames, stop: stop.wait())
        self.addCleanup(self.controller.shutdown)
        self.controller.start()

    def test_stream_keeps_original_camera_identity_when_another_viewer_switches(self):
        old = self.controller.frames
        old.publish(b"old-camera-jpeg")
        old.wait_for_frame = lambda sequence, generation: (None, sequence)
        connection = MemoryConnection(("GET /stream.mjpg HTTP/1.1\r\nHost: localhost\r\n"
                                       "\r\n").encode())
        replacement = camera.LatestFrame("v4l2")
        replacement.publish(b"different-camera-jpeg")
        replacements = iter([(b"different-camera-jpeg", 2), (None, 2)])
        replacement.wait_for_frame = lambda sequence, generation: next(replacements, (None, sequence))
        from src.lite3_dev_server._build_info import UNKNOWN_BUILD
        http_server = SimpleNamespace(frames=old, controller=self.controller, application=self.application,
                                      build_info=UNKNOWN_BUILD)
        original_send = connection.sendall
        def send(data):
            original_send(data)
            if b"old-camera-jpeg" in data:
                http_server.frames = replacement
        connection.sendall = send
        CameraRequestHandler(connection, ("127.0.0.1", 12345), http_server)
        response = bytes(connection.output)
        self.assertIn(b"X-Camera-Source-Id: front\r\n", response)
        self.assertNotIn(b"different-camera-jpeg", response)
        self.assertIn(b"old-camera-jpeg", response)


if __name__ == "__main__":
    unittest.main()
