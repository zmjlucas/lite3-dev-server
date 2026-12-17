"""Verification evidence shared by the control writer and SDK."""
from enum import Enum
from typing import Mapping, Optional


class ReasonCode(str, Enum):
    """Machine-readable causes for action and sequence results."""

    DOG_UNBALANCED = 'dog_unbalanced'
    DOG_NOT_STANDING = 'dog_not_standing'
    FEEDBACK_UNAVAILABLE = 'feedback_unavailable'
    TARGET_OUTSIDE_TOLERANCE = 'target_outside_tolerance'
    COMMAND_CONSTRUCTION_FAILED = 'command_construction_failed'
    INCOMPLETE_COMMAND = 'incomplete_command'
    TRANSPORT_ERROR = 'transport_error'
    PREPARATION_TIMEOUT = 'preparation_timeout'
    ACTION_TIMEOUT = 'action_timeout'
    CONTROL_UNAVAILABLE = 'control_unavailable'
    OUTCOME_UNKNOWN = 'outcome_unknown'
    CANCELLED = 'cancelled'


REASON_CODES = frozenset(code.value for code in ReasonCode)


class Decision(Enum):
    PROCEED = 'proceed'
    WARN = 'warn'
    VERIFICATION_FAILED = 'verification_failed'
    EXECUTION_FAILED = 'execution_failed'
    CANCELLED = 'cancelled'


def decide(phase: str, cause: Optional[ReasonCode], strict: bool) -> Decision:
    """Only a completed command can continue past a failed observation."""
    if cause == ReasonCode.DOG_UNBALANCED:
        return Decision.EXECUTION_FAILED
    if phase == 'cancelled':
        return Decision.CANCELLED
    if ((phase == 'failed' and cause == ReasonCode.TARGET_OUTSIDE_TOLERANCE)
            or (phase in ('completed', 'commanded_unverified') and cause == ReasonCode.FEEDBACK_UNAVAILABLE)):
        return Decision.VERIFICATION_FAILED if strict else Decision.WARN
    if phase in ('completed', 'commanded_unverified') and cause is None:
        return Decision.PROCEED
    return Decision.EXECUTION_FAILED


def reason_code(phase: str, code: Optional[str] = None, *, preparing: bool = False) -> Optional[ReasonCode]:
    """Preserve the device cause and classify failures before device acknowledgement."""
    if code and code in REASON_CODES:
        return ReasonCode(code)
    if phase == 'timed_out':
        return ReasonCode.PREPARATION_TIMEOUT if preparing else ReasonCode.ACTION_TIMEOUT
    return {'cancelled': ReasonCode.CANCELLED, 'unknown': ReasonCode.OUTCOME_UNKNOWN,
            'fault': ReasonCode.CONTROL_UNAVAILABLE, 'failed': ReasonCode.INCOMPLETE_COMMAND}.get(phase)


def balance_lost(feedback: Mapping[str, object]) -> bool:
    return bool(feedback.get('balance_lost') or
                (feedback.get('fresh') and feedback.get('balanced') is False))


def feedback_missing(feedback: Mapping[str, object]) -> bool:
    """A known balance loss takes precedence over an expired sample."""
    return not balance_lost(feedback) and not (feedback.get('fresh') and feedback.get('observed'))
