"""Compare release and protocol versions advertised by a Lite3 server."""
from email.message import Message
from importlib import metadata
import json
from pathlib import Path
import re
from typing import NamedTuple, Optional

from lite3.protocol.common import (CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION,
                                   PROTOCOL_HEADER, PROTOCOL_VERSION)


_RELEASE = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')


def parse_release(value: object) -> Optional[str]:
    return value if isinstance(value, str) and _RELEASE.fullmatch(value) else None


def local_release() -> Optional[str]:
    """Read release metadata without inspecting build contents."""
    package = Path(__file__).resolve().parent
    source_version = package.parent / 'VERSION'
    if source_version.is_file():
        try:
            return parse_release(source_version.read_text(encoding='utf-8').strip())
        except OSError:
            return None
    manifest = package.parent / '_build.json'
    if manifest.is_file():
        try:
            version = json.loads(manifest.read_text(encoding='utf-8'))['version']
        except (OSError, ValueError, KeyError, TypeError):
            return None
    else:
        try:
            version = metadata.version('lite3-dev-server')
        except metadata.PackageNotFoundError:
            return None
    return parse_release(version)


class ReleaseVersions(NamedTuple):
    client: Optional[str]
    server: Optional[str]

    def __str__(self) -> str:
        return 'Lite3 Dev Server versions (client: {}, server: {}).'.format(
            self.client or 'unknown', self.server or 'unknown')

    @property
    def warning(self) -> Optional[str]:
        if self.client is None or self.server is None:
            return 'Could not verify Lite3 release versions (client: {}, server: {}).'.format(
                self.client or 'unknown', self.server or 'unknown')
        if self.client != self.server:
            return 'Lite3 release versions differ (client: {}, server: {}); protocols are compatible.'.format(
                self.client, self.server)
        return None


def checked_versions(headers: Message, *, camera: bool = False) -> ReleaseVersions:
    """Read both releases after the server passes the protocol checks."""
    protocols = [(PROTOCOL_HEADER, PROTOCOL_VERSION)]
    if camera:
        protocols.append((CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION))
    for header, expected in protocols:
        received = headers.get_all(header)
        if received is None or len(received) != 1 or received[0].strip(' \t') != expected:
            actual = received[0].strip(' \t') if received is not None and len(received) == 1 else 'unavailable'
            raise ValueError('Incompatible {}: client requires {}, server reports {}'.format(header, expected, actual))
    versions = headers.get_all('X-Lite3-Release')
    server = versions[0].strip(' \t') if versions is not None and len(versions) == 1 else None
    return ReleaseVersions(local_release(), parse_release(server))


def check_compatibility(headers: Message, *, camera: bool = False) -> Optional[str]:
    """Raise for incompatible protocols; return a release warning when needed."""
    return checked_versions(headers, camera=camera).warning


class Compatibility(NamedTuple):
    control: bool
    camera: bool
    maintenance: bool
    release: ReleaseVersions


def capabilities(headers: Message) -> Compatibility:
    """Only a matching protocol enables a device family."""
    control = headers.get_all(PROTOCOL_HEADER, [])
    camera = headers.get_all(CAMERA_PROTOCOL_HEADER, [])
    versions = headers.get_all('X-Lite3-Release', [])
    release = parse_release(versions[0].strip()) if len(versions) == 1 else None
    return Compatibility(control == [PROTOCOL_VERSION], camera == [CAMERA_PROTOCOL_VERSION],
                         len(control) == 1 and control[0] in ('12', '13', '14', PROTOCOL_VERSION),
                         ReleaseVersions(local_release(), release))
