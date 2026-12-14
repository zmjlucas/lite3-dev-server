"""Validation for camera wire responses."""
from typing import cast, get_args

from ._fields import _boolean, _choice, _lease, _list, _nonnegative_integer, _nonnegative_number, _nullable, _shape, _string
from .camera import CameraBackend, CameraHealth, CameraHealthStatus, CameraKind, CameraSourceCatalog


_CAMERA_SOURCE = _shape({
    'id': _lease, 'label': _string, 'device': _string,
    'backend': _choice(*get_args(CameraBackend)), 'available': _boolean,
    'error': _nullable(_string),
}, {'kind': _choice(*get_args(CameraKind)), 'usb_port': _lease})


_CAMERA_CATALOG = _shape({'sources': _list(_CAMERA_SOURCE), 'selected': _nullable(_string)})


_CAMERA_HEALTH = _shape({
    'source': _choice(*get_args(CameraBackend)), 'source_id': _nullable(_string),
    'status': _choice(*get_args(CameraHealthStatus)),
    'frame_age_s': _nullable(_nonnegative_number), 'error': _nullable(_string),
    'generation': _nonnegative_integer,
})


def camera_sources(value: object) -> CameraSourceCatalog:
    _CAMERA_CATALOG(value, 'response')
    return cast(CameraSourceCatalog, value)


def camera_health(value: object) -> CameraHealth:
    _CAMERA_HEALTH(value, 'response')
    return cast(CameraHealth, value)
