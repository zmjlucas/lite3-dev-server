"""Capture-session startup and direct reads with controlled camera producers."""
from contextlib import closing
import threading
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from lite3.server.camera import controller as camera, wide_angle
from lite3.server.camera.sessions import LatestFrame
from lite3.server.camera.capture import capture as run_capture, realsense_frames
from lite3.server import main as server


SOURCES = [
    {"id": "front", "label": "Front", "device": "/dev/video4", "kind": "d435i",
     "usb_path": "/sys/front", "pixel_format": "YUYV", "available": True, "error": None},
    {"id": "arm", "label": "Arm", "device": "/dev/video8", "kind": "sxw",
     "usb_path": "/sys/arm", "pixel_format": "MJPG", "available": True, "error": None},
]


class CameraSessionTests(unittest.TestCase):
    def test_producer_opens_the_current_usb_location_for_each_backend(self):
        for backend, entry in (("v4l2", SOURCES[1]), ("realsense", SOURCES[0])):
            with self.subTest(backend=backend):
                moved = dict(entry, device="/dev/video17", usb_path="/sys/new")
                frames = LatestFrame(backend, source_id=entry["id"], discover=lambda: [moved])
                options = server.parse_args([])
                options.source = backend
                options.camera_source_id = entry["id"]
                options.device = entry["device"] if backend == "v4l2" else None
                options.usb_path = entry["usb_path"]
                options.camera_sources = [entry]
                opened = []

                def read(settings, *_args):
                    opened.append((settings.device, settings.usb_path))
                    yield b"image"

                with patch("lite3.server.camera.capture." + backend + "_frames", read):
                    run_capture(options, frames, threading.Event())
                self.assertEqual(opened, [(moved["device"] if backend == "v4l2" else None, moved["usb_path"])])
                self.assertEqual(frames.snapshot()[1], b"image")

    def test_duplicate_source_id_cannot_restart_or_displace_a_live_sibling(self):
        armed = threading.Event()
        detected = list(SOURCES)

        def capture(options, frames, stop):
            if frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(frames.source_id.encode())
            if frames.source_id == "arm":
                armed.set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: list(detected), capture_fn=capture)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(armed.wait(.5))
        controller.frames_for("arm").fail("USB disconnected")
        detected.append(dict(SOURCES[1], device="/dev/video10", usb_path="/sys/other"))
        with self.assertRaisesRegex(ValueError, "Multiple"):
            controller.read_frame(source_id="arm", timeout=.5)
        with self.assertRaisesRegex(ValueError, "Multiple"):
            controller.select("arm")
        self.assertEqual(controller.frames.snapshot()[1], b"front")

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
                preview, image, paired_depth = next(source)
                frames.publish(preview, image, paired_depth)
        self.assertTrue(stopped.is_set())
        health, kind, image, paired_depth = frames.frame_data()
        self.assertEqual((health["source_id"], kind, image), ("front", "depth", b"jpeg"))
        self.assertEqual(paired_depth, (b"\x01\x00\x02\x00", 2, 1, .001))

    def test_capture_identity_uses_the_observed_physical_port(self):
        ready = threading.Event()
        failures = []

        def capture(options, frames, stop):
            try:
                frames.observe_usb_port("/sys/front/interface")
                frames.publish(b"front")
            except Exception as error:
                failures.append(error)
            finally:
                ready.set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES[:1], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(ready.wait(.5))
        self.assertEqual(failures, [])
        health, kind, image, _ = controller.read_frame(source_id="front", timeout=.5)
        self.assertEqual((health["source_id"], kind, image), ("front", "depth", b"front"))

    def test_prewarms_usb_cameras_while_wide_angle_probe_is_blocked(self):
        ready = {name: threading.Event() for name in ("depth", "arm", "wide_angle")}
        probe_started = threading.Event()
        release_probe = threading.Event()

        def capture(options, frames, stop):
            kind = {"realsense": "depth", "v4l2": "arm", "rtsp": "wide_angle"}[options.source]
            if kind == "depth" and frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(kind.encode())
            ready[kind].set()
            stop.wait()

        def probe(_host):
            probe_started.set()
            release_probe.wait(1)

        options = server.parse_args([])
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        try:
            with patch.object(wide_angle, "probe", side_effect=probe):
                controller.start()
                self.assertTrue(ready["depth"].wait(.5))
                self.assertTrue(probe_started.wait(.5))
                self.assertTrue(ready["arm"].wait(.5))
                self.assertFalse(ready["wide_angle"].is_set())
                release_probe.set()
                self.assertTrue(ready["wide_angle"].wait(.5))
                self.assertEqual(controller.frames.snapshot()[0]["source_id"], "front")
        finally:
            release_probe.set()
            controller.shutdown()

    def test_delayed_discovery_does_not_hold_startup_or_launch_after_shutdown(self):
        entered = threading.Event()
        release = threading.Event()
        returned = threading.Event()
        started = []

        def discover():
            entered.set()
            release.wait(1)
            return SOURCES

        def capture(options, frames, stop):
            started.append(options.source)
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=discover, capture_fn=capture,
                                              stop_timeout=.03)
        starter = threading.Thread(target=lambda: (controller.start(), returned.set()))
        starter.start()
        try:
            self.assertTrue(entered.wait(.5))
            self.assertTrue(returned.wait(.1))
            controller.shutdown()
            count = len(started)
            release.set()
            starter.join(1)
            controller.shutdown()
            self.assertEqual(len(started), count)
        finally:
            release.set()
            starter.join(1)
            controller.shutdown()

    def test_concurrent_reads_reuse_one_capture_and_keep_the_viewer(self):
        ready = {"depth": threading.Event(), "arm": threading.Event()}
        starts = []

        def capture(options, frames, stop):
            kind = "depth" if options.source == "realsense" else "arm"
            starts.append(kind)
            if kind == "depth" and frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(kind.encode())
            ready[kind].set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(ready["depth"].wait(.5))
        self.assertTrue(ready["arm"].wait(.5))
        self.assertTrue(callable(getattr(controller, "read_frame", None)))
        gate = threading.Barrier(3)
        results = []

        def read():
            gate.wait()
            results.append(controller.read_frame(kind="arm", timeout=1))

        workers = [threading.Thread(target=read) for _ in range(2)]
        for worker in workers:
            worker.start()
        gate.wait()
        for worker in workers:
            worker.join(1)
            self.assertFalse(worker.is_alive())
        self.assertEqual([result[2] for result in results], [b"arm", b"arm"])
        self.assertEqual(starts.count("arm"), 1)
        self.assertEqual(controller.frames.snapshot()[0]["source_id"], "front")

    def test_named_read_keeps_default_capture_when_sources_share_a_usb_device(self):
        ready = threading.Event()
        sources = [SOURCES[0], dict(SOURCES[0], id="second", device="/dev/video5")]

        def capture(options, frames, stop):
            frames.publish((frames.source_id or "unknown").encode())
            ready.set()
            stop.wait()

        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: sources, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(ready.wait(.5))
        self.assertEqual(controller.frames.snapshot()[0]["source_id"], "front")
        with self.assertRaisesRegex(RuntimeError, "shares"):
            controller.read_frame(source_id="second", timeout=.5)
        health, frame, _ = controller.frames.snapshot()
        self.assertEqual((health["source_id"], frame), ("front", b"front"))

    def test_named_read_keeps_another_clients_shared_usb_capture(self):
        ready = {name: threading.Event() for name in ('front', 'arm')}
        sources = SOURCES + [dict(SOURCES[1], id='sibling', kind='d435i', device='/dev/video9')]

        def capture(options, frames, stop):
            if frames.source_id is None:
                frames.identify('front', 'depth')
            frames.publish(frames.source_id.encode())
            if frames.source_id in ready:
                ready[frames.source_id].set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: sources, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(ready['front'].wait(.5))
        self.assertTrue(ready['arm'].wait(.5))
        with self.assertRaisesRegex(RuntimeError, 'shares'):
            controller.read_frame(source_id='sibling', timeout=.5)
        health, frame, _ = controller.frames_for('arm').snapshot()
        self.assertEqual((health['status'], frame), ('live', b'arm'))
        self.assertEqual(controller.frames.snapshot()[0]['source_id'], 'front')

    def test_unidentified_failed_default_can_recover_after_discovery(self):
        failed = threading.Event()
        sources = []
        starts = []

        def capture(options, frames, stop):
            starts.append(frames.source_id)
            if len(starts) == 1:
                frames.fail('Camera not connected')
                failed.set()
                return
            frames.publish(b'recovered')
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: list(sources), capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(failed.wait(.5))
        sources.append(SOURCES[0])
        controller.catalog()
        try:
            health, _, image, _ = controller.read_frame(source_id='front', timeout=.5)
        except RuntimeError as error:
            self.fail('A recovered source could not start: {}'.format(error))
        self.assertEqual((health['source_id'], image), ('front', b'recovered'))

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
        self.assertTrue(callable(getattr(controller, "read_frame", None)))
        with self.assertRaisesRegex(ValueError, "Multiple"):
            controller.read_frame(kind="arm", timeout=.5)

    def test_source_read_waits_for_initial_identity_then_starts_the_requested_camera(self):
        initial_started = threading.Event()
        identify_initial = threading.Event()
        starts = []
        sources = SOURCES[:1] + [dict(SOURCES[0], id="second", device="/dev/video5", usb_path="/sys/second")]

        def capture(options, frames, stop):
            starts.append(frames.source_id or "initial")
            if frames.source_id is None:
                initial_started.set()
                identify_initial.wait(1)
                frames.identify("front", "depth")
            frames.publish((frames.source_id or "unknown").encode())
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: sources, capture_fn=capture,
                                              stop_timeout=.2)
        results = []
        controller.start()
        self.assertTrue(initial_started.wait(.5))
        try:
            self.assertTrue(callable(getattr(controller, "read_frame", None)))
            worker = threading.Thread(target=lambda: results.append(
                controller.read_frame(source_id="second", timeout=1)))
            worker.start()
            identify_initial.set()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results[0][0]["source_id"], "second")
            self.assertEqual(results[0][2], b"second")
            self.assertEqual(starts, ["initial", "second"])
        finally:
            identify_initial.set()
            controller.shutdown()

    def test_restart_respects_the_read_deadline_when_the_old_capture_cannot_stop(self):
        arm_ready = threading.Event()
        release_arm = threading.Event()
        read_done = threading.Event()
        errors = []

        def capture(options, frames, stop):
            if options.source == "v4l2":
                frames.publish(b"arm")
                arm_ready.set()
                release_arm.wait(1)
            else:
                frames.identify("front", "depth")
                frames.publish(b"depth")
                stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=1)
        controller.start()
        self.assertTrue(arm_ready.wait(.5))
        controller.frames_for("arm").fail("Camera disconnected")

        def read():
            try:
                controller.read_frame(kind="arm", timeout=.03)
            except Exception as error:
                errors.append(error)
            finally:
                read_done.set()

        worker = threading.Thread(target=read)
        worker.start()
        try:
            self.assertTrue(read_done.wait(.2))
            self.assertIsInstance(errors[0], TimeoutError)
        finally:
            release_arm.set()
            worker.join(1)
            controller.shutdown()

    def test_v4l2_configuration_reports_depth_unavailable(self):
        started = threading.Event()

        def capture(options, frames, stop):
            frames.identify("front", "depth")
            frames.publish(b"rgb")
            started.set()
            stop.wait()

        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video4"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES[:1], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(started.wait(.5))
        with self.assertRaisesRegex(RuntimeError, "Depth data requires"):
            controller.read_frame(kind="depth", timeout=.5)

    def test_first_frame_timeout_preserves_starting_health(self):
        arm_started = threading.Event()

        def capture(options, frames, stop):
            if options.source == "v4l2":
                arm_started.set()
            else:
                frames.identify("front", "depth")
                frames.publish(b"depth")
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(arm_started.wait(.5))
        health, _, image, _ = controller.read_frame(source_id="arm", timeout=.03)
        self.assertIsNone(image)
        self.assertEqual(health["status"], "starting")
        self.assertIn("Timed out", health["error"])

    def test_known_source_read_does_not_wait_for_blocked_discovery(self):
        discovery_started = threading.Event()
        release_discovery = threading.Event()
        frame_ready = threading.Event()

        def discover():
            discovery_started.set()
            release_discovery.wait(1)
            return SOURCES

        def capture(options, frames, stop):
            frames.identify("front", "depth")
            frames.publish(b"front")
            frame_ready.set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=discover, capture_fn=capture,
                                              stop_timeout=.2)
        controller.start()
        try:
            self.assertTrue(discovery_started.wait(.5))
            self.assertTrue(frame_ready.wait(.5))
            data = controller.read_frame(source_id="front", timeout=.05)
            self.assertEqual((data[0]["source_id"], data[2]), ("front", b"front"))
        finally:
            release_discovery.set()
            controller.shutdown()

    def test_discovered_realsense_serial_does_not_hide_kind_ambiguity(self):
        frame_ready = threading.Event()
        sources = SOURCES[:1] + [dict(SOURCES[0], id="second", device="/dev/video5", usb_path="/sys/second")]

        def capture(options, frames, stop):
            options.serial = "serial-learned-from-camera"
            frames.identify("front", "depth")
            frames.publish(b"front")
            frame_ready.set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: sources, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(frame_ready.wait(.5))
        with self.assertRaisesRegex(ValueError, "Multiple"):
            controller.read_frame(kind="depth", timeout=.5)

    def test_direct_read_retries_a_wide_camera_that_was_unavailable_at_startup(self):
        probed = threading.Event()
        online = threading.Event()

        def probe(_host):
            probed.set()
            if not online.is_set():
                raise RuntimeError("Wide camera unavailable")

        def capture(options, frames, stop):
            if options.source == "realsense":
                frames.identify("front", "depth")
            frames.publish(b"wide" if options.source == "rtsp" else b"usb")
            stop.wait()

        options = server.parse_args([])
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        try:
            with patch.object(wide_angle, "probe", side_effect=probe):
                controller.start()
                self.assertTrue(probed.wait(.5))
                with self.assertRaisesRegex(RuntimeError, "unavailable"):
                    controller.read_frame(kind="wide_angle", timeout=.5)
                online.set()
                health, kind, image, _ = controller.read_frame(kind="wide_angle", timeout=.5)
                self.assertEqual((health["status"], kind, image), ("live", "wide_angle", b"wide"))
        finally:
            controller.shutdown()

    def test_direct_read_refreshes_a_usb_camera_connected_after_startup(self):
        discovered = threading.Event()
        attached = threading.Event()

        def discover():
            discovered.set()
            return SOURCES if attached.is_set() else SOURCES[:1]

        def capture(options, frames, stop):
            if options.source == "realsense":
                frames.identify("front", "depth")
            frames.publish(b"arm" if options.source == "v4l2" else b"depth")
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=discover, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(discovered.wait(.5))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            controller.read_frame(kind="arm", timeout=.5)
        attached.set()
        health, kind, image, _ = controller.read_frame(kind="arm", timeout=.5)
        self.assertEqual((health["status"], kind, image), ("live", "arm", b"arm"))

    def test_source_read_never_returns_an_unidentified_live_image(self):
        published = threading.Event()

        def capture(options, frames, stop):
            frames.publish(b"unidentified")
            published.set()
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES[:1], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(published.wait(.5))
        health, _, image, depth = controller.read_frame(source_id="front", timeout=.03)
        self.assertIsNone(image)
        self.assertIsNone(depth)
        self.assertEqual(health["status"], "starting")
        self.assertIn("Timed out", health["error"])

    def test_immediate_capture_failure_is_reported_without_restarting_in_a_loop(self):
        failed = threading.Event()
        attempts = []

        def capture(options, frames, stop):
            if options.source == "v4l2":
                attempts.append(options.device)
                frames.fail("Camera driver is missing")
                failed.set()
                return
            frames.identify("front", "depth")
            frames.publish(b"depth")
            stop.wait()

        options = server.parse_args([])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(failed.wait(.5))
        health, _, image, _ = controller.read_frame(kind="arm", timeout=.1)
        self.assertIsNone(image)
        self.assertEqual(health["error"], "Camera driver is missing")
        self.assertLessEqual(len(attempts), 2)

    def test_configured_kind_uses_the_replacement_capture_after_restart(self):
        first_ready = threading.Event()
        starts = []

        def capture(options, frames, stop):
            starts.append(options.source)
            if frames.source_id is None:
                frames.identify("front", "depth")
            frames.publish(b"first" if len(starts) == 1 else b"replacement")
            first_ready.set()
            stop.wait()

        options = server.parse_args(["--serial", "sdk-front"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES[:1], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(first_ready.wait(.5))
        controller.frames.fail("Camera disconnected")
        self.assertEqual(controller.read_frame(source_id="front", timeout=.5)[2], b"replacement")
        self.assertEqual(controller.read_frame(kind="depth", timeout=.5)[2], b"replacement")

    def test_unidentified_configured_camera_keeps_its_viewer_and_retry_for_another_source(self):
        initial_failed = threading.Event()
        initial_stop = []

        def capture(options, frames, stop):
            if frames.source_id is None:
                initial_stop.append(stop)
                frames.fail("Configured camera is unavailable")
                initial_failed.set()
                stop.wait()
            else:
                frames.publish(b"second")
                stop.wait()

        second = dict(SOURCES[0], id="second", device="/dev/video5", usb_path="/sys/second",
                      serial="usb-serial-unrelated-to-sdk")
        options = server.parse_args(["--serial", "sdk-front", "--retry-camera"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: [second], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(initial_failed.wait(.5))
        viewer = controller.frames
        device = Mock()
        device.get_info.side_effect = lambda info: {"port": "/sys/second/interface", "serial": "sdk-second"}[info]
        rs = SimpleNamespace(camera_info=SimpleNamespace(physical_port="port", serial_number="serial"),
                             context=lambda: SimpleNamespace(query_devices=lambda: [device]))
        with patch.dict(sys.modules, {"pyrealsense2": rs}):
            self.assertEqual(controller.read_frame(source_id="second", timeout=.5)[2], b"second")
        self.assertIs(controller.frames, viewer)
        self.assertFalse(initial_stop[0].is_set())

    def test_another_source_can_start_while_the_configured_camera_is_still_starting(self):
        initial_started = threading.Event()

        def capture(options, frames, stop):
            if frames.source_id is None:
                initial_started.set()
            else:
                frames.publish(b"second")
            stop.wait()

        second = dict(SOURCES[0], id="second", device="/dev/video5", usb_path="/sys/second")
        options = server.parse_args(["--serial", "sdk-front"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: [second], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(initial_started.wait(.5))
        viewer = controller.frames
        with patch.object(controller, "_resolve_source_serial", return_value="sdk-second"):
            self.assertEqual(controller.read_frame(source_id="second", timeout=.1)[2], b"second")
        self.assertIs(controller.frames, viewer)

    def test_initial_camera_recovery_during_identity_lookup_reuses_its_capture(self):
        initial_failed = threading.Event()
        lookup_started = threading.Event()
        release_lookup = threading.Event()
        starts = []
        results = []

        def capture(options, frames, stop):
            starts.append(frames)
            frames.fail("Camera is retrying")
            initial_failed.set()
            stop.wait()

        def resolve(entry, deadline):
            lookup_started.set()
            release_lookup.wait(.5)
            return "sdk-front"

        options = server.parse_args(["--serial", "sdk-front", "--retry-camera"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES[:1], capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(initial_failed.wait(.5))
        with patch.object(controller, "_resolve_source_serial", side_effect=resolve):
            worker = threading.Thread(target=lambda: results.append(
                controller.read_frame(source_id="front", timeout=.5)))
            worker.start()
            try:
                self.assertTrue(lookup_started.wait(.5))
                controller.frames.identify("front", "depth")
                controller.frames.publish(b"recovered")
            finally:
                release_lookup.set()
                worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0][2], b"recovered")
        self.assertEqual(len(starts), 1)

    def test_initial_v4l2_capture_uses_the_discovered_pixel_format(self):
        started = threading.Event()
        formats = []

        def capture(options, frames, stop):
            formats.append(getattr(options, "pixel_format", None))
            frames.publish(b"arm")
            started.set()
            stop.wait()

        options = server.parse_args(["--source", "v4l2", "--device", "/dev/video8"])
        options.wide_angle_host = None
        controller = camera.CaptureController(options, discover=lambda: SOURCES, capture_fn=capture,
                                              stop_timeout=.2)
        self.addCleanup(controller.shutdown)
        controller.start()
        self.assertTrue(started.wait(.5))
        self.assertEqual(formats[0], "MJPG")


if __name__ == "__main__":
    unittest.main()
