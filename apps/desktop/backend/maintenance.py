"""Studio's maintenance bridge. The SDK owns deployment and service lifecycle."""
from dataclasses import asdict
from pathlib import Path
import sys
import tempfile
from typing import Any, Callable, Dict, Optional

from lite3.connection import Profile
from lite3.deployment import Service, build_payload, inspect_payload


def maintain(profile: Profile, action: str, password: Optional[str],
             progress: Callable[[str], None]) -> Dict[str, Any]:
    service = Service(profile, password=password, progress=lambda step: progress(step.message),
                      interactive=False)
    if action in ('status', 'logs', 'doctor', 'restart', 'rollback'):
        return asdict(getattr(service, action)())
    if action not in ('inspect', 'install', 'upgrade'):
        raise ValueError('Unknown maintenance operation.')
    with tempfile.TemporaryDirectory() as directory:
        if getattr(sys, 'frozen', False):
            archive = Path(sys._MEIPASS) / 'lite3-server.zip'
            selected = inspect_payload(archive)
        else:
            archive = Path(directory) / 'lite3-server.zip'
            selected = build_payload(Path(__file__).resolve().parents[3], archive)
        if action == 'inspect':
            current = asdict(service.inspect())
            current['build_id'] = selected.build_id
            current['data']['payload'] = selected._asdict()
            current['backup'] = 'Retain the previous release and replace the previous backup archive.'
            return current
        return asdict(service.install(archive) if action == 'install' else service.upgrade(archive))
