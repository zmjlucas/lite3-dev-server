"""One process-owned SSH forward or an external HTTP endpoint."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import logging
import subprocess
from types import TracebackType
from typing import Optional, Type

from lite3._compatibility import Compatibility
from . import tunnel
from .profiles import Profile
from .askpass import host_key_help, ssh_environment


LOG = logging.getLogger('lite3.launcher')


@dataclass
class Connection:
    """Keep the resolved route for the life of one client."""

    profile: Profile
    url: str
    jump: Optional[str] = None
    _process: Optional[subprocess.Popen[bytes]] = None
    compatibility: Optional[Compatibility] = None

    @classmethod
    def open(
        cls, profile: Profile, *, local_port: int = 0, timeout: float = 15.0, password: Optional[str] = None
    ) -> 'Connection':
        profile = deepcopy(profile)
        if profile.url or profile.direct:
            host = profile.host.rpartition('@')[2]
            url = profile.url or 'http://{}:{}'.format(host, profile.port)
            return cls(profile, url.rstrip('/'))
        port = tunnel.free_port(local_port)
        jump = tunnel.resolve_jump(profile.target, profile.gateway)
        forward = '127.0.0.1:{}:127.0.0.1:{}'.format(port, profile.port)
        command = [
            'ssh',
            *tunnel.ssh_options(jump),
            *tunnel.existing_session_options(),
            '-o',
            'ExitOnForwardFailure=yes',
            '-L',
            forward,
            profile.target,
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            env=ssh_environment(password),
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) if password else 0,
        )
        connection = cls(profile, 'http://127.0.0.1:{}'.format(port), jump, process)
        try:
            connection.verify(timeout)
        except BaseException as error:
            code = process.poll()
            connection.close()
            if isinstance(error, OSError) and code == 255:
                raise OSError('{} {}'.format(error, host_key_help(profile.target, jump))) from error
            raise
        return connection

    @property
    def owns_tunnel(self) -> bool:
        return self._process is not None

    def verify(self, timeout: float = 15.0) -> Compatibility:
        """Check both features without acquiring a lease."""
        route = 'through SSH' if self.owns_tunnel else 'over HTTP'
        LOG.info('Checking the Lite3 Service %s (timeout: %s seconds)...', route, timeout)
        support: Compatibility = tunnel.wait_for_existing_server(self._process, self.url, timeout)
        self.compatibility = support
        if support.release.warning:
            LOG.warning('%s', support.release.warning)
        else:
            LOG.info('%s', support.release)
        if not (support.control and support.camera):
            LOG.warning(
                'Protocol support: control=%s, camera=%s, maintenance=%s',
                support.control,
                support.camera,
                support.maintenance,
            )
        return support

    def wait(self) -> int:
        if self._process is None:
            return 0
        code = self._process.wait()
        return code if code >= 0 else 128 - code

    def close(self) -> None:
        if self._process is not None:
            tunnel.stop(self._process)
            self._process = None

    def __enter__(self) -> 'Connection':
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        error: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        self.close()
