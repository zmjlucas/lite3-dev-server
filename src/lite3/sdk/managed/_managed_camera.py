"""Camera calls that share the managed client's close lifecycle."""
import threading
import time
from typing import Callable, Optional, TypeVar

from .._camera import CameraClient, CameraClientError, CameraFrame
from lite3.protocol.wire import CameraKind, CameraSourceCatalog


_Result = TypeVar('_Result')


class ManagedCamera:
    _camera: CameraClient
    _condition: threading.Condition
    _camera_active: int
    _closed: bool

    def _camera_call(self, operation: Callable[[], _Result]) -> _Result:
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
            self._camera_active += 1
        try:
            return operation()
        finally:
            with self._condition:
                self._camera_active -= 1
                self._condition.notify_all()

    def get_camera_frame(self, kind: Optional[CameraKind] = None, *, source_id: Optional[str] = None,
                         timeout: float = 10.0, _deadline: Optional[float] = None) -> CameraFrame:
        """Read a camera without changing the viewer's selected source."""
        def read() -> CameraFrame:
            if _deadline is None:
                return self._camera.get_frame(kind, source_id=source_id, timeout=timeout)
            remaining = _deadline - time.monotonic()
            if remaining <= 0:
                raise CameraClientError('Timed out waiting for the camera frame')
            return self._camera.get_frame(kind, source_id=source_id, timeout=remaining)
        return self._camera_call(read)

    def camera_sources(self) -> CameraSourceCatalog:
        """Read the camera source catalog."""
        return self._camera_call(self._camera.sources)
