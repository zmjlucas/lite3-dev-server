"""Check camera streaming and remote service probes over loopback HTTP."""
import threading
import unittest
from pathlib import Path

import lite3.sdk as sdk
from lite3.sdk._preview import CameraClient
from lite3.server.camera.sessions import LatestFrame
from lite3.server.control.service import ControlService
from lite3.server.http.server import CameraHttpServer

JPEG = (Path(__file__).parent / 'fixtures/camera-frame.jpg').read_bytes()


class CameraHttpTests(unittest.TestCase):
    def setUp(self):
        control = ControlService(mode='disabled')
        self.addCleanup(control.close)
        self.frames = LatestFrame('v4l2')
        self.server = CameraHttpServer(0, self.frames, bind='127.0.0.1', control=control)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_remote_probes_recognize_the_service_when_capture_fails(self):
        from lite3.deployment.remote_helpers import camera_doctor, ensure_camera, manage_service

        self.frames.fail('Disconnected')
        port = self.server.server_port
        self.assertTrue(ensure_camera.camera_available(port, control_mode='disabled'))
        with self.assertRaises(RuntimeError):
            ensure_camera.camera_available(port, control_mode='hardware')
        report = camera_doctor.fetch_diagnostics(port)
        self.assertEqual(report['state'], 'observed', report)
        self.assertEqual(report['snapshot']['camera']['status'], 'error')
        _, build = manage_service.ServiceManager(port).http_identity()
        self.assertEqual(build, self.server.build_info.build_id)

    def test_real_stream_yields_new_frames_and_ends_on_capture_error(self):
        client = CameraClient('http://127.0.0.1:{}'.format(self.server.server_port))
        self.frames.publish(JPEG)
        with client.stream() as stream:
            self.assertEqual(next(stream), JPEG)
            second = JPEG + b'next-frame'
            self.frames.publish(second)
            self.assertEqual(next(stream), second)
            self.frames.fail('Disconnected')
            self.assertEqual(list(stream), [])
            self.assertTrue(stream.closed)
        self.assertEqual(client.health().status, 'error')
