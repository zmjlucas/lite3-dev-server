"""Coordinate control operations and arm observations independently of HTTP."""
import threading
from typing import TYPE_CHECKING, cast

from lite3.server.control.service import ControlError

if TYPE_CHECKING:
    from typing import Any, Optional, Union
    from lite3.server.arm.gateway import ArmGateway
    from lite3.server.arm.motion import ArmMotionGateway
    from lite3.server.control.service import ControlService
    from lite3.protocol.control import DeploymentApproval
    from lite3.protocol.wire import (
        AcquireResponse, ArmGatewayReconnect, ArmOperation, ArmReconnectResponse, ArmState,
        ControlStatus, DogActionStatus, ObservedArmState, UnobservedArmState,
    )
    from lite3.protocol.speaker import SpeakerSent, SpeakerStatus

    ControlResult = Union[AcquireResponse, ControlStatus, ArmState, ArmReconnectResponse,
                          ArmOperation, DogActionStatus, SpeakerSent, SpeakerStatus, DeploymentApproval]


class ControlApplication:
    def __init__(self, control: 'ControlService',
                 arm_gateway: 'Optional[Union[ArmGateway, ArmMotionGateway]]' = None) -> None:
        self.control = control
        self.arm_gateway = arm_gateway
        self._arm_observation_lock = threading.Lock()

    def status(self) -> 'ControlStatus':
        return self._with_arm_observation(self.control.status())

    def _with_arm_observation(self, status: 'ControlStatus') -> 'ControlStatus':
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

    def snapshot(self) -> 'ControlStatus':
        return self._with_arm_observation(self.control.snapshot())

    def observe_arm(self):
        """Read arm feedback only when the control service admits observation."""
        if self.arm_gateway is None or self.control.mode == 'disabled':
            return {'observed': False, 'busy': False}
        if not self._arm_observation_lock.acquire(False):
            return {'observed': False, 'busy': True}
        try:
            if self.control.mode == 'hardware':
                gateway = self.control.reserve_arm_observation()
                if gateway is None:
                    return {'observed': False, 'busy': True}
                read = gateway.read_reserved_observation
            else:
                read = self.arm_gateway.read_state
            try:
                result = read()
            except (OSError, RuntimeError) as error:
                raise ControlError('unavailable', str(error)) from error
            return {'observed': result.get('observed') is True, 'busy': False}
        finally:
            self._arm_observation_lock.release()

    def dispatch(self, action: str, body: 'Any') -> 'ControlResult':
        if not isinstance(body, dict):
            raise ControlError("invalid_request", "Expected a JSON object")
        if action in ('speaker/status', 'speaker/set', 'speaker/query'):
            expected = {'enabled'} if action == 'speaker/set' else set()
            if set(body) != expected:
                raise ControlError('invalid_request', 'Unexpected or missing request fields')
            if action == 'speaker/status':
                return self.control.speaker.status()
            try:
                if action == 'speaker/set':
                    self.control.speaker.set_enabled(body['enabled'])
                else:
                    self.control.speaker.query()
            except ValueError as error:
                raise ControlError('invalid_request', str(error)) from None
            except (OSError, RuntimeError) as error:
                raise ControlError('unavailable', str(error)) from None
            return {'sent': True}
        if action not in ("arm/state", "arm/reconnect"):
            result = self.control.dispatch(action, body)
            if "status" in result:
                acquired = cast('AcquireResponse', result)
                self._with_arm_observation(acquired["status"])
            elif "arm" in result:
                self._with_arm_observation(cast('ControlStatus', result))
            return result
        if body:
            raise ControlError("invalid_request", "This operation takes an empty object")

        if self.arm_gateway is None:
            status = self.control.status()
            if status["mode"] == "disabled":
                raise ControlError("conflict", "Control is disabled")
            arm = status["arm"]
            return cast('UnobservedArmState', dict(arm, observed=False))

        gateway = self.arm_gateway
        observation: 'Union[ObservedArmState, ArmGatewayReconnect]'
        try:
            observation = gateway.read_state() if action == "arm/state" else gateway.reconnect()
        except (OSError, RuntimeError) as error:
            raise ControlError("unavailable", str(error)) from error
        # A stop can arrive during serial I/O. Take a fresh control snapshot afterwards.
        current = self.control.status()
        if not current["arm"]["motion_enabled"]:
            observation["motion_enabled"] = False
        if current["estop"]:
            observation["reason"] = "Software emergency stop is latched."
        return observation
