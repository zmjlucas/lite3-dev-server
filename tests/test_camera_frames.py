"""Named camera frames through the real HTTP server and public SDK."""
import asyncio
from http.client import HTTPMessage
import io
from pathlib import Path
import struct
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3_dev_server as sdk
from src.camera import CaptureController
from src.control import ControlService
from src.http_server import CameraHTTPServer
from src.server import parse_args


SOURCES = [
    {'id': 'front', 'label': 'D435i', 'device': '/dev/video4', 'kind': 'd435i',
     'usb_path': '/sys/front', 'pixel_format': 'YUYV', 'available': True, 'error': None},
    {'id': 'arm', 'label': 'Arm', 'device': '/dev/video8', 'kind': 'sxw',
     'usb_path': '/sys/arm', 'pixel_format': 'MJPG', 'available': True, 'error': None},
    {'id': 'wide', 'label': 'Wide', 'device': '192.168.1.120', 'kind': 'rtsp',
     'available': True, 'error': None},
]
DEPTH = struct.pack('<4H', 0, 1000, 2500, 65535)


class CameraFrameIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.detected = [dict(source) for source in SOURCES]
        self.release_capture = threading.Event()
        self.release_capture.set()
        self.capture_starts = []

        def capture(options, frames, stop):
            self.capture_starts.append(options.source)
            while not self.release_capture.wait(.01):
                if stop.is_set():
                    return
            if options.source == 'realsense':
                frames.publish(b'preview-with-depth', b'front-jpeg', (DEPTH, 2, 2, .001))
            else:
                frames.publish(b'wide-jpeg' if options.source == 'rtsp' else b'arm-jpeg')
            stop.wait()

        self.controller = CaptureController(parse_args([]), discover=lambda: self.detected,
                                            capture_fn=capture)
        control = ControlService(mode='disabled')
        self.addCleanup(control.close)
        self.server = CameraHTTPServer(0, self.controller.frames, controller=self.controller,
                                       bind='127.0.0.1', control=control)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.controller.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.controller.shutdown)
        self.url = 'http://127.0.0.1:{}'.format(self.server.server_port)

    def test_concurrent_named_reads_reuse_captures_and_keep_viewer_selection(self):
        async def check():
            async with sdk.AsyncManagedClient(self.url) as robot:
                for _ in range(3):
                    wide, arm, front = await asyncio.gather(
                        robot.get_camera_frame('wide_angle'),
                        robot.get_camera_frame('arm'),
                        robot.get_camera_frame('depth'),
                    )
                    self.assertEqual((wide.image, arm.image, front.image),
                                     (b'wide-jpeg', b'arm-jpeg', b'front-jpeg'))
                    self.assertEqual(front.depth.data, DEPTH)
                    self.assertEqual(sdk.CameraClient(self.url).sources()['selected'], 'front')

        asyncio.run(check())
        self.assertCountEqual(self.capture_starts, ['realsense', 'rtsp', 'v4l2'])

    def test_concurrent_requests_for_one_source_share_one_capture(self):
        async def check():
            self.release_capture.clear()
            try:
                async with sdk.AsyncManagedClient(self.url) as robot:
                    requests = [asyncio.create_task(robot.get_camera_frame('arm')) for _ in range(8)]
                    deadline = time.monotonic() + 2
                    while 'v4l2' not in self.capture_starts and time.monotonic() < deadline:
                        await asyncio.sleep(.01)
                    self.assertIn('v4l2', self.capture_starts)
                    self.release_capture.set()
                    frames = await asyncio.gather(*requests)
                    self.assertTrue(all(frame.image == b'arm-jpeg' for frame in frames))
            finally:
                self.release_capture.set()

        asyncio.run(check())
        self.assertEqual(self.capture_starts.count('v4l2'), 1)

    def test_default_stream_ends_on_selection_change_while_capture_stays_live(self):
        camera = sdk.CameraClient(self.url)
        with camera.stream() as stream:
            self.assertEqual(next(stream), b'preview-with-depth')
            front = self.controller.frames_for('front')
            self.controller.select('arm')
            front.publish(b'front-still-running', b'front-jpeg', (DEPTH, 2, 2, .001))
            self.assertEqual(list(stream), [])
            self.assertEqual(front.snapshot()[0]['status'], 'live')

    def test_named_frames_preserve_paired_depth(self):
        with sdk.ManagedClient(self.url) as robot:
            wide = robot.get_camera_frame('wide_angle')
            self.assertEqual((wide.image, wide.depth), (b'wide-jpeg', None))
            arm = robot.get_camera_frame('arm')
            self.assertEqual((arm.image, arm.depth), (b'arm-jpeg', None))
            front = robot.get_camera_frame('depth')
            self.assertEqual(front.image, b'front-jpeg')
            self.assertEqual(front.depth.data, DEPTH)
            self.assertEqual((front.depth.width, front.depth.height, front.depth.scale), (2, 2, .001))
            self.assertEqual(front.depth.distance_m(1, 0), 1.0)
            self.assertIsNone(front.depth.distance_m(0, 0))
            self.assertAlmostEqual(front.depth.distance_m(0, 1), 2.5)
            with self.assertRaises(IndexError):
                front.depth.distance_m(2, 1)
            # Existing browser/SDK snapshots keep the old side-by-side preview.
            self.assertEqual(sdk.CameraClient(self.url).snapshot(), b'preview-with-depth')

    def test_async_named_frames_use_same_contract_without_blocking_event_loop(self):
        async def check():
            async with sdk.AsyncManagedClient(self.url) as robot:
                wide = await robot.get_camera_frame('wide_angle')
                self.assertEqual(wide.image, b'wide-jpeg')
                self.release_capture.clear()
                pending = asyncio.create_task(robot.get_camera_frame('arm', timeout=2))
                await asyncio.sleep(.1)
                self.assertFalse(pending.done())
                self.release_capture.set()
                arm = await pending
                self.assertEqual(arm.image, b'arm-jpeg')
                self.assertIsNone(arm.depth)
                front = await robot.get_camera_frame('depth')
                self.assertEqual(front.depth.data, DEPTH)
        asyncio.run(check())

    def test_async_cancellation_waits_for_camera_worker_to_finish(self):
        async def check():
            async with sdk.AsyncManagedClient(self.url) as robot:
                await robot.get_camera_frame('wide_angle')
                self.release_capture.clear()
                pending = asyncio.create_task(robot.get_camera_frame('arm', timeout=2))
                await asyncio.sleep(.1)
                pending.cancel()
                await asyncio.sleep(.05)
                self.assertFalse(pending.done())
                self.release_capture.set()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
        asyncio.run(check())

    def test_async_close_waits_for_inflight_camera_request(self):
        async def check():
            robot = sdk.AsyncManagedClient(self.url)
            await robot.get_camera_frame('wide_angle')
            self.release_capture.clear()
            pending = asyncio.create_task(robot.get_camera_frame('arm', timeout=2))
            await asyncio.sleep(.1)
            closing = asyncio.create_task(robot.aclose())
            await asyncio.sleep(.05)
            self.assertFalse(closing.done())
            self.release_capture.set()
            await closing
            self.assertEqual((await pending).image, b'arm-jpeg')
            with self.assertRaises(RuntimeError):
                await robot.get_camera_frame('arm')
        asyncio.run(check())

    def test_managed_close_waits_for_inflight_camera_request(self):
        robot = sdk.ManagedClient(self.url)
        robot.get_camera_frame('wide_angle')
        self.release_capture.clear()
        result = []
        closed = threading.Event()
        request = threading.Thread(target=lambda: result.append(robot.get_camera_frame('arm', timeout=2)),
                                   daemon=True)
        request.start()
        deadline = time.monotonic() + 1
        while self.controller.frames_for('arm') is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.controller.frames_for('arm'))
        closer = threading.Thread(target=lambda: (robot.close(), closed.set()), daemon=True)
        closer.start()
        try:
            self.assertFalse(closed.wait(.1))
        finally:
            self.release_capture.set()
            request.join(2)
            closer.join(2)
        self.assertTrue(closed.is_set())
        self.assertEqual(result[0].image, b'arm-jpeg')
        with self.assertRaises(RuntimeError):
            robot.get_camera_frame('arm')

    def test_startup_wait_has_a_timeout(self):
        camera = sdk.CameraClient(self.url)
        self.release_capture.clear()
        with self.assertRaisesRegex(sdk.CameraClientError, 'Timed out'):
            camera.get_frame('arm', timeout=.1)

    def test_frame_arriving_after_startup_deadline_is_rejected(self):
        camera = sdk.CameraClient(self.url)
        read_frame = camera._frame
        def delayed(*args, **kwargs):
            if len(args) > 1 and args[1] == 'arm':
                time.sleep(.1)
            return read_frame(*args, **kwargs)
        with patch.object(camera, '_frame', side_effect=delayed):
            with self.assertRaisesRegex(sdk.CameraClientError, 'Timed out'):
                camera.get_frame('arm', timeout=.02)

    def test_jpeg_limit_does_not_block_switching_away_from_larger_camera(self):
        deadline = time.monotonic() + 1
        while self.controller.frames.snapshot()[0]['status'] != 'live' and time.monotonic() < deadline:
            time.sleep(.01)
        camera = sdk.CameraClient(self.url, max_frame_bytes=8)
        self.assertEqual(camera.get_frame('arm').image, b'arm-jpeg')

    def test_depth_has_a_separate_limit_from_jpeg(self):
        deadline = time.monotonic() + 1
        while self.controller.frames.snapshot()[0]['status'] != 'live' and time.monotonic() < deadline:
            time.sleep(.01)
        raw = b'\x01\x00' * 300
        self.controller.frames.publish(b'x', b'x', (raw, 20, 15, .001))
        camera = sdk.CameraClient(self.url, max_frame_bytes=8)
        self.assertEqual(camera.get_frame('depth').depth.data, raw)

    def test_missing_ambiguous_and_unavailable_cameras_report_errors(self):
        camera = sdk.CameraClient(self.url)
        self.detected = [source for source in self.detected if source['kind'] != 'sxw']
        with self.assertRaisesRegex(sdk.CameraClientError, 'arm'):
            camera.get_frame('arm')
        self.detected.append(dict(SOURCES[1], available=False, error='USB device is busy'))
        with self.assertRaisesRegex(sdk.CameraClientError, 'USB device is busy'):
            camera.get_frame('arm')
        self.detected.extend([dict(SOURCES[1]), dict(SOURCES[1], id='arm-two')])
        with self.assertRaisesRegex(sdk.CameraClientError, 'multiple|Multiple'):
            camera.get_frame('arm')

    def test_viewer_selection_during_named_read_keeps_requested_camera(self):
        camera = sdk.CameraClient(self.url)
        activate = camera._activate_source
        def stolen(source_id):
            result = activate(source_id)
            self.controller.select('wide')
            return result
        with patch.object(camera, '_activate_source', side_effect=stolen):
            self.assertEqual(camera.get_frame('arm', timeout=1).image, b'arm-jpeg')
        self.assertEqual(camera.sources()['selected'], 'wide')

    def test_cached_source_is_rediscovered_after_device_renumbering(self):
        camera = sdk.CameraClient(self.url)
        self.assertEqual(camera.get_frame('arm').source_id, 'arm')
        self.detected = [source for source in self.detected if source['id'] != 'arm']
        self.detected.append(dict(SOURCES[1], id='arm-renumbered', device='/dev/video9'))
        self.controller.frames_for('arm').fail('USB device disconnected')
        self.assertEqual(camera.get_frame('arm').source_id, 'arm-renumbered')

    def test_explicit_selection_updates_cached_same_kind_source(self):
        self.detected.append(dict(SOURCES[1], id='arm-two', device='/dev/video9'))
        camera = sdk.CameraClient(self.url)
        camera.select_source('arm')
        self.assertEqual(camera.get_frame('arm').source_id, 'arm')
        camera.select_source('arm-two')
        self.assertEqual(camera.get_frame('arm').source_id, 'arm-two')

    def test_v4l2_cannot_claim_depth(self):
        self.controller.options.source = 'v4l2'
        camera = sdk.CameraClient(self.url)
        # Force selection rather than consuming the currently active RealSense frame.
        self.controller.select('arm')
        with self.assertRaisesRegex(sdk.CameraClientError, 'RealSense'):
            camera.get_frame('depth')

    def test_realsense_rgb_fallback_reports_missing_depth(self):
        deadline = time.monotonic() + 1
        while self.controller.frames.snapshot()[0]['status'] != 'live' and time.monotonic() < deadline:
            time.sleep(.01)
        self.controller.frames.publish(b'front-jpeg')
        with self.assertRaisesRegex(sdk.CameraClientError, 'Depth data is unavailable'):
            sdk.CameraClient(self.url).get_frame('depth')


class FrameResponse(io.BytesIO):
    def __init__(self, body, **headers):
        super().__init__(body)
        self.status = 200
        self.headers = HTTPMessage()
        self.headers['X-Lite3-Camera-Protocol'] = '1'
        self.headers['Content-Type'] = 'application/x-lite3-camera-frame'
        self.headers['Content-Length'] = str(len(body))
        for name, value in headers.items():
            self.headers[name.replace('_', '-')] = value


class CameraFrameValidationTests(unittest.TestCase):
    def test_invalid_binary_bundle_is_rejected(self):
        camera = sdk.CameraClient('http://localhost:8080')
        response = FrameResponse(b'jpeg\x00', X_Camera_Kind='depth', X_Camera_Source_Id='front',
                                 X_Camera_Image_Length='4', X_Camera_Depth_Width='2',
                                 X_Camera_Depth_Height='2', X_Camera_Depth_Scale='0.001')
        with patch.object(camera._opener, 'open', return_value=response):
            with self.assertRaises(sdk.CameraClientError):
                camera.get_frame('depth')

    def test_invalid_camera_name_is_rejected_locally(self):
        with self.assertRaises(ValueError):
            sdk.CameraClient('http://localhost:8080').get_frame('unknown')

    def test_older_server_explains_that_frame_support_requires_an_update(self):
        camera = sdk.CameraClient('http://localhost:8080')
        response = FrameResponse(b'Not found')
        response.status = 404
        response.headers.replace_header('Content-Type', 'text/plain')
        with patch.object(camera._opener, 'open', return_value=response):
            with self.assertRaisesRegex(sdk.CameraClientError, '[Uu]pdate') as failure:
                camera.get_frame('arm')
        self.assertEqual(failure.exception.status, 404)


if __name__ == '__main__':
    unittest.main()
