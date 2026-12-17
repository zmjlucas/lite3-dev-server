"""Named frame reads and streams. No viewer selection is changed."""
import asyncio
import time
from typing import cast, Any, AsyncIterator, Optional

from .. import api
from .._public_types import CameraFrame


class Camera:
    def __init__(self, robot: Any) -> None:
        self._robot = robot

    async def sources(self) -> api.CameraSourceCatalog:
        return cast(api.CameraSourceCatalog, await self._robot._camera_sources())

    async def frame(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                    timeout: float = 10.) -> CameraFrame:
        return cast(CameraFrame, await self._robot._get_camera_frame(kind, source_id=source_id, timeout=timeout))

    async def stream(self, kind: Optional[api.CameraKind] = None, *, source_id: Optional[str] = None,
                     fps: float = 15.) -> AsyncIterator[CameraFrame]:
        if not 0 < fps <= 120:
            raise ValueError('FPS must be in (0,120]')
        last = None
        while True:
            start = time.monotonic()
            frame = await self.frame(kind, source_id=source_id)
            key = (frame.source_id, frame.sequence, frame.published_monotonic)
            if key != last:
                last = key
                yield frame
            await asyncio.sleep(max(0., start + 1 / fps - time.monotonic()))
