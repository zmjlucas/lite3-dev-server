"""Local connection settings shared by scripts, the CLI and Lite3 Studio."""

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Profile:
    """An explicit URL uses an external connection. Otherwise direct selects HTTP."""

    name: str = 'default'
    host: str = '192.168.1.103'
    jump: Optional[str] = None
    port: int = 8080
    url: Optional[str] = None
    direct: bool = False
    constraints: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError('Enter a profile name.')
        for host in (self.host, self.jump):
            if host is not None and not re.fullmatch(r'(?:[\w][\w.-]*@)?[\w][\w.-]*', host):
                raise ValueError('Use an SSH alias or [user@]hostname without a password.')
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('Use an HTTP port from 1 to 65535.')
        if self.url is not None:
            parsed = urlsplit(self.url)
            if (
                parsed.scheme not in ('http', 'https')
                or not parsed.hostname
                or parsed.username is not None
                or parsed.path not in ('', '/')
                or parsed.query
                or parsed.fragment
                or parsed.port == 0
            ):
                raise ValueError('Use an HTTP base URL without credentials, query or path.')
        if not isinstance(self.direct, bool) or not isinstance(self.constraints, dict):
            raise ValueError('Check the route and constraints in this profile.')
        if self.jump and (self.url or self.direct):
            raise ValueError('An SSH jump host requires an SSH connection.')

    @property
    def target(self) -> str:
        return self.host if '@' in self.host else 'ysc@' + self.host

    @property
    def gateway(self) -> Optional[str]:
        return 'ysc@' + self.jump if self.jump and '@' not in self.jump else self.jump


def _path() -> Path:
    return Path(
        os.environ.get('LITE3_PROFILES', str(Path.home() / '.config/lite3/profiles.json'))
    ).expanduser()


def list_profiles() -> Tuple[Profile, ...]:
    """Read a fresh snapshot. A new installation starts with an empty list."""
    try:
        entries = json.loads(_path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return ()
    if not isinstance(entries, list):
        raise ValueError('Expected a list of Lite3 profiles.')
    try:
        return tuple(Profile(**entry) for entry in entries)
    except TypeError as error:
        raise ValueError('Invalid Lite3 profile fields.') from error


def save_profile(profile: Profile) -> None:
    profiles = {item.name: item for item in list_profiles()}
    profiles[profile.name] = profile
    data = json.dumps([asdict(item) for item in profiles.values()], indent=2, allow_nan=False)
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data + '\n', encoding='utf-8')


def load_profile(name: str) -> Profile:
    for profile in list_profiles():
        if profile.name == name:
            return profile
    raise ValueError('Unknown Lite3 profile: ' + name)
