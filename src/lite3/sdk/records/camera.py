"""Typed camera records used by the SDK."""
from dataclasses import dataclass
from typing import List, Optional

from lite3.protocol.camera import CameraBackend, CameraHealthStatus, CameraKind


@dataclass(frozen=True)
class CameraSource:
    id: str
    label: str
    device: str
    backend: CameraBackend
    available: bool
    error: Optional[str]
    kind: Optional[CameraKind] = None
    usb_port: Optional[str] = None


@dataclass(frozen=True)
class CameraSourceCatalog:
    sources: List[CameraSource]
    selected: Optional[str]


@dataclass(frozen=True)
class CameraHealth:
    source: CameraBackend
    source_id: Optional[str]
    status: CameraHealthStatus
    frame_age_s: Optional[float]
    error: Optional[str]
    generation: int

