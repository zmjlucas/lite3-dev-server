"""The same validated calls serve the arm grid, drive panel and REPL."""
from dataclasses import asdict
from lite3.sdk import Deg
from lite3.sdk.commands import preview
from lite3.sdk.devices import JOINTS
from lite3.sequence.model import METHODS


class Commands:
    def __init__(self):
        self.target = {}

    def measured(self):
        sample = (self.status or {}).get('arm', {}).get('cached_feedback')
        return sample['position_deg'] if sample and sample['fresh'] else {}

    def execute(self, method, args):
        if method in ('speaker.set_enabled', 'speaker.query'):
            self.require_control()
            getattr(self.robot.speaker, method.split('.')[1])(**args)
            return True
        if method not in METHODS and method not in ('dog.prepare_drive', 'dog.velocity', 'dog.end_drive'):
            raise ValueError('Select a device operation')
        control = self.require_control()
        if method == 'dog.prepare_drive':
            return control.prepare_drive()
        device, call = method.split('.')
        values = {key: Deg(value) if key in JOINTS + ('speed', 'acceleration', 'tolerance')
                  and device == 'arm' else value for key, value in args.items() if value is not None}
        result = getattr(getattr(control, device), call)(**values)
        if method in ('arm.move_to', 'arm.jog'):
            operation = result.operation
            target = getattr(operation, 'target_position_deg', None)
            if target:
                self.target = asdict(target)
            elif method == 'arm.move_to':
                self.target.update({key: value for key, value in args.items() if key in JOINTS})
        if getattr(result, 'reason', None):
            self.log(result.reason)
        return result

    def command(self, text, commit):
        if text.strip().lower() == 'sync':
            if commit:
                self.sync()
            return dict(method='sync', args={}, target=self.measured(), source='measured')
        if text.lower().startswith('save '):
            if commit:
                self.save_pose(text[5:].strip())
            return dict(method='save_pose', args={}, target=self.target, source='commanded')
        proposed = preview(text, self.target, self.measured())
        if not commit:
            return proposed
        if proposed.blocked:
            raise ValueError(proposed.blocked)
        return self.execute(proposed.method, proposed.args)

    def sync(self):
        measured = self.measured()
        if not measured:
            raise ValueError('Sync needs a fresh measured position. Sample the arm while idle.')
        self.target = dict(measured)
        return self.target
