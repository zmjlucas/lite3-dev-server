"""Common wire records for Lite3."""
from typing import Dict, List, Literal, Optional, TypedDict, Union


PROTOCOL_HEADER = 'X-Lite3-Dev-Protocol'


PROTOCOL_VERSION = '12'


CAMERA_PROTOCOL_HEADER = 'X-Lite3-Camera-Protocol'


CAMERA_PROTOCOL_VERSION = '2'


class _OptionalErrorCode(TypedDict, total=False):
    code: str


class ErrorResponse(_OptionalErrorCode):
    """HTTP error envelope. A semantic code, when present, is stable across messages."""

    error: str


Environment = Literal['dev', 'dist']


ControlMode = Literal['disabled', 'readonly', 'hardware']


TargetTransport = Literal['hardware']


MotionOperation = Literal['acquire', 'dog/stand', 'dog/stand-up', 'dog/stand-up-if-not',
                          'dog/lie-down', 'dog/lie-down-if-not', 'dog/toggle-crawl',
                          'dog/velocity', 'dog/action', 'arm/jog', 'arm/action', 'arm/adaptive-elasticity']


class AcquireRequest(TypedDict):
    owner: str


class LeaseRequest(TypedDict):
    lease: str


class _MotionFields(LeaseRequest):
    seq: int


class MotionRequest(_MotionFields, total=False):
    strict: bool


class StopRequest(TypedDict, total=False):
    lease: str


class ResetRequest(TypedDict):
    revision: str
