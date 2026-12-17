"""The same validated calls serve the arm grid, drive panel and REPL."""

from dataclasses import asdict
import re
from uuid import uuid4

from lite3.sdk import CleanupError, Deg, ExecutionError, VerificationError, WaitCancelled, validate_arm_jog
from lite3.sdk import CommandPreview, preview, JOINTS, METHODS


class Commands:
    def __init__(self):
        self.target = {}
        self.arm_history = []
        self.pending_arm = False

    def measured(self):
        sample = (self.status or {}).get('arm', {}).get('cached_feedback')
        return sample['position_deg'] if sample and sample['fresh'] else {}

    def accept_status(self, status):
        self.status = status
        self.error = None
        operation = status['arm'].get('hardware_operation')
        if operation and operation['phase'] not in ('preflight', 'moving', 'stopping'):
            self.remember_arm(operation)

    async def refresh_arm(self):
        # The SDK still checks ownership, prerequisites and the arm before sending.
        try:
            self.accept_status(asdict(await self.robot.status()))
        except Exception as error:
            self.log('Could not refresh arm status. ' + str(error))

    def remember_arm(self, operation, result=None):
        # A command result can arrive before the status monitor sees the operation.
        identity = operation.get('operation_id') or (result and result.action_id) or uuid4().hex
        previous = next((item for item in self.arm_history if item['id'] == identity), None)
        if previous:
            if previous['phase'] != 'unknown' or result is not None:
                return
            # A later terminal observation resolves a lost reply for this same operation.
            self.arm_history = [item for item in self.arm_history if item is not previous]
        item = dict(
            id=identity,
            phase=result.phase if result else operation['phase'],
            reason=result.reason if result else operation.get('reason'),
            code=result.reason_code if result else operation.get('reason_code'),
            target=operation.get('target_position_deg'),
            measured=operation.get('observed_position_deg'),
            tolerance=operation.get('tolerance_deg'),
            joint=operation.get('joint'),
        )
        self.arm_history = [item, *self.arm_history[:29]]

    async def arm_result(self, submit, **values):
        try:
            result = await submit(**values)
        except WaitCancelled as error:
            self.pending_arm = True
            return dict(phase='pending', reason=str(error))
        except (VerificationError, ExecutionError, CleanupError) as error:
            result = error.result
            if str(error) != result.reason:
                self.log(error)
        operation = asdict(result.operation) if result.operation else {}
        self.remember_arm(operation, result)
        if operation.get('target_position_deg'):
            self.target = operation['target_position_deg']
        if result.reason:
            self.log(result.reason)
        await self.refresh_arm()
        return result

    async def execute(self, method, args, confirmed=None):
        if method in ('speaker.set_enabled', 'speaker.query'):
            self.require_control()
            await getattr(self.robot.speaker, method.split('.')[1])(**args)
            return True
        if method not in METHODS and method not in ('dog.prepare_drive', 'dog.velocity', 'dog.end_drive'):
            raise ValueError('Select a device operation')
        control = self.require_control()
        if method == 'dog.prepare_drive':
            return await control.prepare_drive()
        device, call = method.split('.')
        values = {
            key: Deg(value)
            if key in JOINTS + ('speed', 'acceleration', 'tolerance') and device == 'arm'
            else value
            for key, value in args.items()
            if value is not None
        }
        submit = getattr(getattr(control, device), call)
        if method in ('arm.move_to', 'arm.jog'):
            if self.pending_arm:
                raise RuntimeError('Select Check operation before continuing.')
            await self.refresh_arm()
            self.require_control()
            arm = self.status['arm']
            if self.status['estop'] or not arm['motion_enabled']:
                raise RuntimeError(arm['reason'] or 'Arm motion is disabled.')
            last = self.arm_history[0] if self.arm_history else None
            if last and last['phase'] != 'completed' and confirmed != last['id']:
                return dict(confirmation=last)
            return await self.arm_result(submit, **values)
        result = await submit(**values)
        if getattr(result, 'reason', None):
            self.log(result.reason)
        return result

    async def command(self, text, commit):
        if text.strip().lower() == 'sync':
            if commit:
                await self.sync()
            return dict(method='sync', args={}, target=self.measured(), source='measured')
        if text.lower().startswith('save '):
            if commit:
                self.save_pose(text[5:].strip())
            return dict(method='save_pose', args={}, target=self.target, source='commanded')
        measured = self.measured()
        proposed = preview(text, self.target, measured)
        # The SDK can construct a jog at send time even if Studio lacks a current angle.
        if proposed.method == 'arm.jog' and proposed.blocked:
            match = re.fullmatch(r'jog\s+([a-z]+)=?([+-]?(?:\d+(?:\.\d*)?|\.\d+))', text.lower().strip())
            if match:
                joint = next((key for key in JOINTS if match[1] in (key, key[0])), None)
                if joint and joint not in measured:
                    delta = float(match[2])
                    validate_arm_jog(joint, delta)
                    proposed = CommandPreview('arm.jog', {joint: delta}, {}, 'delta')
        if not commit:
            return proposed
        if proposed.blocked:
            raise ValueError(proposed.blocked)
        return await self.execute(proposed.method, proposed.args)

    async def sync(self):
        self.accept_status(asdict(await self.robot.status()))
        measured = self.measured()
        if not measured:
            raise ValueError('Sync needs a fresh measured position. Sample the arm while idle.')
        self.target = dict(measured)
        return self.target
