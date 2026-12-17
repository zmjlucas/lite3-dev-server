"""Camera wire records for Lite3."""
from typing import Dict, List, Literal, Optional, TypedDict, Union


CameraBackend = Literal['realsense', 'v4l2', 'rtsp', 'none']


CameraHealthStatus = Literal['starting', 'live', 'stale', 'error']


CameraKind = Literal['wide_angle', 'arm', 'depth']


class _OptionalCameraSource(TypedDict, total=False):
    kind: CameraKind
    usb_port: str


class CameraSource(_OptionalCameraSource):
    id: str
    label: str
    device: str
    backend: CameraBackend
    available: bool
    error: Optional[str]


class CameraSourceCatalog(TypedDict):
    sources: List[CameraSource]
    selected: Optional[str]


class CameraHealth(TypedDict):
    source: CameraBackend
    source_id: Optional[str]
    status: CameraHealthStatus
    frame_age_s: Optional[float]
    error: Optional[str]
    generation: int
