"""Primitive checks for Lite3 JSON response shapes."""
import math
from typing import Callable, Dict, List, Mapping, Optional, cast


_Check = Callable[[object, str], None]


_Fields = Mapping[str, _Check]


def _object(value: object, path: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError('{} must be a JSON object'.format(path))
    return cast(Mapping[str, object], value)


class _Shape:
    """Known wire fields and their checks, also used for record projection."""

    def __init__(self, required: _Fields, optional: Optional[_Fields] = None) -> None:
        self.required = dict(required)
        self.optional = dict(optional or {})

    def __call__(self, value: object, path: str) -> None:
        fields = _object(value, path)
        for key, check_field in self.required.items():
            field_path = path + '.' + key
            if key not in fields:
                raise ValueError('{} is required'.format(field_path))
            check_field(fields[key], field_path)
        for key, check_field in self.optional.items():
            if key in fields:
                check_field(fields[key], path + '.' + key)


def _shape(required: _Fields, optional: Optional[_Fields] = None) -> _Shape:
    return _Shape(required, optional)


def _list(check_item: _Check) -> _Check:
    def check(value: object, path: str) -> None:
        if not isinstance(value, list):
            raise ValueError('{} must be a JSON array'.format(path))
        for index, item in enumerate(cast(List[object], value)):
            check_item(item, '{}[{}]'.format(path, index))
    return check


def _nullable(check_value: _Check) -> _Check:
    def check(value: object, path: str) -> None:
        if value is not None:
            check_value(value, path)
    return check


def _choice(*choices: str) -> _Check:
    def check(value: object, path: str) -> None:
        if not isinstance(value, str) or value not in choices:
            raise ValueError('{} has an unsupported value'.format(path))
    return check


def _literal(expected: Optional[bool]) -> _Check:
    def check(value: object, path: str) -> None:
        if value is not expected:
            raise ValueError('{} must be {}'.format(path, expected))
    return check


def _boolean(value: object, path: str) -> None:
    if not isinstance(value, bool):
        raise ValueError('{} must be a boolean'.format(path))


def _string(value: object, path: str) -> None:
    if not isinstance(value, str):
        raise ValueError('{} must be a string'.format(path))


def _lease(value: object, path: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError('{} must be a nonempty string'.format(path))


def _number(value: object, path: str) -> None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value):
                return
        except OverflowError:
            pass
    raise ValueError('{} must be a finite number'.format(path))


def _integer(value: object, path: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError('{} must be an integer'.format(path))


def _positive(value: object, path: str) -> None:
    _number(value, path)
    if cast(float, value) <= 0:
        raise ValueError('{} must be positive'.format(path))


def _sign(expected: int) -> _Check:
    def check(value: object, path: str) -> None:
        _integer(value, path)
        if value != expected:
            raise ValueError('{} has an unsupported direction'.format(path))
    return check


def _positive_integer(value: object, path: str) -> None:
    _integer(value, path)
    if cast(int, value) <= 0:
        raise ValueError('{} must be positive'.format(path))


def _nominal_speed(expected: float) -> _Check:
    def check(value: object, path: str) -> None:
        _number(value, path)
        if value != expected:
            raise ValueError(path + ' has an unsupported nominal speed')
    return check


def _nonnegative_number(value: object, path: str) -> None:
    _number(value, path)
    if cast(float, value) < 0:
        raise ValueError('{} must be nonnegative'.format(path))


def _nonnegative_integer(value: object, path: str) -> None:
    _integer(value, path)
    if cast(int, value) < 0:
        raise ValueError('{} must be nonnegative'.format(path))
