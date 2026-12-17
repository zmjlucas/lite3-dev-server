"""Named camera frames through the real HTTP server and public SDK."""
import asyncio
import struct
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk._preview import CameraClient
from lite3.bundle import server_build_info
from lite3.server.camera import wide_angle
from lite3.server.camera.controller import CaptureController
from lite3.server.control.service import ControlService
from lite3.server.http.server import CameraHttpServer, CameraRequestHandler
from lite3.server.main import parse_args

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
        cls.build_info = server_build_info(Path(__file__).resolve().parents[1])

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
                return await asyncio.gather(
                    robot.camera.frame('wide_angle'),
                    robot.camera.frame('arm'),
                    robot.camera.frame('depth'),
                )

        wide, arm, front = asyncio.run(check())
        self.assertEqual((wide.image, wide.depth), (b'wide-jpeg', None))
        self.assertEqual((arm.image, arm.depth), (b'arm-jpeg', None))
        self.assertEqual((front.image, front.depth.data), (b'front-jpeg', DEPTH))
        self.assertEqual((front.depth.width, front.depth.height, front.depth.scale), (2, 2, .001))
        self.assertIsNone(front.depth.distance_m(0, 0))
        self.assertGreater(front.sequence, 0)
        self.assertLessEqual(front.age_s, front.max_age_s)
        self.assertGreater(front.received_ns, 0)
        self.assertGreater(front.published_monotonic, 0)
        self.assertAlmostEqual(front.depth.distance_m(0, 1), 2.5)
        with self.assertRaises(IndexError):
            front.depth.distance_m(2, 1)
        client = CameraClient(self.url)
        self.assertEqual(client.get_frame('arm').image, arm.image)
        self.assertCountEqual(self.capture_starts, ['realsense', 'rtsp', 'v4l2'])
        self.assertEqual(client.sources().selected, 'front')
        self.assertEqual(client.snapshot(), b'preview-with-depth')

    def test_source_id_response_must_match_the_request(self):
        original = CameraRequestHandler._camera_frame_data

        def wrong_identity(handler, data):
            health, kind, image, depth = data
            original(handler, (dict(health, source_id='different'), kind, image, depth))

        with patch.object(CameraRequestHandler, '_camera_frame_data', wrong_identity):
            with self.assertRaisesRegex(sdk.CameraClientError, 'identity changed'):
                CameraClient(self.url).get_frame(source_id='arm')

    def test_cancelling_an_async_read_preserves_the_shared_capture(self):
        for event in self.ready.values():
            self.assertTrue(event.wait(1))
        self.detected.append(dict(SOURCES[0], id='second', device='/dev/video5', usb_path='/sys/second'))
        self.controller.catalog()
        self.release_capture.clear()

        async def read():
            async with sdk.AsyncManagedClient(self.url, startup_hook=None) as robot:
                pending = asyncio.create_task(robot.camera.frame(source_id='second', timeout=.5))
                loop = asyncio.get_running_loop()
                self.assertTrue(await loop.run_in_executor(None, self.second_started.wait, .5))
                pending.cancel()
                await asyncio.sleep(.01)
                self.assertFalse(pending.done())
                self.release_capture.set()
                with self.assertRaises(asyncio.CancelledError):
                    await pending
                frame = await robot.camera.frame(source_id='second')
                self.assertEqual(frame.image, b'second-jpeg')

        try:
            asyncio.run(read())
        finally:
            self.release_capture.set()
