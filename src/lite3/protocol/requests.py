"""Control and camera request shapes and serialization."""
import json
from typing import Dict, Mapping, Optional, Sequence


class _RequestShape:
    """The fields owned by one request route; GET has no JSON body."""

    def __init__(self, required: Sequence[str] = (), optional: Sequence[str] = (),
                 *, has_body: bool = True) -> None:
        self.required = frozenset(required)
        self.optional = frozenset(optional)
        self.has_body = has_body

    def body(self, value: Optional[Mapping[str, object]], route: str) -> Optional[Dict[str, object]]:
        if value is None:
            if self.has_body:
                raise ValueError(route + ' requires a JSON object')
            return None
        if not self.has_body or not isinstance(value, Mapping):
            raise ValueError(route + ' does not accept this request body')
        keys = set(value)
        if not self.required.issubset(keys) or keys - self.required - self.optional:
            raise ValueError(route + ' has unexpected or missing request fields')
        return dict(value)


_GET = _RequestShape(has_body=False)
_EMPTY = _RequestShape()
_LEASE_REQUEST = _RequestShape(('lease',))
_STOP_REQUEST = _RequestShape(optional=('lease',))
_MOTION_REQUEST = _RequestShape(('lease', 'seq'), ('strict',))
_IDENTIFIER_REQUEST = _RequestShape(('id',))
_DOG_ACTION_REQUEST = _RequestShape(('lease', 'seq', 'name', 'duration'), ('speed', 'timeout', 'preparation_timeout', 'strict'))
_DOG_ACTION_ITEM = _RequestShape(('name', 'duration'), ('speed', 'timeout', 'preparation_timeout'))
_REQUEST_DEFINITIONS: Dict[str, _RequestShape] = {
    'status': _GET,
    'deployment/check': _EMPTY,
    'deployment/reserve': _EMPTY,
    'speaker/status': _GET,
    'speaker/set': _RequestShape(('enabled',)),
    'speaker/query': _EMPTY,
    'control/acquire': _RequestShape(('owner',)),
    'control/heartbeat': _LEASE_REQUEST,
    'control/release': _LEASE_REQUEST,
    'control/estop': _EMPTY,
    'control/reset': _RequestShape(('revision',)),
    'dog/stand': _MOTION_REQUEST,
    'dog/stand-up': _MOTION_REQUEST,
    'dog/stand-up-if-not': _RequestShape(('lease', 'seq'), ('strict', 'prepare_for_motion')),
    'dog/lie-down': _MOTION_REQUEST,
    'dog/lie-down-if-not': _MOTION_REQUEST,
    'dog/set-autonomous': _RequestShape(('lease', 'seq', 'enabled'), ('strict',)),
    'dog/toggle-crawl': _MOTION_REQUEST,
    'dog/action': _DOG_ACTION_REQUEST,
    'dog/action/status': _IDENTIFIER_REQUEST,
    'dog/action/sequence': _RequestShape(('lease', 'seq', 'actions'), ('continue_from', 'strict')),
    'dog/velocity': _RequestShape(('lease', 'seq', 'vx', 'vy', 'yaw', 'ttl'), ('strict',)),
    'dog/stop': _STOP_REQUEST,
    'arm/jog': _RequestShape(('lease', 'seq', 'joint', 'delta', 'speed'),
                             ('acceleration', 'tolerance', 'completion_frequency', 'timeout', 'preparation_timeout', 'strict')),
    'arm/action': _RequestShape(('lease', 'seq', 'targets'),
                                ('speed', 'acceleration', 'tolerance', 'interpolation', 'completion_frequency',
                                 'timeout', 'preparation_timeout', 'strict')),
    'arm/adaptive-elasticity': _RequestShape(('lease', 'seq', 'enabled'), ('preparation_timeout', 'strict')),
    'arm/operation': _IDENTIFIER_REQUEST,
    'arm/state': _EMPTY,
    'arm/observe': _EMPTY,
    'arm/reconnect': _EMPTY,
    'arm/stop': _STOP_REQUEST,
    'camera/sources': _GET,
    'camera/healthz': _GET,
    'camera/snapshot.jpg': _GET,
    'camera/stream.mjpg': _GET,
    'camera/frame': _GET,
    'camera/frame/read': _RequestShape(('timeout',), ('kind', 'source_id')),
    'camera/frames/{id}': _GET,
    'camera/source': _IDENTIFIER_REQUEST,
    'camera/capture': _IDENTIFIER_REQUEST,
}


def request_body(route: str, value: Optional[Mapping[str, object]]) -> Optional[Dict[str, object]]:
    """Build the known body for a control or camera request."""
    if route not in _REQUEST_DEFINITIONS:
        raise ValueError('Unsupported request route: ' + route)
    body = _REQUEST_DEFINITIONS[route].body(value, route)
    if body is not None and 'strict' in body and type(body['strict']) is not bool:
        raise ValueError('strict must be a boolean')
    if body is not None and 'prepare_for_motion' in body:
        if type(body['prepare_for_motion']) is not bool or body.get('strict', True):
            raise ValueError('prepare_for_motion requires a boolean and relaxed mode')
    if body is not None and route == 'camera/frame/read' and (('kind' in body) == ('source_id' in body)):
        raise ValueError('Choose one camera kind or source ID')
    if body is not None and route == 'dog/action/sequence':
        actions = body['actions']
        if not isinstance(actions, list):
            raise ValueError(route + '.actions must be an array')
        for item in actions:
            entry = _DOG_ACTION_ITEM.body(item, route + '.actions')
            assert entry is not None
    return body


def camera_request_body(path: str, value: Optional[Mapping[str, object]]) -> Optional[Dict[str, object]]:
    route = 'camera/frames/{id}' if path.startswith('/frames/') else 'camera' + path
    return request_body(route, value)


def owned_request_body(route: str, values: Mapping[str, object], lease: str,
                       sequence: Optional[int], *, strict: bool = True) -> Dict[str, object]:
    """Attach an owner's lease and sequence after local validation."""
    if 'lease' in values or 'seq' in values:
        raise ValueError('Motion parameters cannot replace lease or sequence')
    body = dict(values, lease=lease)
    if sequence is not None:
        body['seq'] = sequence
        if not strict:
            body['strict'] = False
    result = request_body(route, body)
    assert result is not None
    # Check JSON encodability before the owner consumes the sequence number.
    json.dumps(result, allow_nan=False)
    return result
