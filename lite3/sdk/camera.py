"""SDK camera client and frames."""
from typing import Optional

from . import api, _camera
from ._conversion import _call
from ._public_types import (CameraClientError as CameraClientError, CameraFrame as CameraFrame,
                            CameraFrameUnavailable as CameraFrameUnavailable, CameraStream as CameraStream,
                            DepthFrame as DepthFrame)
from ._records import from_wire


class CameraClient:
    """Read camera metadata, snapshots and streams with bounded HTTP requests."""

    def __init__(self, url: str, timeout: float = 5.0, max_frame_bytes: int = 16 * 1024 * 1024,
                 max_depth_bytes: int = 16 * 1024 * 1024) -> None:
        self._client = _camera.CameraClient(url, timeout, max_frame_bytes, max_depth_bytes)

    @property
    def url(self) -> str:
        return self._client.url

    @url.setter
    def url(self, value: str) -> None:
        self._client.url = value

    @property
    def timeout(self) -> float:
        return self._client.timeout

    @timeout.setter
    def timeout(self, value: float) -> None:
        self._client.timeout = value

    @property
    def max_frame_bytes(self) -> int:
        return self._client.max_frame_bytes

    @max_frame_bytes.setter
    def max_frame_bytes(self, value: int) -> None:
        self._client.max_frame_bytes = value

    @property
    def max_depth_bytes(self) -> int:
        return self._client.max_depth_bytes

    @max_depth_bytes.setter
    def max_depth_bytes(self, value: int) -> None:
        self._client.max_depth_bytes = value

    def sources(self) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(self._client.sources))

    def health(self) -> api.CameraHealth:
        return from_wire(api.CameraHealth, _call(self._client.health))

    def select_source(self, source_id: str) -> api.CameraSourceCatalog:
        return from_wire(api.CameraSourceCatalog, _call(lambda: self._client.select_source(source_id)))

    def snapshot(self) -> bytes:
        return _call(self._client.snapshot)

    def get_frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                  timeout: float = 10.0) -> CameraFrame:
        return _call(lambda: self._client.get_frame(kind, source_id=source_id, timeout=timeout))

    def stream(self) -> CameraStream:
        return _call(self._client.stream)
