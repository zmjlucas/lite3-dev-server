"""Offline checks for boot service installation and delayed camera availability."""
import configparser
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from src import camera, server
from src.remote import install_service


@unittest.skipIf(os.name == "nt", "The system service installer runs on the Linux host")
class CameraServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        (self.home / "lite3-dev-server").mkdir()
        (self.home / "lite3-dev-server/server.py").write_text("# deployed server")
        self.calls = []
        self.installed = None

    def run_command(self, command, **kwargs):
        self.calls.append(command)
        actual = command[2:] if command[:2] == ["sudo", "-n"] else command
        if actual[0] == "install":
            self.installed = Path(actual[-2]).read_text()
            self.assertEqual(actual[-1], "/etc/systemd/system/lite3-dev-server.service")
        if actual[:2] == ["systemctl", "list-unit-files"]:
            self.assertEqual(actual[-1], "lite3-camera-server.service")
        return subprocess.CompletedProcess(command, 0, stdout="")

    def test_installs_and_enables_system_service_without_interrupting_viewers(self):
        with patch.object(install_service.subprocess, "run", side_effect=self.run_command), \
                patch.object(install_service.os, "getuid", return_value=1000):
            install_service.install_service(self.home, ["--source", "v4l2", "--device", "/dev/video4", "--port", "8081"])
        unit = configparser.ConfigParser(interpolation=None)
        unit.read_string(self.installed)
        self.assertEqual(unit["Service"]["User"], "1000")
        self.assertIn('"--retry-camera"', unit["Service"]["ExecStart"])
        self.assertIn('"--device" "/dev/video4" "--port" "8081"', unit["Service"]["ExecStart"])
        self.assertEqual(unit["Unit"]["Conflicts"], "lite3-camera-server.service")
        self.assertEqual(self.calls[-2:], [
            ["sudo", "-n", "systemctl", "daemon-reload"],
            ["sudo", "-n", "systemctl", "enable", "lite3-dev-server.service"]])
        self.assertFalse(any(word in command for command in self.calls
                             for word in ("start", "restart", "stop", "--now")))
        self.assertFalse(any("disable" in command for command in self.calls))

    def test_passive_capture_grants_only_the_requested_service_capability(self):
        for options, passive in (([], False), (['--dog-state-interface', 'eth0'], True),
                                 (['--dog-state-interface=eth0'], True),
                                 (['--dog-state-interface=eth0', '--simulate'], False),
                                 (['--dog-state-interface=eth0', '--control-mode', 'readonly'], False),
                                 (['--dog-state-interface=eth0', '--control-mode=disabled'], False)):
            with self.subTest(options=options), \
                    patch.object(install_service.subprocess, 'run', side_effect=self.run_command), \
                    patch.object(install_service.os, 'getuid', return_value=1000):
                install_service.install_service(self.home, options)
            unit = configparser.ConfigParser(interpolation=None)
            unit.read_string(self.installed)
            if passive:
                self.assertEqual(unit['Service'].get('AmbientCapabilities'), 'CAP_NET_RAW')
                self.assertEqual(unit['Service'].get('CapabilityBoundingSet'), 'CAP_NET_RAW')
                self.assertEqual(unit['Service'].get('NoNewPrivileges'), 'true')
            else:
                self.assertNotIn('AmbientCapabilities', unit['Service'])
            self.assertEqual(unit['Service']['User'], '1000')


class BootCaptureTests(unittest.TestCase):
    def test_retry_does_not_open_a_different_camera_at_the_old_device_node(self):
        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video8"])
        options.retry_camera = True
        options.camera_source_id = "arm"
        frames = camera.LatestFrame("v4l2", source_id="arm", kind="arm")
        opened = []

        class StopAfterRetry:
            def __init__(self):
                self.waits = 0

            def is_set(self):
                return False

            def wait(self, timeout):
                self.waits += 1
                return self.waits >= 2

        def disconnected(options, stop):
            opened.append(options.device)
            raise RuntimeError("Camera disconnected")
            yield b"unreachable"

        found = [
            [{"id": "arm", "device": "/dev/video8", "kind": "sxw", "pixel_format": "MJPG"}],
            [{"id": "replacement", "device": "/dev/video8", "kind": "sxw", "pixel_format": "MJPG"}],
        ]
        with patch.object(camera, "discover_sources", side_effect=found), \
                patch.object(camera, "v4l2_frames", disconnected):
            camera.capture(options, frames, StopAfterRetry())
        self.assertEqual(opened, ["/dev/video8"])
        self.assertEqual(frames.snapshot()[0]["status"], "error")

    def test_capture_retries_after_camera_becomes_available(self):
        # Without retry the first boot-time USB error leaves HTTP permanently unhealthy.
        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4"])
        options.retry_camera = True
        frames = camera.LatestFrame("v4l2")
        stop = threading.Event()
        attempts = []
        def delayed_camera(options, stop):
            attempts.append(True)
            if len(attempts) == 1:
                raise RuntimeError("Camera is still initializing")
            yield b"ready-frame"
            stop.set()
        with patch.object(camera, "v4l2_frames", delayed_camera):
            worker = threading.Thread(target=camera.capture, args=(options, frames, stop), daemon=True)
            worker.start()
            worker.join(7)
            stop.set()
            worker.join(1)
        self.assertEqual(frames.snapshot()[1], b"ready-frame")
        self.assertEqual(len(attempts), 2)
