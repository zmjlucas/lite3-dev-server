"""Camera calls that share the managed client's close lifecycle."""
import threading
import time
from typing import Callable, Optional, TypeVar

from .._camera import CameraClient, CameraClientError, CameraFrame, _camera_selection, _camera_timeout
from .._client import DevClientError
from lite3.protocol.wire import CameraKind, CameraSourceCatalog


_Result = TypeVar('_Result')


class ManagedCamera:
    _camera: CameraClient
    _condition: threading.Condition
    _camera_active: int
    _closed: bool

    def _check_compatibility(self, timeout: Optional[float] = None) -> None:
        raise NotImplementedError

    def _camera_call(self, operation: Callable[[], _Result], *, deadline: Optional[float] = None) -> _Result:
        with self._condition:
            if self._closed:
                raise RuntimeError('Managed client is closed')
            self._camera_active += 1
        try:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise CameraClientError('Timed out waiting for the camera frame')
            try:
                self._check_compatibility(timeout=remaining)
            except DevClientError as error:
                if (error.code != 'incompatible_version' and deadline is not None
                        and time.monotonic() >= deadline):
                    raise CameraClientError('Timed out waiting for the camera frame') from error
                raise
            return operation()
        finally:
            with self._condition:
                self._camera_active -= 1
                self._condition.notify_all()

    def get_camera_frame(self, kind: Optional[CameraKind] = None, *, source_id: Optional[str] = None,
                         timeout: float = 10.0, _deadline: Optional[float] = None) -> CameraFrame:
        """Read a camera without changing the viewer's selected source."""
        _camera_selection(kind, source_id)
        deadline = time.monotonic() + _camera_timeout(timeout) if _deadline is None else _deadline

        def read() -> CameraFrame:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CameraClientError('Timed out waiting for the camera frame')
            return self._camera.get_frame(kind, source_id=source_id, timeout=remaining)
        return self._camera_call(read, deadline=deadline)

    def camera_sources(self) -> CameraSourceCatalog:
        """Read the camera source catalog."""
        return self._camera_call(self._camera.sources)
