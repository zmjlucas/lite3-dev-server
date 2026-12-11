"""Compare release and protocol versions advertised by a Lite3 server."""
from email.message import Message
from importlib import metadata
import json
from pathlib import Path
import re
from typing import Optional

from lite3.protocol.common import (CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION,
                                   PROTOCOL_HEADER, PROTOCOL_VERSION)


_RELEASE = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+')


def local_release() -> Optional[str]:
    """Read release metadata without inspecting build contents."""
    package = Path(__file__).resolve().parent
    source_version = package.parent.parent / 'VERSION'
    if package.parent.name == 'src' and source_version.is_file():
        try:
            version = source_version.read_text(encoding='utf-8').strip()
            return version if _RELEASE.fullmatch(version) else None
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
    return version if isinstance(version, str) and _RELEASE.fullmatch(version) else None


def check_compatibility(headers: Message, *, camera: bool = False) -> Optional[str]:
    """Raise for incompatible protocols; return a release warning when needed."""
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
    server = server if server is not None and _RELEASE.fullmatch(server) else None
    client = local_release()
    if client is None or server is None:
        return 'Could not verify Lite3 release versions (client: {}, server: {}).'.format(
            client or 'unknown', server or 'unknown')
    if client != server:
        return 'Lite3 release versions differ (client: {}, server: {}); protocols are compatible.'.format(client, server)
    return None
