"""Validate SDK motion parameters."""
import sys
from typing import Optional

if sys.version_info >= (3, 9):
    from typing import Annotated
else:
    from typing_extensions import Annotated

from . import api, _validation
from ._records import DEFAULT_JOG_SPEED, from_wire, joint_to_wire, to_wire
from .limits import ValueRange as _Ranged


def validate_dog_action(name: api.DogActionName,
                        speed: Optional[Annotated[float, _Ranged(0.0, 1.0)]] = None,
                        duration: float = 1., *, capabilities: Optional[api.DogCapabilities] = None,
                        limits: Optional[api.VelocityLimits] = None) -> api.Velocity:
    """Validate an action and return its signed velocity.

    Args:
        speed: Translation speed is 0 to 1 m/s, inclusive. Turn speed is
            0 to 0.3 rad/s. Defaults are 0.1 m/s and 0.2 rad/s.
    """
    if capabilities is not None and not isinstance(capabilities, api.DogCapabilities):
        raise TypeError('capabilities must be a DogCapabilities dataclass')
    if limits is not None and not isinstance(limits, api.VelocityLimits):
        raise TypeError('limits must be a VelocityLimits dataclass')
    return from_wire(api.Velocity, _validation.validate_dog_action(
        name, speed, duration, capabilities=to_wire(capabilities), limits=to_wire(limits)))


def validate_velocity(vx: Annotated[float, _Ranged(-1.0, 1.0)] = 0., vy: float = 0.,
                      yaw: float = 0., ttl: float = .3, *,
                      limits: Optional[api.VelocityLimits] = None) -> None:
    """Validate raw velocity.

    Args:
        vx: Forward velocity from -1 to 1 m/s, inclusive.
    """
    if limits is not None and not isinstance(limits, api.VelocityLimits):
        raise TypeError('limits must be a VelocityLimits dataclass')
    _validation.validate_velocity(vx, vy, yaw, ttl, limits=to_wire(limits))


def validate_arm_jog(joint: api.ArmJoint, delta: float,
                     speed: Annotated[float, _Ranged(0.0, 360.0, lo_inclusive=False,
                                                     hi_inclusive=False)] = DEFAULT_JOG_SPEED, *,
                     capabilities: Optional[api.ArmCapabilities] = None,
                     position_deg: Optional[api.ArmPosition] = None) -> None:
    """Validate a fully named joint and numeric degree-based jog limits.

    Args:
        speed: Greater than 0 and less than 360 degrees per second.
    """
    if capabilities is not None and not isinstance(capabilities, api.ArmCapabilities):
        raise TypeError('capabilities must be an ArmCapabilities dataclass')
    if position_deg is not None and not isinstance(position_deg, api.ArmPosition):
        raise TypeError('position_deg must be an ArmPosition dataclass')
    _validation.validate_arm_jog(joint_to_wire(joint), delta, speed,
                                 capabilities=to_wire(capabilities), position_deg=to_wire(position_deg))
