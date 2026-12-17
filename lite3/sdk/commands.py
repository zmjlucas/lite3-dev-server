"""Preview a compact joint command without opening a connection."""
from dataclasses import dataclass
import re
from typing import Dict, Mapping, Optional

from .angles import Deg
from .devices import JOINTS, action


@dataclass(frozen=True)
class CommandPreview:
    method: str
    args: Dict[str, float]
    target: Dict[str, float]
    source: str
    blocked: Optional[str] = None


def preview(text: str, reference: Mapping[str, float], measured: Mapping[str, float]) -> CommandPreview:
    """e-30 uses the target. jog e-30 uses a fresh elbow measurement. e=30 is absolute."""
    tokens = text.lower().replace(',', ' ').split()
    jog = tokens[:1] == ['jog']
    if jog or tokens[:1] == ['move']:
        tokens.pop(0)
    method = 'arm.jog' if jog else 'arm.move_to'
    source = 'measured' if jog else 'commanded'
    joints = {alias: name for name in JOINTS for alias in (name, name[0])}
    targets: Dict[str, float] = {}
    args: Dict[str, float] = {}
    try:
        if not tokens or (jog and len(tokens) != 1):
            raise ValueError('Enter joint targets or jog one joint')
        for token in tokens:
            match = re.fullmatch(r'([a-z]+)(=|[+-])?([+-]?(?:\d+(?:\.\d*)?|\.\d+))', token)
            if not match or match[1] not in joints:
                raise ValueError('Use b=10, shoulder=-20, e+5 or jog e-5')
            joint = joints[match[1]]
            if joint in targets:
                raise ValueError('Duplicate joint ' + joint)
            sign = match[2]
            if sign in ('-', '+') and match[3][0] in ('-', '+'):
                raise ValueError('Use a single sign')
            delta = float(match[3]) * (-1 if sign == '-' else 1)
            if jog or sign in ('+', '-'):
                start = (measured if jog else reference).get(joint)
                if start is None:
                    raise ValueError('Missing ' + source + ' angle for ' + joint)
                targets[joint] = start + delta
            else:
                targets[joint] = delta
            args[joint] = delta if jog else targets[joint]
        action('arm.move_to', {key: Deg(value) for key, value in targets.items()})
    except (TypeError, ValueError) as error:
        return CommandPreview(method, args, targets, source, str(error))
    return CommandPreview(method, args, targets, source)
