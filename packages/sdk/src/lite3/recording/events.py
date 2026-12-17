"""Evidence shared by event logs, teaching files and MCAP channels."""
from dataclasses import fields, is_dataclass
from enum import Enum
import json
import time
from typing import Any, Dict

from lite3.sdk import CameraFrame, ControlStatus, Deg, Rad
from lite3.sdk._records import from_wire

Record = Dict[str, Any]
CAMERAS: tuple[str, ...] = ('wide_angle', 'arm', 'depth')


def data(value: Any) -> Any:
    if isinstance(value, (Deg, Rad)):
        return dict(unit='deg' if isinstance(value, Deg) else 'rad', value=value.value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, BaseException):
        return str(value)
    if is_dataclass(value):
        return {field.name: data(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, (list, tuple)):
        return [data(item) for item in value]
    if isinstance(value, dict):
        return {key: data(item) for key, item in value.items()}
    return value


def encode(value: Record) -> bytes:
    return json.dumps(value, separators=(',', ':'), allow_nan=False).encode('utf-8')


def status(engine: Any) -> Record:
    """Sample the existing cache. This path never opens a serial port."""
    try:
        snapshot = engine._observe_sync(engine._observer.status)
        return dict(status=data(from_wire(ControlStatus, snapshot)), timestamp_ns=time.time_ns())
    except Exception as error:
        return dict(error=str(error), timestamp_ns=time.time_ns())


def frame_metadata(frame: CameraFrame) -> Record:
    metadata: Record = dict(kind=frame.kind, source_id=frame.source_id, sequence=frame.sequence,
                            received_ns=frame.received_ns, age_s=frame.age_s, max_age_s=frame.max_age_s,
                            published_monotonic=frame.published_monotonic,
                            device_timestamp_ms=frame.device_timestamp_ms)
    if frame.depth is not None:
        metadata['depth'] = dict(width=frame.depth.width, height=frame.depth.height,
                                 scale=frame.depth.scale, byte_order='little', format='Z16')
    return metadata


def fresh_frame(engine: Any, kind: str, timeout: float, after: float = 0.) -> CameraFrame:
    """Wait for the first fresh frame published after the known server boundary."""
    end = time.monotonic() + timeout
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('No fresh frame before the deadline')
        frame: CameraFrame = engine.get_camera_frame(kind, timeout=remaining)
        if frame.age_s < frame.max_age_s and (not after or frame.published_monotonic >= after):
            return frame
        time.sleep(min(.02, remaining))
