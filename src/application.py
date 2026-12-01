"""Coordinate control operations and arm observations independently of HTTP."""
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING or not __package__:
    from control import controlError
else:
    from .control import controlError

if TYPE_CHECKING:
    from typing import Any, Optional, Union
    from arm_gateway import armGateway
    from arm_motion import armMotionGateway
    from control import controlService
    from lite3_dev_server._wire import (
        acquireResponse, armGatewayReconnect, armOperation, armReconnectResponse, armState,
        controlStatus, dogActionStatus, observedArmState, unobservedArmState,
    )

    controlResult = Union[acquireResponse, controlStatus, armState, armReconnectResponse, armOperation, dogActionStatus]


class controlApplication:
    def __init__(self, control: 'controlService',
                 arm_gateway: 'Optional[Union[armGateway, armMotionGateway]]' = None) -> None:
        self.control = control
        self.arm_gateway = arm_gateway

    def status(self) -> 'controlStatus':
        return self._with_arm_observation(self.control.status())

    def _with_arm_observation(self, status: 'controlStatus') -> 'controlStatus':
        # In the global readonly mode the observation gateway belongs here.
        if self.arm_gateway is not None and not self.control.arm_diagnostics:
            observation = self.arm_gateway.status()
            status["arm"].update({
                "connected": observation["connected"],
                "reconnect_required": observation["reconnect_required"],
                "commissioning": observation["commissioning"],
                "cached_feedback": observation["cached_feedback"],
            })
        return status

    def snapshot(self) -> 'controlStatus':
        return self._with_arm_observation(self.control.snapshot())

    def dispatch(self, action: str, body: 'Any') -> 'controlResult':
        if not isinstance(body, dict):
            raise controlError("invalid_request", "Expected a JSON object")
        if action not in ("arm/state", "arm/reconnect"):
            result = self.control.dispatch(action, body)
            if "status" in result:
                acquired = cast('acquireResponse', result)
                self._with_arm_observation(acquired["status"])
            elif "arm" in result:
                self._with_arm_observation(cast('controlStatus', result))
            return result
        if body:
            raise controlError("invalid_request", "This operation takes an empty object")

        if self.arm_gateway is None:
            status = self.control.status()
            if status["mode"] == "disabled":
                raise controlError("conflict", "Control is disabled")
            arm = status["arm"]
            return cast('unobservedArmState', dict(arm, observed=False))

        gateway = self.arm_gateway
        observation: 'Union[observedArmState, armGatewayReconnect]'
        try:
            observation = gateway.read_state() if action == "arm/state" else gateway.reconnect()
        except (OSError, RuntimeError) as error:
            raise controlError("unavailable", str(error)) from error
        # A stop can arrive during serial I/O. Take a fresh control snapshot afterwards.
        current = self.control.status()
        if not current["arm"]["motion_enabled"]:
            observation["motion_enabled"] = False
        if current["estop"]:
            observation["reason"] = "Software emergency stop is latched."
        return observation
