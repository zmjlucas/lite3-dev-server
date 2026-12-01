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

from lite3_dev_server import ArmJog, AsyncManagedClient, Deg
from lite3_dev_server_tools.testing import simulated_server


async def main(url):
    async with AsyncManagedClient(url) as robot:
        result = await robot.run(ArmJog("e", delta=Deg(1.0), speed=Deg(1.0)))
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

## Choose an angle unit

Wrap every explicitly supplied arm angle, angular speed, and angular acceleration in `Deg(...)` or `Rad(...)`. Use the same wrapper for those values in one action. For example, `ArmJog("e", Rad(math.pi / 2), speed=Rad(math.pi), tolerance=Deg(2))` uses radians for motion and a two-degree completion tolerance. Tolerance defaults to `Deg(1)` and can use either wrapper independently. The SDK converts to degrees for the server; feedback fields ending in `_deg` remain degrees. Duration remains in seconds.

The SDK emits a `UserWarning` when `abs(x) < pi / 4` in `Deg(x)` or `abs(x) > 4 * pi` in `Rad(x)`. The warning asks you to check the unit and does not reject the value. This includes `Deg(0)`; the exact threshold values do not warn. In the browser, choose the unit before moving the arm. Changing the unit clears the previous angular inputs. In the CLI, supply `--unit deg` or `--unit rad` for each arm action or jog.

## When using the physical arm

Before a hardware jog, the server needs an initial arm action with absolute targets for all five axes. A server restart, arm reconnect, or transport error clears those targets. Hardware feedback uses `b`, `s`, `e`, `w`, and `h`, including the gripper. A hardware action reports `completed` after two controller feedback samples confirm its requested joints within tolerance. A `commanded_unverified` result means feedback did not confirm the requested targets before the verification deadline. Physical stopping remains unverified.

To read the current arm sample without acquiring control, call `state = await robot.get_arm_state()` on either managed client. When `state['observed']` is true, `state['position_deg']` contains the controller-reported joint angles. In simulation, `observed` is false and the positions are simulated targets. `await robot.get_arm_status()` instead returns arm metadata and any cached feedback from the service status snapshot.

See [R5 hardware control](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md) for preparation, operation results, and the current hardware limits.
