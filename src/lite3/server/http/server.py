"""HTTP adapter for shared camera streams and the Lite3 control application."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import re
import socket
from socketserver import TCPServer, ThreadingMixIn
from urllib.parse import unquote

from lite3.protocol.common import CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION, PROTOCOL_HEADER, PROTOCOL_VERSION
from lite3.protocol.requests import camera_request_body, request_body

from lite3.bundle import server_build_info
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlError

DEFAULT_BIND = "0.0.0.0"
BOUNDARY = b"--frame\r\n"
WEB_DIR = Path(__file__).resolve().parent / "web"
CONTROL_ERROR_STATUS = {
    "invalid_request": 400,
    "not_found": 404,
    "conflict": 409,
    "dog_unbalanced": 409,
    "feedback_unavailable": 409,
    "locked": 423,
    "unavailable": 503,
}


class CameraHttpServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    timeout = 0.2
    request_queue_size = 32

    def __init__(self, port, frames, controller=None, bind=DEFAULT_BIND,
                 *, control, arm_gateway=None, runtime_info=None):
        self.application = ControlApplication(control, arm_gateway)
        self.build_info = server_build_info(Path(__file__).resolve().parents[3])
        self.runtime_info = runtime_info
        self._frames = frames
        self.controller = controller
        super().__init__((bind, port), CameraRequestHandler)

    @property
    def frames(self):
        return self.controller.frames if self.controller is not None else self._frames

    def server_bind(self):
        # HTTPServer resolves its address to a hostname. DNS can delay this call, even for loopback.
        # This server needs only its numeric local address.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class CameraRequestHandler(BaseHTTPRequestHandler):
    def version_string(self):
        return "Lite3Dev"

    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def log_message(self, *args):
        # Omit request logs to keep repeated health checks out of the SSH terminal.
        pass

    def do_GET(self):
        try:
            self._get()
        except (ConnectionError, socket.timeout):
            # A tab close or reload can interrupt a write.
            pass

    def do_OPTIONS(self):
        # Legacy servers reject OPTIONS in BaseHTTPRequestHandler without entering
        # their stateful response headers. Doctor can safely probe either version.
        try:
            if not self._same_origin():
                return
            if self.path.partition('?')[0] == '/api/diagnostics':
                self._diagnostics()
            else:
                self.send_error(404)
        except (ConnectionError, socket.timeout):
            pass

    def _diagnostics(self):
        state = self.server.application.snapshot()
        self._json(200, {'schema': 1, 'runtime': self.server.runtime_info,
                         'control': state, 'camera': self.server.frames.snapshot()[0]})

    def _get(self):
        if not self._same_origin():
            return
        path = self.path.partition("?")[0]
        if path == "/api/diagnostics":
            self._diagnostics()
            return
        if path == "/api/status":
            self._json(200, self.server.application.status())
            return
        if path == "/api/speaker/status":
            self._json(200, self.server.application.dispatch('speaker/status', {}))
            return
        if path in ("/", "/control"):
            page = (WEB_DIR / "console.html").read_bytes()
            self._respond(200, "text/html; charset=utf-8", page)
            return
        if path == "/static/console.js":
            self._respond(200, "application/javascript; charset=utf-8", (WEB_DIR / "console.js").read_bytes())
            return
        if path == "/static/dev_client.js":
            self._respond(200, "application/javascript; charset=utf-8", (WEB_DIR / "dev_client.js").read_bytes())
            return
        if path.startswith("/frames/"):
            try:
                source_id = unquote(path[len("/frames/"):], errors="strict")
                if not 1 <= len(source_id) <= 128:
                    raise ValueError("Invalid camera source id")
            except (ValueError, UnicodeError):
                self._json(400, {"error": "Invalid camera source id"})
                return
            controller = getattr(self.server, "controller", None)
            frames = controller.frames_for(source_id) if controller else None
            if frames is None:
                self._json(404, {"error": "Camera capture is not active"})
            else:
                self._camera_frame(frames)
            return
        frames = self.server.frames
        if path not in ("/healthz", "/snapshot.jpg", "/stream.mjpg", "/sources", "/frame"):
            self._respond(404, "text/plain; charset=utf-8", b"Not found\n")
            return

        if path == "/sources":
            try:
                controller = getattr(self.server, "controller", None)
                catalog = controller.catalog() if controller else {"sources": [], "selected": None}
                self._json(200, catalog)
            except (OSError, RuntimeError) as error:
                self._json(503, {"error": "Cannot discover camera sources: " + str(error)})
            return

        if path == "/frame":
            self._camera_frame(frames)
            return

        health, frame, sequence = frames.snapshot()
        if path == "/healthz" or frame is None:
            status = 200 if frame is not None else 503
            self._respond(status, "application/json", json.dumps(health).encode())
        elif path == "/snapshot.jpg":
            self._respond(200, "image/jpeg", frame)
        else:
            self._stream(frames, frame, sequence, health["generation"])

    def _camera_frame(self, frames):
        self._camera_frame_data(frames.frame_data())

    def _camera_frame_data(self, data):
        health, kind, image, depth = data
        if image is None:
            self._json(503, health)
            return
        body = image + (depth[0] if depth is not None else b"")
        self._headers(200, "application/x-lite3-camera-frame")
        self.send_header("X-Camera-Kind", kind or "")
        self.send_header("X-Camera-Source-Id", health["source_id"] or "")
        self.send_header("X-Camera-Image-Length", str(len(image)))
        if health.get("frame_age_s") is not None and health.get("stale_after_s") is not None:
            self.send_header("X-Camera-Frame-Age-S", str(health["frame_age_s"]))
            self.send_header("X-Camera-Frame-Max-Age-S", str(health["stale_after_s"]))
        if depth is not None:
            self.send_header("X-Camera-Depth-Width", str(depth[1]))
            self.send_header("X-Camera-Depth-Height", str(depth[2]))
            self.send_header("X-Camera-Depth-Scale", repr(depth[3]))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _same_origin(self):
        origins = self.headers.get_all("Origin", [])
        if origins and (len(origins) != 1 or origins[0].lower() != "http://" + self.headers.get("Host", "").lower()):
            self._respond(403, "text/plain; charset=utf-8", b"Same origin required\n")
            return False
        return True

    def do_POST(self):
        try:
            self._post()
        except (ConnectionError, socket.timeout):
            pass

    def _post(self):
        if not self._same_origin():
            return
        if self.path.partition("?")[0].startswith("/api/"):
            self._control_post()
            return
        path = self.path.partition("?")[0]
        if path not in ("/source", "/capture", "/frame/read"):
            self._json(404, {"error": "Not found"})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0]) or self.headers.get_all("Transfer-Encoding"):
            self._json(400, {"error": "One valid Content-Length is required"})
            return
        size = int(lengths[0])
        if size > 4096:
            self._json(413, {"error": "Selection request is too large"})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(400, {"error": "Use an application/json selection request"})
            return
        try:
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Incomplete selection request")
            selection = camera_request_body(path, json.loads(body.decode("utf-8")))
            controller = getattr(self.server, "controller", None)
            if controller is None:
                raise RuntimeError("Camera selection is unavailable in this server")
            if path == "/frame/read":
                if not isinstance(selection, dict) or set(selection) not in (
                        {"kind", "timeout"}, {"source_id", "timeout"}):
                    raise ValueError("Choose one camera kind or source ID and a timeout")
                result = controller.read_frame(kind=selection.get("kind"), source_id=selection.get("source_id"),
                                               timeout=selection["timeout"])
                if selection.get("kind") == "depth" and result[2] is not None and result[3] is None:
                    raise RuntimeError("Depth data is unavailable; check the RealSense configuration and server logs")
            else:
                if (not isinstance(selection, dict) or set(selection) != {"id"}
                        or not isinstance(selection["id"], str) or not 1 <= len(selection["id"]) <= 128):
                    raise ValueError("Select a camera id from the current source list")
                result = (controller.select(selection["id"]) if path == "/source"
                          else controller.activate(selection["id"]))
        except (ValueError, UnicodeError, RecursionError) as error:
            self._json(400, {"error": str(error)})
        except TimeoutError as error:
            self._json(504, {"error": str(error)})
        except (OSError, RuntimeError) as error:
            self._json(409, {"error": str(error)})
        else:
            if path == "/frame/read":
                self._camera_frame_data(result)
            else:
                self._json(200, result)

    def _control_post(self):
        action = self.path.partition("?")[0][5:]
        allowed = {"deployment/check", "deployment/reserve",
                   "speaker/set", "speaker/query", "control/acquire", "control/heartbeat", "control/release", "control/estop",
                   "control/reset", "dog/stand", "dog/set-autonomous", "dog/toggle-crawl", "dog/velocity", "dog/action", "dog/action/status", "dog/action/sequence",
                   "dog/stop", "arm/jog", "arm/state", "arm/observe", "arm/reconnect", "arm/action", "arm/operation", "arm/adaptive-elasticity",
                   "arm/stop", "dog/stand-up", "dog/stand-up-if-not", "dog/lie-down", "dog/lie-down-if-not"}
        if action not in allowed:
            self._json(404, {"error": "Unknown control operation"})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                or self.headers.get_all("Transfer-Encoding")):
            self._json(400, {"error": "One valid Content-Length is required", "code": "invalid_request"})
            return
        size = int(lengths[0])
        if size > (16384 if action == 'dog/action/sequence' else 4096):
            self._json(413, {"error": "Control request is too large"})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(400, {"error": "Use application/json", "code": "invalid_request"})
            return
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate JSON field")
                result[key] = value
            return result
        def reject_constant(value):
            raise ValueError("Non-finite JSON number")
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("Incomplete request body")
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                              parse_constant=reject_constant)
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            body = request_body(action, body)
            if action == 'arm/observe':
                if body:
                    raise ValueError('This operation takes an empty object')
                result = self.server.application.observe_arm()
            else:
                result = self.server.application.dispatch(action, body)
            self._json(200, result)
        except ControlError as error:
            self._json(CONTROL_ERROR_STATUS[error.code], {"error": str(error), "code": error.code})
        except (ValueError, UnicodeError, RecursionError) as error:
            self._json(400, {"error": str(error), "code": "invalid_request"})
        except (OSError, RuntimeError) as error:
            self._json(503, {"error": str(error)})

    def _json(self, status, value):
        self._respond(status, "application/json", json.dumps(value).encode())

    def _headers(self, status, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header(CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION)
        self.send_header(PROTOCOL_HEADER, PROTOCOL_VERSION)
        build = self.server.build_info
        self.send_header("X-Lite3-Release", build.version)
        self.send_header("X-Lite3-Build", build.build_id)
        self.send_header("X-Lite3-Source-Commit", build.source_commit or "unknown")
        self.send_header("X-Lite3-Source-Dirty", "unknown" if build.source_dirty is None
                         else "true" if build.source_dirty else "false")
        control = self.server.application.control
        self.send_header("X-Lite3-Environment", control.environment)
        self.send_header("X-Lite3-Simulated", "false")
        self.send_header("X-Lite3-Control-Mode", control.mode)
        self.send_header("X-Lite3-Arm-Diagnostics", "true" if control.arm_diagnostics else "false")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; img-src blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")

    def _respond(self, status, content_type, body):
        self._headers(status, content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self, frames, frame, sequence, generation):
        self._headers(200, "multipart/x-mixed-replace; boundary=frame")
        self.send_header("X-Camera-Source", frames.source)
        self.send_header("X-Camera-Source-Id", frames.source_id or "")
        self.end_headers()
        while frame is not None and self.server.frames is frames:
            headers = "Content-Type: image/jpeg\r\nContent-Length: {}\r\n\r\n".format(len(frame))
            self.wfile.write(BOUNDARY + headers.encode("ascii") + frame + b"\r\n")
            frame, sequence = frames.wait_for_frame(sequence, generation)
        self.wfile.write(b"--frame--\r\n")
