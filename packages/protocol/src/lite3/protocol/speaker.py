"""Wire records and validation for speaker commands."""
from typing import Optional, TypedDict, cast

from ._fields import _boolean, _literal, _nonnegative_number, _nullable, _shape


class SpeakerStatus(TypedDict):
    enabled: Optional[bool]
    age_s: Optional[float]


class SpeakerSent(TypedDict):
    sent: bool


_SPEAKER_STATUS = _shape({'enabled': _nullable(_boolean), 'age_s': _nullable(_nonnegative_number)})
_SPEAKER_SENT = _shape({'sent': _literal(True)})


def speaker_status(value: object) -> SpeakerStatus:
    _SPEAKER_STATUS(value, 'response')
    result = cast(SpeakerStatus, value)
    if (result['enabled'] is None) != (result['age_s'] is None):
        raise ValueError('Speaker state and age must be available together')
    return result


def speaker_sent(value: object) -> SpeakerSent:
    _SPEAKER_SENT(value, 'response')
    return cast(SpeakerSent, value)
