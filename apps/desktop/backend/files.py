"""Local sequence editing and portable exports. Only run and step can submit work."""
from pathlib import Path
import json
from lite3.sdk import Deg
from lite3.sdk.settings import requirements
from lite3.sequence import Sequence, export_python

RECENT = Path.home() / '.config' / 'lite3' / 'recent.json'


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

    def files(self, op, path=None, data=None, mode='readable', target=None):
        if op in ('pause', 'confirm', 'reconcile'):
            if not self.runner:
                raise ValueError('No sequence in progress')
            return getattr(self.runner, op)()
        if op in ('run', 'step'):
            control = self.require_control()
            if not self.runner:
                self.runner = self.sequence.runner(control)
            return getattr(self.runner, op)()
        if op in ('preview', 'export'):
            filename = Path(self.path).name if self.path else 'sequence.json'
            if mode == 'loader' and (not self.path or self.modified):
                raise ValueError('Save the sequence before creating a loader')
            code = export_python(self.sequence, target=target, mode=mode, companion=filename,
                                 settings=self.export_settings)
            if op == 'export':
                if mode == 'loader' and Path(self.path).parent != Path(path).parent:
                    raise ValueError('Save the loader beside the sequence')
                Path(path).write_text(code, encoding='utf8')
            return code
        if self.runner and self.runner.result.phase in ('running', 'pending'):
            raise ValueError('Finish or reconcile the active step first')
        if op == 'new':
            self.sequence = Sequence(constraints=self.robot.constraints if self.robot else {})
            self.path = None
        elif op == 'edit':
            candidate = Sequence.from_dict(data)
            requirements(candidate.constraints)
            self.sequence = candidate
        elif op == 'open':
            candidate = Sequence.load(path)
            requirements(candidate.constraints)
            self.sequence = candidate
        elif op == 'save':
            path = path or self.path
            self.sequence.save(path)
        elif op != 'rewind':
            raise ValueError('Unknown sequence operation')
        if op in ('open', 'save'):
            self.path = str(path)
            self.recent = [self.path] + [item for item in self.recent if item != self.path][:9]
            RECENT.parent.mkdir(parents=True, exist_ok=True)
            RECENT.write_text(json.dumps(self.recent), encoding='utf8')
        if op != 'rewind':
            self.modified = op == 'edit'
        if op != 'save':
            self.runner = None
        return self.sequence.to_dict()
