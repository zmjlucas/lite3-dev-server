"""Camera SDK contracts over real loopback HTTP and controlled byte streams."""
import argparse
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import lite3.sdk as sdk
from lite3.server.camera.controller import CaptureController
from lite3.server.control.service import ControlService
from lite3.server.http.server import CameraHttpServer


JPEG = (Path(__file__).parent / 'fixtures/camera-frame.jpg').read_bytes()
CATALOG = {'sources': [{'id': 'camera-one', 'label': 'Camera one', 'device': '/dev/video4',
                        'backend': 'v4l2', 'available': True, 'error': None}], 'selected': None}






class CameraHttpTests(unittest.TestCase):
    def setUp(self):
        self.control = ControlService(mode='disabled')
        self.addCleanup(self.control.close)
        detected = [dict(CATALOG['sources'][0], kind='sxw', pixel_format='MJPG'),
                    dict(CATALOG['sources'][0], id='camera-busy', available=False,
                         error='Camera is in use by another viewer', kind='sxw', pixel_format='MJPG')]

        def capture(options, frames, stop):
            frames.publish(JPEG)
            stop.wait()

        options = argparse.Namespace(source='v4l2', device='/dev/video4', wide_angle_host=None,
                                     depth=False, serial=None)
        self.controller = CaptureController(options, discover=lambda: detected, capture_fn=capture)
        self.server = CameraHttpServer(0, self.controller.frames, controller=self.controller,
                                       bind='127.0.0.1', control=self.control)
        self.worker = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": .01}, daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.controller.shutdown)
        self.client = sdk.CameraClient('http://127.0.0.1:{}'.format(self.server.server_port))


    def test_real_stream_yields_new_frames_and_ends_on_capture_error(self):
        self.controller.frames.publish(JPEG)
        with self.client.stream() as stream:
            self.assertEqual(next(stream), JPEG)
            second = JPEG + b'next-frame'
            self.controller.frames.publish(second)
            self.assertEqual(next(stream), second)
            self.controller.frames.fail('Disconnected')
            self.assertEqual(list(stream), [])
            self.assertTrue(stream.closed)
        self.assertEqual(self.client.health().status, 'error')


if __name__ == '__main__':
    unittest.main()
