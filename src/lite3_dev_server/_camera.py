"""Synchronous camera HTTP v1 client; Python 3.8+, standard library only."""
from email.message import Message
from dataclasses import dataclass
from http.client import HTTPException, HTTPMessage, HTTPResponse, IncompleteRead
import json
import logging
import math
import re
import struct
import time
from types import TracebackType
from typing import Callable, Dict, Iterator, Literal, Mapping, NoReturn, Optional, Type, TypeVar, Union, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import _records
from ._diagnostics import diagnose_http_error
from ._logging import safe_log
from ._wire import CAMERA_PROTOCOL_HEADER, CAMERA_PROTOCOL_VERSION, CameraHealth, CameraKind, CameraSourceCatalog
from ._client import _NoRedirect, _parse_json_float, _unique_json_object


_Reply = TypeVar('_Reply')
_LOGGER = logging.getLogger('lite3_dev_server.http')
_HTTPResponse = Union[HTTPResponse, HTTPError]
_FAILURES = (URLError, OSError, HTTPException, ValueError, RecursionError)
_MAX_JSON = 65536
_MAX_HEADERS = 8192


class _CameraKindMismatch(Exception):
    """The current capture belongs to another named camera."""


class _CaptureNotActive(Exception):
    """A source-addressed capture has not started or its identity changed."""


def _response_status(response: _HTTPResponse) -> int:
    # HTTPError.status delegates to its body on Python 3.8.
    return response.code if isinstance(response, HTTPError) else response.status


class CameraClientError(RuntimeError):
    """Camera HTTP, transport or response validation failure."""

    status: Optional[int]

    def __init__(self, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


class CameraFrameUnavailable(CameraClientError):
    """The server has no usable frame; inspect health for the state and reason."""

    health: CameraHealth

    def __init__(self, health: CameraHealth) -> None:
        super().__init__(health['error'] or 'Camera frame unavailable: ' + health['status'], 503)
        self.health = health


@dataclass(frozen=True)
class DepthFrame:
    """Color-aligned little-endian Z16 samples and their scale in meters per unit."""

    data: bytes
    width: int
    height: int
    scale: float

    def distance_m(self, x: int, y: int) -> Optional[float]:
        """Return depth in meters, or None when this pixel has no measurement."""
        if (isinstance(x, bool) or not isinstance(x, int) or isinstance(y, bool) or
                not isinstance(y, int) or not 0 <= x < self.width or not 0 <= y < self.height):
            raise IndexError('Depth pixel is outside the image')
        value = struct.unpack_from('<H', self.data, 2 * (y * self.width + x))[0]
        return value * self.scale if value else None


@dataclass(frozen=True)
class CameraFrame:
    """One camera image, with paired depth when the source is a depth camera."""

    image: bytes
    kind: Optional[CameraKind]
    source_id: Optional[str]
    depth: Optional[DepthFrame] = None


def _single_header(headers: Message, name: str) -> str:
    values = headers.get_all(name, [])
    if len(values) != 1:
        raise ValueError('Expected one ' + name + ' header')
    return str(values[0]).strip(' \t')


def _content_type(headers: Message, expected: str) -> None:
    _single_header(headers, 'Content-Type')
    if headers.get_content_type() != expected:
        raise ValueError('Expected ' + expected + ' response')


def _read_bounded(response: _HTTPResponse, maximum: int) -> bytes:
    expected = None
    if response.headers.get_all('Content-Length') is not None:
        length = _single_header(response.headers, 'Content-Length')
        if not re.fullmatch(r'[0-9]+', length) or int(length) > maximum:
            raise ValueError('Invalid or oversized camera Content-Length')
        expected = int(length)
    data = bytearray()
    while len(data) <= maximum:
        chunk = response.read(min(65536, maximum + 1 - len(data)))
        if not chunk:
            if expected is not None and len(data) != expected:
                raise IncompleteRead(bytes(data), expected - len(data))
            return bytes(data)
        data.extend(chunk)
    raise ValueError('Camera response exceeds the size limit')


def _read_json(response: _HTTPResponse) -> object:
    _content_type(response.headers, 'application/json')
    raw = _read_bounded(response, _MAX_JSON)
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_json_object,
                      parse_constant=_parse_json_float, parse_float=_parse_json_float)


def _raise_rejection(value: object, status: int, frame: bool = False) -> NoReturn:
    if frame and status == 503 and isinstance(value, dict) and 'status' in value:
        health = _records.camera_health(value)
        if health['status'] == 'live':
            raise ValueError('Unavailable camera response claims a live frame')
        raise CameraFrameUnavailable(health)
    raise CameraClientError(_records.error_response(value)['error'], status)


class CameraStream(Iterator[bytes]):
    """An open MJPEG response. Use with, or call close() after an early break.

    A normal multipart terminator ends iteration and closes the response. Capture
    failure, staleness and source switching can all end a stream; inspect health()
    and explicitly open another stream when appropriate. No automatic reconnect.
    Each iterator is intended for consumption by one thread.
    """

    def __init__(self, response: _HTTPResponse, boundary: bytes, max_frame_bytes: int,
                 *, origin: Optional[str] = None) -> None:
        self._response = response
        self._origin = origin
        self._boundary = b'--' + boundary
        self._max_frame_bytes = max_frame_bytes
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._response.close()

    def __enter__(self) -> 'CameraStream':
        return self

    def __exit__(self, exception_type: Optional[Type[BaseException]],
                 exception: Optional[BaseException], traceback: Optional[TracebackType]) -> Literal[False]:
        self.close()
        return False

    def __iter__(self) -> 'CameraStream':
        return self

    def _line(self, maximum: int) -> bytes:
        line = self._response.readline(maximum + 1)
        if len(line) > maximum or not line.endswith(b'\r\n'):
            raise ValueError('Truncated or oversized MJPEG header')
        return line

    def _read_exact(self, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = self._response.read(size - len(data))
            if not chunk:
                raise IncompleteRead(bytes(data), size - len(data))
            data.extend(chunk)
        return bytes(data)

    def __next__(self) -> bytes:
        if self._closed:
            raise StopIteration
        try:
            line = self._line(_MAX_HEADERS)
            if line == self._boundary + b'--\r\n':
                self.close()
                raise StopIteration
            if line != self._boundary + b'\r\n':
                raise ValueError('Invalid MJPEG boundary')
            headers = HTTPMessage()
            remaining = _MAX_HEADERS
            while True:
                line = self._line(remaining)
                remaining -= len(line)
                if line == b'\r\n':
                    break
                name, separator, value = line[:-2].partition(b':')
                if not separator or re.fullmatch(rb'[!#$%&\'*+.^_`|~0-9A-Za-z-]+', name) is None:
                    raise ValueError('Invalid MJPEG part header')
                headers.add_header(name.decode('ascii'), value.decode('ascii').strip(' \t'))
            _content_type(headers, 'image/jpeg')
            length = _single_header(headers, 'Content-Length')
            if not re.fullmatch(r'[0-9]+', length) or not 0 < int(length) <= self._max_frame_bytes:
                raise ValueError('Invalid or oversized MJPEG frame length')
            frame = self._read_exact(int(length))
            if self._read_exact(2) != b'\r\n':
                raise ValueError('Invalid MJPEG frame terminator')
            return frame
        except _FAILURES as error:
            self.close()
            diagnose_http_error(self._origin, error)
            raise CameraClientError('Camera stream failed: ' + str(error),
                                    _response_status(self._response)) from None


class CameraClient:
    """Explicit camera calls, independent of robot control ownership.

    timeout bounds blocking socket operations, including stream reads. It is
    finite, positive and at most 10 seconds. max_frame_bytes bounds each JPEG;
    max_depth_bytes independently bounds raw depth (both default to 16 MiB).
    JPEG bytes are delivered directly for application decoding.
    """

    def __init__(self, url: str, timeout: float = 5.0, max_frame_bytes: int = 16 * 1024 * 1024,
                 max_depth_bytes: int = 16 * 1024 * 1024) -> None:
        parsed = urlsplit(url)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or
                '?' in url or '#' in url or parsed.path not in ('', '/')):
            raise ValueError('url must be an HTTP(S) server origin without credentials, query or path')
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or
                not math.isfinite(timeout) or not 0 < timeout <= 10):
            raise ValueError('timeout must be finite, positive and at most 10 seconds')
        if isinstance(max_frame_bytes, bool) or not isinstance(max_frame_bytes, int) or max_frame_bytes <= 0:
            raise ValueError('max_frame_bytes must be a positive integer')
        if isinstance(max_depth_bytes, bool) or not isinstance(max_depth_bytes, int) or max_depth_bytes <= 0:
            raise ValueError('max_depth_bytes must be a positive integer')
        self.url = url.rstrip('/')
        self.timeout = float(timeout)
        self.max_frame_bytes = max_frame_bytes
        self.max_depth_bytes = max_depth_bytes
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())
        self._source_ids: Dict[CameraKind, str] = {}

    def _open(self, path: str, accept: str,
              body: Optional[Mapping[str, object]] = None,
              request_timeout: Optional[float] = None) -> _HTTPResponse:
        response: Optional[_HTTPResponse] = None
        try:
            body = _records.camera_request_body(path, body)
            safe_log(_LOGGER, logging.DEBUG, 'Camera request %s %s', 'POST' if body is not None else 'GET', path)
            headers = {'Accept': accept}
            data = None
            if body is not None:
                headers['Content-Type'] = 'application/json'
                data = json.dumps(body, allow_nan=False).encode('utf-8')
            request = Request(self.url + path, data=data, headers=headers)
            try:
                response = cast(HTTPResponse, self._opener.open(
                    request, timeout=self.timeout if request_timeout is None else request_timeout))
            except HTTPError as rejected:
                response = rejected
            if _single_header(response.headers, CAMERA_PROTOCOL_HEADER) != CAMERA_PROTOCOL_VERSION:
                raise ValueError('Unsupported Lite3 camera protocol version')
            safe_log(_LOGGER, logging.DEBUG, 'Camera request %s returned HTTP %s', path, _response_status(response))
            return response
        except _FAILURES as error:
            diagnose_http_error(self.url, error)
            status = _response_status(response) if response is not None else None
            if response is not None:
                response.close()
            raise CameraClientError('Camera request failed: ' + str(error), status) from None

    def _json(self, path: str, validate: Callable[[object], _Reply],
              body: Optional[Mapping[str, object]] = None) -> _Reply:
        with self._open(path, 'application/json', body) as response:
            status = _response_status(response)
            try:
                value = _read_json(response)
                if path == '/healthz' and status == 503:
                    health = _records.camera_health(value)
                    if health['status'] == 'live':
                        raise ValueError('Unavailable camera response claims a live frame')
                elif status != 200:
                    _raise_rejection(value, status)
                return validate(value)
            except _FAILURES as error:
                if status == 200:
                    diagnose_http_error(self.url, error)
                raise CameraClientError('Invalid camera response: ' + str(error), status) from None

    def sources(self) -> CameraSourceCatalog:
        """Read the catalog, including unavailable devices and their reasons."""
        return self._json('/sources', _records.camera_sources)

    def health(self) -> CameraHealth:
        """Return live, starting, stale or error health, including HTTP 503 health."""
        return self._json('/healthz', _records.camera_health)

    def select_source(self, source_id: str) -> CameraSourceCatalog:
        """Select the default camera for ALL viewers using an ID from sources().

        Capture starts asynchronously; health() reports readiness after selection.
        Device availability is checked by the server on every explicit request.
        """
        if not isinstance(source_id, str) or not 1 <= len(source_id) <= 128:
            raise ValueError('Select a camera id from the current source list (1 to 128 characters)')
        catalog = self._json('/source', _records.camera_sources, {'id': source_id})
        selected = next((source for source in catalog['sources'] if source['id'] == source_id), None)
        if selected is not None:
            kind = selected.get('kind')
            if kind in ('wide_angle', 'arm', 'depth'):
                self._source_ids[kind] = source_id
        return catalog

    def _image_response(self, path: str, content_type: str,
                        request_timeout: Optional[float] = None) -> _HTTPResponse:
        response = self._open(path, content_type, request_timeout=request_timeout)
        try:
            if path == '/frame' and _response_status(response) == 404:
                raise CameraClientError('Named camera frames require a server update', 404)
            if path.startswith('/frames/') and _response_status(response) == 404:
                raise _CaptureNotActive()
            if _response_status(response) != 200:
                _raise_rejection(_read_json(response), _response_status(response), frame=True)
            _content_type(response.headers, content_type)
            return response
        except BaseException as error:
            response.close()
            if isinstance(error, _FAILURES):
                if _response_status(response) == 200:
                    diagnose_http_error(self.url, error)
                raise CameraClientError('Invalid camera response: ' + str(error),
                                        _response_status(response)) from None
            raise

    def snapshot(self) -> bytes:
        """Read one JPEG; raise CameraFrameUnavailable with health when absent."""
        with self._image_response('/snapshot.jpg', 'image/jpeg') as response:
            try:
                frame = _read_bounded(response, self.max_frame_bytes)
                if not frame:
                    raise ValueError('Empty JPEG snapshot')
                return frame
            except _FAILURES as error:
                diagnose_http_error(self.url, error)
                raise CameraClientError('Camera snapshot failed: ' + str(error),
                                        _response_status(response)) from None

    def _frame(self, expected_kind: CameraKind, source_id: Optional[str] = None,
               request_timeout: Optional[float] = None) -> CameraFrame:
        path = '/frame' if source_id is None else '/frames/' + quote(source_id, safe='')
        with self._image_response(path, 'application/x-lite3-camera-frame', request_timeout) as response:
            try:
                kind_text = _single_header(response.headers, 'X-Camera-Kind')
                if kind_text not in ('', 'wide_angle', 'arm', 'depth'):
                    raise ValueError('Unknown camera kind')
                if kind_text != expected_kind:
                    raise _CameraKindMismatch()
                kind = cast(Optional[CameraKind], kind_text or None)
                response_source_id = _single_header(response.headers, 'X-Camera-Source-Id') or None
                if source_id is not None and response_source_id != source_id:
                    raise ValueError('Camera source identity changed')
                length = _single_header(response.headers, 'X-Camera-Image-Length')
                if not re.fullmatch(r'[0-9]{1,10}', length):
                    raise ValueError('Invalid image length')
                image_length = int(length)
                if not 0 < image_length <= self.max_frame_bytes:
                    raise ValueError('Invalid or oversized image')
                data = _read_bounded(response, self.max_frame_bytes + self.max_depth_bytes)
                if len(data) < image_length:
                    raise ValueError('Truncated image')
                raw_depth = data[image_length:]
                names = ('X-Camera-Depth-Width', 'X-Camera-Depth-Height', 'X-Camera-Depth-Scale')
                present = [response.headers.get_all(name) is not None for name in names]
                depth = None
                if any(present):
                    width_text, height_text, scale_text = (_single_header(response.headers, name) for name in names)
                    if not re.fullmatch(r'[0-9]{1,8}', width_text) or not re.fullmatch(r'[0-9]{1,8}', height_text):
                        raise ValueError('Invalid depth dimensions')
                    width, height, scale = int(width_text), int(height_text), float(scale_text)
                    if (not width or not height or not math.isfinite(scale) or scale <= 0 or
                            width * height * 2 != len(raw_depth) or len(raw_depth) > self.max_depth_bytes):
                        raise ValueError('Invalid depth frame')
                    depth = DepthFrame(raw_depth, width, height, scale)
                elif raw_depth:
                    raise ValueError('Unexpected bytes after camera image')
                return CameraFrame(data[:image_length], kind, response_source_id, depth)
            except _FAILURES as error:
                diagnose_http_error(self.url, error)
                raise CameraClientError('Invalid camera frame: ' + str(error),
                                        _response_status(response)) from None

    @staticmethod
    def _require_depth(frame: CameraFrame) -> CameraFrame:
        if frame.kind == 'depth' and frame.depth is None:
            raise CameraClientError('Depth data is unavailable; check the RealSense configuration and server logs')
        return frame

    def _activate_source(self, source_id: str) -> None:
        try:
            self._json('/capture', _records.camera_sources, {'id': source_id})
        except CameraClientError as error:
            if error.status == 404:
                raise CameraClientError('Concurrent camera frames require a server update', 404) from None
            raise

    def get_frame(self, kind: CameraKind, *, timeout: float = 10.0) -> CameraFrame:
        """Get a named frame, starting and reusing its independent capture.

        timeout bounds the wait for a newly activated camera to start. Socket
        operations retain this client's own timeout. Viewer selection is unchanged.
        """
        if kind not in ('wide_angle', 'arm', 'depth'):
            raise ValueError('Camera kind must be wide_angle, arm, or depth')
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or
                not math.isfinite(timeout) or not 0 < timeout <= 60):
            raise ValueError('Camera startup timeout must be finite, positive and at most 60 seconds')
        source_id = self._source_ids.get(kind)
        if source_id is not None:
            try:
                return self._require_depth(self._frame(kind, source_id))
            except _CaptureNotActive:
                self._source_ids.pop(kind, None)
                source_id = None
            except _CameraKindMismatch:
                raise CameraClientError('Camera source returned a different kind') from None
            except CameraFrameUnavailable as error:
                if error.health['source_id'] != source_id:
                    raise CameraClientError('Camera source identity changed') from None
                if error.health['status'] != 'starting':
                    try:
                        self._activate_source(source_id)
                    except CameraClientError as activation_error:
                        if activation_error.status != 400:
                            raise
                        self._source_ids.pop(kind, None)
                        source_id = None
        if source_id is None:
            try:
                frame = self._frame(kind)
            except (CameraFrameUnavailable, _CameraKindMismatch):
                frame = None
            if frame is not None:
                if frame.source_id is not None:
                    self._source_ids[kind] = frame.source_id
                return self._require_depth(frame)

            catalog = self.sources()
            matches = [source for source in catalog['sources'] if source.get('kind') == kind]
            available = [source for source in matches if source['available']]
            if len(available) > 1:
                raise CameraClientError('Multiple {} cameras found; select one explicitly'.format(kind))
            if not available:
                reason = next((source['error'] for source in matches if source['error']), None)
                raise CameraClientError(reason or 'No available {} camera was found'.format(kind))
            source = available[0]
            if kind == 'depth' and source['backend'] != 'realsense':
                raise CameraClientError('Depth data requires the RealSense backend on the server')
            source_id = source['id']
            self._activate_source(source_id)
            self._source_ids[kind] = source_id

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CameraClientError('Timed out waiting for the {} camera to start'.format(kind))
            try:
                frame = self._frame(kind, source_id, request_timeout=min(self.timeout, remaining))
            except _CaptureNotActive:
                # The initially unidentified capture may have resolved to another source.
                self._activate_source(source_id)
            except _CameraKindMismatch:
                raise CameraClientError('Camera source returned a different kind') from None
            except CameraFrameUnavailable as error:
                if error.health['source_id'] != source_id:
                    raise CameraClientError('Camera source identity changed') from None
                if error.health['status'] != 'starting':
                    raise
            except CameraClientError:
                if time.monotonic() >= deadline:
                    raise CameraClientError('Timed out waiting for the {} camera to start'.format(kind)) from None
                raise
            else:
                if time.monotonic() >= deadline:
                    raise CameraClientError('Timed out waiting for the {} camera to start'.format(kind))
                return self._require_depth(frame)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CameraClientError('Timed out waiting for the {} camera to start'.format(kind))
            time.sleep(min(.05, remaining))

    def stream(self) -> CameraStream:
        """Open an MJPEG iterator. Use ``with camera.stream() as frames: ...``."""
        response = self._image_response('/stream.mjpg', 'multipart/x-mixed-replace')
        try:
            parameters = response.headers.get_params() or []
            boundaries = [value for name, value in parameters if name.lower() == 'boundary']
            if len(boundaries) != 1 or not isinstance(boundaries[0], str):
                raise ValueError('Expected one MJPEG boundary parameter')
            boundary = boundaries[0].encode('ascii')
            if (not re.fullmatch(rb"[0-9A-Za-z'()+_,./:=? -]{1,70}", boundary) or
                    boundary.endswith(b' ')):
                raise ValueError('Invalid MJPEG boundary parameter')
            return CameraStream(response, boundary, self.max_frame_bytes, origin=self.url)
        except BaseException as error:
            response.close()
            if isinstance(error, _FAILURES):
                raise CameraClientError('Invalid camera stream: ' + str(error),
                                        _response_status(response)) from None
            raise
