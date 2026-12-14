"""Public sequence status, independent of individual action outcomes."""
from enum import Enum


class SequenceStatus(str, Enum):
    FINISHED = 'finished'
    INTERRUPTED = 'interrupted'
    TIMED_OUT = 'timed_out'
    FAILED = 'failed'
    INDETERMINATE = 'indeterminate'
