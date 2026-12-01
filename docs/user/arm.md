# Get to know the arm

The R5 arm has four arm joints and a gripper. Use the same letters in the control console and in Python actions:

| Letter | Part |
| --- | --- |
| `b` | Base |
| `s` | Shoulder |
| `e` | Elbow |
| `w` | Wrist |
| `h` | Gripper |

## Move a joint in simulation

First [install the tools](getting-started.md#install-the-tools). Save the following as `jog.py` and run `python jog.py` in the same virtual environment. It starts a temporary simulator on a free local port and shuts it down when the example finishes.

```python
import asyncio

from lite3_dev_server import ArmJog, AsyncManagedClient
from lite3_dev_server_tools.testing import simulated_server


async def main(url):
    async with AsyncManagedClient(url) as robot:
        result = await robot.run(ArmJog("e", delta=1.0, speed=1.0))
        if result.phase != "completed":
            raise RuntimeError((result.phase, result.reason))
        print("Result:", result.phase)
        print("Elbow target:", result.status["arm"]["position_deg"]["e"])


with simulated_server() as url:
    asyncio.run(main(url))
```

The simulated elbow target changes by one degree. On success, the example prints:

```text
Result: completed
Elbow target: 1.0
```

## When using the physical arm

Before a hardware jog, the server needs an initial arm action with absolute targets for all five axes. A server restart, arm reconnect, or transport error clears those targets. Hardware feedback includes the four arm angles; the gripper angle is unavailable. A `commanded_unverified` result means the targets were submitted, and the physical outcome still needs observation. Physical motion and stopping have not yet been verified for this project.

See [R5 hardware control](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md) for preparation, operation results, and the current hardware limits.
