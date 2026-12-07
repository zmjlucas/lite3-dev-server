"""Outcome flags and continuation policies for managed sequences."""

from dataclasses import dataclass
from enum import Enum, IntFlag
from typing import Union


class SequenceOutcome(IntFlag):
    COMPLETED = 1
    COMMANDED_OUT_OF_TOLERANCE = 2
    COMMANDED_UNVERIFIED = 4
    FAULT = 8
    CANCELLED = 16


class SequenceStatus(str, Enum):
    """State of the sequence itself, separate from its action outcomes."""

    FINISHED = 'finished'
    STOPPED_BY_POLICY = 'stopped_by_policy'
    INTERRUPTED = 'interrupted'
    TIMED_OUT = 'timed_out'
    FAILED = 'failed'
    INDETERMINATE = 'indeterminate'


COMPLETED = SequenceOutcome.COMPLETED
COMMANDED_OUT_OF_TOLERANCE = SequenceOutcome.COMMANDED_OUT_OF_TOLERANCE
COMMANDED_UNVERIFIED = SequenceOutcome.COMMANDED_UNVERIFIED
FAULT = SequenceOutcome.FAULT
CANCELLED = SequenceOutcome.CANCELLED

_OUTCOMES = {
    'completed': COMPLETED,
    'commanded_out_of_tolerance': COMMANDED_OUT_OF_TOLERANCE,
    'commanded_unverified': COMMANDED_UNVERIFIED,
    'fault': FAULT,
    'cancelled': CANCELLED,
}
_ALL_OUTCOMES = COMPLETED | COMMANDED_OUT_OF_TOLERANCE | COMMANDED_UNVERIFIED | FAULT | CANCELLED


@dataclass(frozen=True)
class _Policy:
    outcomes: SequenceOutcome

    def __post_init__(self) -> None:
        if not isinstance(self.outcomes, SequenceOutcome) or int(self.outcomes) & ~int(_ALL_OUTCOMES):
            raise ValueError('outcomes must contain sequence outcome flags')

    def allows(self, phase: str) -> bool:
        outcome = _OUTCOMES.get(phase)
        if outcome is None:
            return False
        selected = bool(self.outcomes & outcome)
        return selected if isinstance(self, Allow) else not selected


class Allow(_Policy):
    """Continue only after the selected action outcomes."""


class Disallow(_Policy):
    """Stop after the selected action outcomes."""


SequencePolicy = Union[Allow, Disallow]
_DEFAULT_POLICY = Disallow(CANCELLED | FAULT)
