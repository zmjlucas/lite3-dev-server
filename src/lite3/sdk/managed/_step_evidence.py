"""Match status and terminal observations to a submitted action."""
from __future__ import annotations

from typing import TYPE_CHECKING, Dict, Optional, Tuple, cast

from lite3.protocol.verification import ReasonCode, reason_code
from lite3.protocol.wire import ArmHardwareOperation, ArmJoint, ArmOperation, ControlStatus
from .. import _records
from ._managed_types import (
    ActionResult, ArmAction, ArmJog, DogAction, DogPosture, ManagedAction, ManagedPhase,
    SetAdaptiveElasticity, SetAutonomous, ToggleCrawl, _Abort, _HeartbeatFailure, _TERMINAL, _arm_parameters,
)

if TYPE_CHECKING:
    from ._managed_execution import _Execution


class _Step:
    def __init__(self, action: ManagedAction) -> None:
        self.action = action
        self.attempted = False
        self.reason_code: Optional[ReasonCode] = None
        self.action_id: Optional[str] = None
        self.status: Optional[ControlStatus] = None
        self.operation: Optional[ArmOperation] = None
        self.arm_operation_kind: Optional[str] = None
        self.arm_preparation_end: Optional[float] = None
        self.batch_id: Optional[str] = None
        self.batch_ids: Optional[Tuple[str, ...]] = None
        self.batch_status: Optional[ControlStatus] = None

    def check(self, execution: '_Execution') -> None:
        execution.check()
        error = execution.lease.error if execution.lease else None
        if error is not None:
            raise _HeartbeatFailure(error)

    def result(self, phase: ManagedPhase, reason: Optional[str] = None) -> ActionResult:
        code = self.reason_code or reason_code(phase, preparing=not self.attempted)
        return ActionResult(phase, self.action_id, reason, self.status, self.operation, reason_code=code)

    def dog_terminal(self) -> bool:
        if not isinstance(self.action, DogAction) or self.status is None or self.action_id is None:
            return False
        action = self.status['dog']['action']
        return action is not None and action['id'] == self.action_id and action['phase'] in _TERMINAL

    def observed(self, execution: _Execution, *, reconcile: bool = False) -> Optional[ActionResult]:
        execution.check()
        result = self.terminal()
        if result is not None or reconcile or execution.stage == 'action' or self.operation is None:
            return result
        if self.operation.get('action_started'):
            execution.start_action()  # The gateway owns the deadline and its final T105 read.
        elif isinstance(self.action, SetAdaptiveElasticity) and self.operation['phase'] == 'moving':
            execution.start_action(self.action.timeout)
        return None

    def terminal(self) -> Optional[ActionResult]:
        phase: str
        code: Optional[str]
        if isinstance(self.action, ToggleCrawl):
            crawl = self.status['dog'].get('crawl_action') if self.status is not None else None
            if crawl is None or crawl['id'] != self.action_id:
                raise _Abort('unknown', 'Acknowledged crawl operation is missing or superseded')
            phase, reason = crawl['phase'], crawl['reason']
            code = crawl.get('reason_code')
        elif isinstance(self.action, SetAutonomous):
            mode = self.status['dog'].get('autonomous_action') if self.status is not None else None
            if mode is None or mode['id'] != self.action_id or mode['enabled'] is not self.action.enabled:
                raise _Abort('unknown', 'Acknowledged autonomous mode operation is missing or changed')
            phase, reason = mode['phase'], mode['reason']
            code = mode.get('reason_code')
        elif isinstance(self.action, DogPosture):
            posture = self.status['dog'].get('posture_action') if self.status is not None else None
            if posture is None or posture['id'] != self.action_id:
                raise _Abort('unknown', 'Acknowledged posture operation is missing or superseded')
            phase, reason = posture['phase'], posture['reason']
            code = posture.get('reason_code')
        elif isinstance(self.action, DogAction):
            action = self.status['dog']['action'] if self.status is not None else None
            if action is None or action['id'] != self.action_id:
                raise _Abort('unknown', 'Acknowledged dog action is missing or superseded')
            phase, reason = action['phase'], action['reason']
            code = action.get('reason_code')
        else:
            operation = self.operation
            if operation is None or operation['operation_id'] != self.action_id:
                raise _Abort('unknown', 'Acknowledged arm operation is missing or superseded')
            if operation.get('kind') != self.arm_operation_kind:
                raise _Abort('unknown', 'Acknowledged arm operation changed kind')
            if isinstance(self.action, SetAdaptiveElasticity) and operation.get('enabled') is not self.action.enabled:
                raise _Abort('unknown', 'Acknowledged elasticity operation changed mode')
            phase, reason = operation['phase'], operation['reason']
            code = cast(Optional[str], operation.get('reason_code'))
            if isinstance(self.action, (ArmAction, ArmJog)) and operation.get('kind') == 'hardware_targets':
                hardware = cast(ArmHardwareOperation, operation)
                parameters = _arm_parameters(self.action)
                if hardware['timeout_s'] != self.action.timeout:
                    raise _Abort('unknown', 'Arm operation acknowledged a different timeout')
                if hardware['tolerance_deg'] != parameters['tolerance']:
                    raise _Abort('unknown', 'Arm operation acknowledged a different tolerance')
                if isinstance(self.action, ArmAction):
                    requested = cast(Dict[ArmJoint, float], parameters['targets'])
                    if (hardware['requested_targets'] != requested or
                            hardware['interpolation'] != self.action.interpolation):
                        raise _Abort('unknown', 'Arm operation acknowledged different targets')
                else:
                    if ((hardware.get('joint'), hardware.get('delta_deg'), hardware.get('speed_deg_s')) !=
                            (self.action.joint, parameters['delta'], parameters['speed'])):
                        raise _Abort('unknown', 'Arm operation acknowledged a different jog')
        if phase in _TERMINAL:
            self.reason_code = reason_code(phase, code) or self.reason_code
            return self.result(cast(ManagedPhase, phase), reason)
        return None

    def read(self, execution: _Execution, *, reconcile: bool = False) -> Optional[ActionResult]:
        if isinstance(self.action, (DogAction, DogPosture, SetAutonomous, ToggleCrawl)):
            self.status = execution.request('status', _records.control_status, reconcile=reconcile)
        else:
            self.operation = execution.request('arm/operation', _records.arm_operation,
                                               {'id': self.action_id}, reconcile=reconcile)
        return self.observed(execution, reconcile=reconcile)
