"""Local sequence editing and portable exports. Only run and step can submit work."""

from pathlib import Path
import asyncio
import json
import math
from lite3.sdk import Deg, JOINTS, requirements, Sequence, export_python

RECENT = Path.home() / '.config' / 'lite3' / 'recent.json'


def apply_arm_defaults(data, defaults, steps):
    """Resolve missing options before the SDK fills in its own sequence defaults."""
    changed = False
    for step in steps:
        method = step['method']
        if method not in ('arm.move_to', 'arm.jog', 'arm.set_adaptive_elasticity'):
            continue
        args = step.setdefault('args', {})
        options = {'timeout': defaults['timeout']}
        if method != 'arm.set_adaptive_elasticity':
            targets = data['poses'][step['pose']] if 'pose' in step else args
            unit = next(targets[key]['unit'] for key in JOINTS if key in targets)
            speed = defaults['jogSpeed' if method == 'arm.jog' else 'speed']
            for key, value in (
                ('speed', speed),
                ('acceleration', defaults['acceleration']),
                ('tolerance', defaults['tolerance']),
            ):
                options[key] = dict(unit=unit, value=math.radians(value) if unit == 'rad' else value)
            if method == 'arm.move_to' and defaults['interpolation'] == 'quintic':
                options['interpolation'] = 'quintic'
        for key, value in options.items():
            if key not in args:
                args[key] = value
                changed = True
    return changed


class Files:
    def init_files(self):
        self.sequence = Sequence()
        self.path = None
        self.runner = None
        self.modified = False
        try:
            self.recent = json.loads(RECENT.read_text(encoding='utf8'))
        except (OSError, ValueError):
            self.recent = []

    def save_pose(self, name):
        if not self.target:
            raise ValueError('Sync the measured pose or submit a target first')
        self.sequence.save_pose(name, **{k: Deg(v) for k, v in self.target.items()})
        self.modified = True
        return self.sequence.to_dict()

    async def files(self, op, path=None, data=None, mode='readable', target=None, arm_defaults=None):
        if op in ('pause', 'confirm', 'reconcile'):
            if not self.runner:
                raise ValueError('No sequence in progress')
            if op == 'reconcile':
                return await self.runner.reconcile()
            return getattr(self.runner, op)()
        if op in ('run', 'step'):
            control = self.require_control()
            if not self.runner:
                self.runner = self.sequence.runner(control)
            return await getattr(self.runner, op)()
        if op in ('preview', 'export'):
            filename = Path(self.path).name if self.path else 'sequence.json'
            if mode == 'loader' and (not self.path or self.modified):
                raise ValueError('Save the sequence before creating a loader')
            code = export_python(
                self.sequence, target=target, mode=mode, companion=filename, settings=self.export_settings
            )
            if op == 'export':
                if mode == 'loader' and Path(self.path).parent != Path(path).parent:
                    raise ValueError('Save the loader beside the sequence')
                await asyncio.to_thread(Path(path).write_text, code, encoding='utf8')
            return code
        if self.runner and self.runner.result.phase in ('running', 'pending'):
            raise ValueError('Finish or reconcile the active step first')
        changed = False
        if op == 'new':
            self.sequence = Sequence(constraints=self.robot.constraints if self.robot else {})
            self.path = None
        elif op == 'edit':
            if arm_defaults:
                apply_arm_defaults(data, arm_defaults, data['steps'][-1:])
            candidate = Sequence.from_dict(data)
            requirements(candidate.constraints)
            self.sequence = candidate
        elif op == 'open':
            text = await asyncio.to_thread(Path(path).read_text, encoding='utf-8')
            candidate = Sequence.loads(text)
            if arm_defaults:
                # Keep the original omissions and the codec's duplicate-key checks.
                data = json.loads(text)
                changed = apply_arm_defaults(data, arm_defaults, data['steps'])
                if changed:
                    candidate = Sequence.from_dict(data)
            requirements(candidate.constraints)
            self.sequence = candidate
        elif op == 'save':
            path = path or self.path
            await self.sequence.save(path)
        elif op != 'rewind':
            raise ValueError('Unknown sequence operation')
        if op in ('open', 'save'):
            self.path = str(path)
            self.recent = [self.path] + [item for item in self.recent if item != self.path][:9]
            await asyncio.to_thread(RECENT.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(RECENT.write_text, json.dumps(self.recent), encoding='utf8')
        if op != 'rewind':
            self.modified = op == 'edit' or changed
        if op != 'save':
            self.runner = None
        return self.sequence.to_dict()
