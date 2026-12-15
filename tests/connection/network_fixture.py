"""CI-only loopback endpoints for connection checks; no hardware workers."""
import asyncio
from contextlib import ExitStack
from functools import partial
from pathlib import Path
import tempfile
import threading

import asyncssh

from lite3.server.camera.sessions import LatestFrame
from lite3.server.control.service import ControlService
from lite3.server.http.server import CameraHttpServer, CameraRequestHandler


class ConnectionHandler(CameraRequestHandler):
    def connection_request(self):
        fixture = self.server.fixture
        allowed = ('/healthz', '/api/diagnostics', '/api/status') if self.command == 'GET' else (
            '/api/control/acquire', '/api/control/heartbeat', '/api/control/release')
        with fixture.lock:
            fixture.requests.append(self.path)
            fault, fixture.fault = fixture.fault, None
        if self.path not in allowed:
            fixture.forbidden.append(self.path)
            self.send_error(403)
            return False
        if fault == 'drop':
            self.drop_reply = True
        if fault == 'stall':
            fixture.entered.set()
            fixture.resume.wait(1)
            return False
        if fault == 'protocol':
            self.send_response(503)
            self.send_header('X-Lite3-Camera-Protocol', '2')
            self.send_header('X-Lite3-Dev-Protocol', '0')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return False
        return True

    def do_GET(self):
        if self.connection_request():
            super().do_GET()

    def do_POST(self):
        if self.connection_request():
            super().do_POST()

    def _respond(self, status, content_type, body):
        if getattr(self, 'drop_reply', False):
            self.close_connection = True
            return
        super()._respond(status, content_type, body)


class ForwardOnlyServer(asyncssh.SSHServer):
    def __init__(self, fixture, allowed_port):
        self.fixture = fixture
        self.allowed_port = allowed_port

    def connection_made(self, connection):
        self.connection = connection
        self.fixture.connections.add(connection)

    def connection_lost(self, error):
        self.fixture.connections.discard(self.connection)

    def begin_auth(self, username):
        # Local fixture accounts have no credentials. Robot login is unchanged.
        return username != 'ysc'

    def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
        if dest_host != '127.0.0.1' or dest_port != self.allowed_port:
            return False
        self.fixture.forwards.append(dest_port)
        return True

    def session_requested(self):
        self.fixture.forbidden.append('SSH command or shell')
        return False


class NetworkFixture:
    def __init__(self):
        self.now = 100.0
        self.fault = None
        self.requests = []
        self.forbidden = []
        self.forwards = []
        self.connections = set()
        self.lock = threading.Lock()
        self.entered = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        with ExitStack() as cleanup:
            self.directory = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix='lite3-connection-')))
            self.control = ControlService(dog_enabled=False, dog_host='127.0.0.1', clock=lambda: self.now)
            cleanup.callback(self.control.close)
            # Keep the production HTTP parsing and lease implementation. Never
            # start ControlService's hardware writer or attach an arm gateway.
            self.http = CameraHttpServer(0, LatestFrame('none'), bind='127.0.0.1', control=self.control)
            self.http.RequestHandlerClass = ConnectionHandler
            self.http.fixture = self
            cleanup.callback(self.http.server_close)
            http_thread = threading.Thread(target=self.http.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
            http_thread.start()
            cleanup.callback(http_thread.join, 1)
            cleanup.callback(self.http.shutdown)
            cleanup.callback(self.resume.set)
            self.port = self.http.server_port
            self.url = 'http://127.0.0.1:{}'.format(self.port)

            self.loop = asyncio.new_event_loop()
            cleanup.callback(self.loop.close)
            thread = threading.Thread(target=self.loop.run_forever, daemon=True)
            thread.start()
            cleanup.callback(thread.join, 1)
            cleanup.callback(self.loop.call_soon_threadsafe, self.loop.stop)
            self.host_key = asyncssh.generate_private_key('ssh-ed25519')

            async def start_server(allowed_port):
                return await asyncssh.create_server(partial(ForwardOnlyServer, self, allowed_port),
                                                    '127.0.0.1', 0, server_host_keys=[self.host_key])

            self.target = asyncio.run_coroutine_threadsafe(start_server(self.port), self.loop).result(2)
            cleanup.callback(self.close_ssh)
            self.gateway = asyncio.run_coroutine_threadsafe(start_server(self.target.get_port()), self.loop).result(2)
            public_key = self.host_key.export_public_key().decode().strip()
            known_hosts = self.directory / 'known_hosts'
            known_hosts.write_text(''.join('[127.0.0.1]:{} {}\n'.format(server.get_port(), public_key)
                                          for server in (self.target, self.gateway)), encoding='utf-8')
            self.config = self.directory / 'ssh_config'
            self.config.write_text(
                'Host lite3-ci-target\n  Port {}\n'
                '  ControlMaster auto\n  ControlPersist 60\n  ControlPath "{}"\n'
                'Host lite3-ci-gateway\n  Port {}\n'
                'Host lite3-ci-*\n  HostName 127.0.0.1\n  User ysc\n'
                '  BatchMode yes\n  StrictHostKeyChecking yes\n'
                '  UserKnownHostsFile "{}"\n  GlobalKnownHostsFile none\n'
                '  LogLevel ERROR\n'.format(self.target.get_port(), (self.directory / 'master').as_posix(),
                                           self.gateway.get_port(), known_hosts.as_posix()),
                encoding='utf-8')
            self.cleanup = cleanup.pop_all()

    def close_ssh(self):
        async def close():
            servers = (self.target, getattr(self, 'gateway', None))
            for server in servers:
                if server is not None:
                    server.close()
            connections = list(self.connections)
            for connection in connections:
                connection.abort()
            await asyncio.gather(*(connection.wait_closed() for connection in connections))
            for server in servers:
                if server is not None:
                    await server.wait_closed()

        asyncio.run_coroutine_threadsafe(close(), self.loop).result(2)

    def close(self):
        self.cleanup.close()
