"""SDK control preflight."""
from typing import Optional

from . import api, _preflight
from ._public_types import MotionParameters, _parameters
from ._records import from_wire, to_wire


def check_preflight(status: api.ControlStatus, operation: api.MotionOperation, target: api.TargetTransport, *,
                    owns_lease: bool = False, parameters: Optional[MotionParameters] = None) -> api.PreflightResult:
    if not isinstance(status, api.ControlStatus):
        raise TypeError('status must be a ControlStatus dataclass')
    return from_wire(api.PreflightResult, _preflight.check_preflight(
        to_wire(status), operation, target, owns_lease=owns_lease, parameters=_parameters(parameters)))
