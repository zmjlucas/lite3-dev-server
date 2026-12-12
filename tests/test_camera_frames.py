"""Named camera frames through the real HTTP server and public SDK."""
import asyncio
import json
from pathlib import Path
import struct
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.camera.controller import CaptureController
from lite3.server.control.service import ControlService
from lite3.server.http.server import CameraHttpServer, CameraRequestHandler
from lite3.server.main import parse_args
from lite3.server.camera import wide_angle
from lite3.bundle import server_build_info


SOURCES = [
    {'id': 'front', 'label': 'D435i', 'device': '/dev/video4', 'kind': 'd435i',
     'usb_path': '/sys/front', 'pixel_format': 'YUYV', 'available': True, 'error': None},
    {'id': 'arm', 'label': 'Arm', 'device': '/dev/video8', 'kind': 'sxw',
     'usb_path': '/sys/arm', 'usb_port': '2-3.1', 'pixel_format': 'MJPG', 'available': True, 'error': None},
]
DEPTH = struct.pack('<4H', 0, 1000, 2500, 65535)


class CameraFrameIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_info = server_build_info(Path(__file__).resolve().parents[1] / 'src')

    def setUp(self):
        build_info = patch('lite3.server.http.server.server_build_info', return_value=self.build_info)
        build_info.start()
        self.addCleanup(build_info.stop)
        probe = patch.object(wide_angle, 'probe', return_value=None)
        probe.start()
        self.addCleanup(probe.stop)
        self.detected = [dict(source) for source in SOURCES]
        self.release_capture = threading.Event()
        self.release_capture.set()
        self.capture_starts = []
        self.ready = {name: threading.Event() for name in ('realsense', 'v4l2', 'rtsp')}
        self.second_started = threading.Event()

        def capture(options, frames, stop):
            self.capture_starts.append(options.source)
            if frames.source_id == 'second':
                self.second_started.set()
            while not self.release_capture.wait(.01):
                if stop.is_set():
                    return
            if options.source == 'realsense':
                if frames.source_id is None:
                    frames.identify('front', 'depth')
                image = b'front-jpeg' if frames.source_id == 'front' else b'second-jpeg'
                frames.publish(b'preview-with-depth', image, (DEPTH, 2, 2, .001))
            else:
                frames.publish(b'wide-jpeg' if options.source == 'rtsp' else b'arm-jpeg')
            self.ready[options.source].set()
            stop.wait()

        self.controller = CaptureController(parse_args([]), discover=lambda: self.detected,
                                            capture_fn=capture)
        control = ControlService(mode='disabled')
        self.addCleanup(control.close)
        self.server = CameraHttpServer(0, self.controller.frames, controller=self.controller,
                                       bind='127.0.0.1', control=control)
        self.worker = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": .001}, daemon=True)
        self.worker.start()
        self.controller.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.controller.shutdown)
        self.url = 'http://127.0.0.1:{}'.format(self.server.server_port)

    def test_concurrent_named_reads_reuse_captures_and_keep_viewer_selection(self):
        async def check():
            async with sdk.AsyncManagedClient(self.url, startup_hook=None) as robot:
                for _ in range(3):
                    wide, arm, front = await asyncio.gather(
                        robot.get_camera_frame('wide_angle'),
                        robot.get_camera_frame('arm'),
                        robot.get_camera_frame('depth'),
                    )
                    self.assertEqual((wide.image, arm.image, front.image),
                                     (b'wide-jpeg', b'arm-jpeg', b'front-jpeg'))
                    self.assertEqual(front.depth.data, DEPTH)
                    self.assertEqual(sdk.CameraClient(self.url).sources().selected, 'front')

        asyncio.run(check())
        self.assertCountEqual(self.capture_starts, ['realsense', 'rtsp', 'v4l2'])


    def test_named_frames_preserve_paired_depth(self):
        with sdk.ManagedClient(self.url, startup_hook=None) as robot:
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

    def test_source_ids_read_two_depth_cameras_without_changing_the_viewer(self):
        self.assertTrue(self.ready['realsense'].wait(1))
        self.detected.append(dict(SOURCES[0], id='second', device='/dev/video5', usb_path='/sys/second'))
        self.controller.catalog()
        with sdk.ManagedClient(self.url, startup_hook=None) as robot:
            front = robot.get_camera_frame(source_id='front')
            second = robot.get_camera_frame(source_id='second')
            self.assertEqual((front.source_id, front.image), ('front', b'front-jpeg'))
            self.assertEqual((second.source_id, second.image), ('second', b'second-jpeg'))
            self.assertEqual((front.depth.data, second.depth.data), (DEPTH, DEPTH))
            self.assertEqual(robot.camera_sources().selected, 'front')

    def test_warm_source_read_uses_one_request_without_discovery(self):
        for event in self.ready.values():
            self.assertTrue(event.wait(1))
        requests = []
        original = CameraRequestHandler._post

        def record(handler):
            requests.append(handler.path)
            return original(handler)

        with patch.object(CameraRequestHandler, '_post', record), \
                patch.object(self.controller, 'discover', side_effect=AssertionError('unexpected discovery')), \
                patch.object(wide_angle, 'probe', side_effect=AssertionError('unexpected probe')):
            client = sdk.CameraClient(self.url)
            frame = client.get_frame(source_id='arm')
            by_kind = client.get_frame('arm')
        self.assertEqual((frame.image, by_kind.image), (b'arm-jpeg', b'arm-jpeg'))
        self.assertEqual(requests, ['/frame/read', '/frame/read'])

    def test_http_direct_read_returns_a_specific_shared_frame(self):
        self.assertTrue(self.ready['v4l2'].wait(1))
        request = Request(self.url + '/frame/read', data=json.dumps({'source_id': 'arm', 'timeout': 1}).encode(),
                          headers={'Content-Type': 'application/json'})
        with build_opener(ProxyHandler({})).open(request, timeout=1) as response:
            self.assertEqual(response.headers['X-Camera-Source-Id'], 'arm')
            self.assertEqual(response.headers['X-Camera-Kind'], 'arm')
            age = response.headers.get('X-Camera-Frame-Age-S')
            maximum = response.headers.get('X-Camera-Frame-Max-Age-S')
            self.assertIsNotNone(age)
            self.assertIsNotNone(maximum)
            self.assertLess(float(age), float(maximum))
            self.assertEqual(response.read(), b'arm-jpeg')
        self.assertEqual(self.controller.frames.snapshot()[0]['source_id'], 'front')

    def test_source_read_waits_for_first_frame(self):
        for event in self.ready.values():
            self.assertTrue(event.wait(1))
        self.detected.append(dict(SOURCES[0], id='second', device='/dev/video5', usb_path='/sys/second'))
        self.controller.catalog()
        self.release_capture.clear()
        frames = []
        errors = []
        done = threading.Event()

        def read():
            try:
                frames.append(sdk.CameraClient(self.url, timeout=.005).get_frame(source_id='second', timeout=.5))
            except Exception as error:
                errors.append(error)
            finally:
                done.set()

        worker = threading.Thread(target=read)
        worker.start()
        try:
            self.assertTrue(self.second_started.wait(.5))
            self.assertFalse(done.wait(.015))
            self.release_capture.set()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(frames[0].image, b'second-jpeg')
        finally:
            self.release_capture.set()
            worker.join(1)

    def test_async_source_reads_and_catalog_leave_the_viewer_selected(self):
        async def read():
            async with sdk.AsyncManagedClient(self.url, startup_hook=None) as robot:
                frame, catalog = await asyncio.gather(
                    robot.get_camera_frame(source_id='arm'), robot.camera_sources())
                self.assertEqual((frame.source_id, frame.image), ('arm', b'arm-jpeg'))
                self.assertEqual(catalog.selected, 'front')
                ports = {source.kind: source.usb_port for source in catalog.sources}
                self.assertEqual(ports['arm'], '2-3.1')
                self.assertIsNone(ports['wide_angle'])

        asyncio.run(read())

    def test_source_id_response_must_match_the_request(self):
        original = CameraRequestHandler._camera_frame_data

        def wrong_identity(handler, data):
            health, kind, image, depth = data
            original(handler, (dict(health, source_id='different'), kind, image, depth))

        with patch.object(CameraRequestHandler, '_camera_frame_data', wrong_identity):
            with self.assertRaisesRegex(sdk.CameraClientError, 'identity changed'):
                sdk.CameraClient(self.url).get_frame(source_id='arm')

    def test_source_error_health_must_not_name_a_different_camera(self):
        def wrong_health(handler):
            handler._json(503, {'source': 'v4l2', 'source_id': 'different', 'status': 'error',
                                'frame_age_s': None, 'error': 'Camera disconnected', 'generation': 1})

        with patch.object(CameraRequestHandler, '_post', wrong_health):
            with self.assertRaisesRegex(sdk.CameraClientError, 'identity changed'):
                sdk.CameraClient(self.url).get_frame(source_id='arm')

    def test_old_server_reports_that_direct_reads_need_an_update(self):
        def legacy(handler):
            handler._json(404, {'error': 'Not found'})

        with patch.object(CameraRequestHandler, '_post', legacy):
            with self.assertRaisesRegex(sdk.CameraClientError, 'server update') as raised:
                sdk.CameraClient(self.url).get_frame('arm')
        self.assertEqual(raised.exception.status, 404)

    def test_cancelling_an_async_read_preserves_the_shared_capture(self):
        for event in self.ready.values():
            self.assertTrue(event.wait(1))
        self.detected.append(dict(SOURCES[0], id='second', device='/dev/video5', usb_path='/sys/second'))
        self.controller.catalog()
        self.release_capture.clear()

        async def read():
            async with sdk.AsyncManagedClient(self.url, startup_hook=None) as robot:
                pending = asyncio.create_task(robot.get_camera_frame(source_id='second', timeout=.5))
                loop = asyncio.get_running_loop()
                self.assertTrue(await loop.run_in_executor(None, self.second_started.wait, .5))
                pending.cancel()
                await asyncio.sleep(.01)
                self.assertFalse(pending.done())
                self.release_capture.set()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
                frame = await robot.get_camera_frame(source_id='second')
                self.assertEqual(frame.image, b'second-jpeg')

        try:
            asyncio.run(read())
        finally:
            self.release_capture.set()

    def test_depth_http_read_rejects_an_rgb_only_capture(self):
        self.assertTrue(self.ready['realsense'].wait(1))
        self.controller.frames.publish(b'preview', b'rgb', None)
        request = Request(self.url + '/frame/read', data=json.dumps({'kind': 'depth', 'timeout': 1}).encode(),
                          headers={'Content-Type': 'application/json'})
        with self.assertRaises(HTTPError) as raised:
            build_opener(ProxyHandler({})).open(request, timeout=1)
        self.assertEqual(raised.exception.code, 409)
        self.assertIn('Depth data is unavailable', json.load(raised.exception)['error'])

    def test_async_read_deadline_includes_executor_queue_time(self):
        async def read():
            loop = asyncio.get_running_loop()
            release = threading.Event()
            executor = ThreadPoolExecutor(max_workers=1)
            loop.set_default_executor(executor)
            try:
                async with sdk.AsyncManagedClient(self.url, startup_hook=None) as robot:
                    busy = loop.run_in_executor(None, release.wait)
                    camera = robot._managed._managed._camera
                    with patch.object(camera, 'get_frame', wraps=camera.get_frame) as get_frame:
                        pending = asyncio.create_task(robot.get_camera_frame('arm', timeout=.03))
                        await asyncio.sleep(.06)
                        self.assertTrue(pending.done())
                        release.set()
                        await busy
                        with self.assertRaisesRegex(sdk.CameraClientError, '[Tt]imed out'):
                            await pending
                        await robot.aclose()
                        get_frame.assert_not_called()
            finally:
                release.set()
                executor.shutdown(wait=True)

        asyncio.run(read())


if __name__ == '__main__':
    unittest.main()
