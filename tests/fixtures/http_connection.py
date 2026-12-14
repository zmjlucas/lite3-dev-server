"""Pass SDK requests through the server's HTTP parser in memory."""
import io
import json
from http.client import HTTPResponse
from types import SimpleNamespace
from urllib.error import HTTPError

from lite3.provenance import UNKNOWN_BUILD
from lite3.sdk import __version__
from lite3.server.control.application import ControlApplication
from lite3.server.http.server import CameraRequestHandler


class MemoryConnection:
    def __init__(self, data):
        self.input = io.BytesIO(data)
        self.output = bytearray()

    def settimeout(self, timeout):
        pass

    def makefile(self, *args, **kwargs):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


class ControlEndpoint:
    def __init__(self, control, gateway=None):
        self.server = SimpleNamespace(application=ControlApplication(control, gateway),
                                      build_info=UNKNOWN_BUILD._replace(version=__version__))
        self.calls = []

    def request(self, method, path, body):
        headers = ('{} {} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n'
                   'Content-Length: {}\r\n\r\n').format(method, path, len(body))
        connection = MemoryConnection(headers.encode() + body)
        CameraRequestHandler(connection, ('127.0.0.1', 1), self.server)
        response = HTTPResponse(MemoryConnection(connection.output))
        response.begin()
        return response

    def open(self, request, timeout):
        self.calls.append((request.selector, request.data))
        response = self.request(request.get_method(), request.selector, request.data or b'')
        if response.status >= 400:
            raise HTTPError(request.full_url, response.status, response.reason, response.headers, response)
        return response

    def bodies(self, action):
        return [json.loads(data) if data else None
                for path, data in self.calls if path == '/api/' + action]
