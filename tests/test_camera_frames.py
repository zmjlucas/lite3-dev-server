"""Named camera frames through the real HTTP server and public SDK."""
import asyncio
from pathlib import Path
import struct
import sys
import threading
import unittest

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
        self.worker = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": .01}, daemon=True)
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


if __name__ == '__main__':
    unittest.main()
