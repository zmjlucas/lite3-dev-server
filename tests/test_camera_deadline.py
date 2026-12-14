"""Verify the frame deadline for slow headers, images and error replies."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
import threading
import time
import unittest

import lite3.sdk as sdk


class SlowCameraHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        section = self.server.slow_section
        if section == 'headers':
            self.wfile.write(b'HTTP/1.1 200 OK\r\nX-Slow: ')
        else:
            self.send_response(503 if section == 'error' else 200)
            self.send_header('X-Lite3-Camera-Protocol', '2')
            if section == 'error':
                self.send_header('Content-Type', 'application/json')
            else:
                self.send_header('Content-Type', 'application/x-lite3-camera-frame')
                self.send_header('X-Camera-Kind', 'arm')
                self.send_header('X-Camera-Source-Id', 'arm')
                self.send_header('X-Camera-Image-Length', '40')
            self.send_header('Content-Length', '40')
            self.end_headers()
        self.server.started.set()
        try:
            for _ in range(40):
                self.wfile.write(b'x')
                self.wfile.flush()
                time.sleep(.02)
        except (BrokenPipeError, ConnectionResetError):
            pass


class SlowCameraServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class CameraDeadlineTests(unittest.TestCase):
    def check_deadline(self, section):
        http = SlowCameraServer(('127.0.0.1', 0), SlowCameraHandler)
        http.slow_section = section
        http.started = threading.Event()
        worker = threading.Thread(target=http.serve_forever, kwargs={'poll_interval': .001}, daemon=True)
        worker.start()
        try:
            client = sdk.CameraClient('http://127.0.0.1:{}'.format(http.server_port))
            before = time.monotonic()
            with self.assertRaisesRegex(sdk.CameraClientError, '[Tt]imed out') as failure:
                client.get_frame('arm', timeout=.05)
            self.assertTrue(http.started.is_set())
            self.assertLess(time.monotonic() - before, .4)
            if section == 'error':
                self.assertEqual(failure.exception.status, 503)
        finally:
            http.shutdown()
            http.server_close()
            worker.join(1)

    def test_read_deadline_bounds_a_continuously_slow_frame_transfer(self):
        self.check_deadline('image')

    def test_read_deadline_includes_slow_headers(self):
        self.check_deadline('headers')

    def test_read_deadline_includes_slow_error_body(self):
        self.check_deadline('error')


if __name__ == '__main__':
    unittest.main()
