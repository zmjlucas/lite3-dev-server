"""Foxglove image channels with matching Lite3 frame provenance."""
from base64 import b64encode
from pathlib import Path
import threading
from typing import Any, Dict

from lite3.sdk import CameraFrame
from .events import Record, encode, frame_metadata


_STRING = {'type': 'string'}
_INTEGER = {'type': 'integer'}
_IMAGE = {
    'timestamp': {'type': 'object', 'properties': {'sec': _INTEGER, 'nsec': _INTEGER}},
    'frame_id': _STRING,
    'data': {'type': 'string', 'contentEncoding': 'base64'},
}
_SCHEMAS = {
    'foxglove.CompressedImage': dict(_IMAGE, format=_STRING),
    'foxglove.RawImage': dict(_IMAGE, encoding=_STRING, width=_INTEGER, height=_INTEGER, step=_INTEGER),
}


class Channels:
    def __init__(self, path: Path) -> None:
        from mcap.writer import Writer
        self._lock = threading.RLock()
        self._writer = Writer(str(path))
        self._writer.start(library='lite3.recording')
        self._schemas: Dict[str, int] = {}
        self._channels: Dict[str, int] = {}

    def write(self, topic: str, stamp: int, values: Record,
              schema: str = 'lite3.Record', sequence: int = 0) -> None:
        with self._lock:
            if schema not in self._schemas:
                shape = dict(type='object', properties=_SCHEMAS.get(schema, {}))
                self._schemas[schema] = self._writer.register_schema(schema, 'jsonschema', encode(shape))
            if topic not in self._channels:
                self._channels[topic] = self._writer.register_channel(topic, 'json', self._schemas[schema])
            self._writer.add_message(self._channels[topic], stamp, encode(values), stamp,
                                     sequence=sequence)

    def frame(self, kind: str, sample: CameraFrame, stamp: int) -> None:
        """Use one client timestamp and one frame identity for all paired channels."""
        topic = '/lite3/' + kind
        sec, nsec = divmod(stamp, 1000000000)
        common: Dict[str, Any] = dict(timestamp=dict(sec=sec, nsec=nsec), frame_id=sample.source_id or kind)
        image = dict(common, format='jpeg', data=b64encode(sample.image).decode('ascii'))
        with self._lock:
            self.write(topic + '/jpeg', stamp, image, 'foxglove.CompressedImage', sample.sequence)
            depth = sample.depth
            if depth is not None:
                z16 = dict(common, width=depth.width, height=depth.height, encoding='mono16',
                           step=depth.width * 2, data=b64encode(depth.data).decode('ascii'))
                self.write(topic + '/z16', stamp, z16, 'foxglove.RawImage', sample.sequence)
            self.write(topic + '/meta', stamp, frame_metadata(sample), 'lite3.Frame', sample.sequence)

    def close(self) -> None:
        with self._lock:
            self._writer.finish()  # type: ignore[no-untyped-call]
