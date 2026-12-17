"""Offline source discovery, capture lifecycles, and trusted HTTP access."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lite3.server import main as server
from lite3.server.camera import controller as camera
from lite3.server.camera.sources import discover_sources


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
