# Try the local simulator

The simulator gives you a control console and simulated robot state on your computer. You can use it without a robot or camera.

## Install the tools

You need Python 3.8 or later and Git. Create a virtual environment and install the package from the project's `main` branch:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
```

On Windows PowerShell, use `py -3 -m venv .venv` and `.venv\Scripts\Activate.ps1` for the first two commands.

## Open the control console

Start the simulator:

```bash
lite3-sim --port 8080
```

Open [http://127.0.0.1:8080/control](http://127.0.0.1:8080/control). The console shows simulated control and arm state. Keep the terminal running while you use it, and press **Ctrl+C** there when you are finished.

If port 8080 is in use, run `lite3-sim --port 0` and open the URL printed in the terminal, followed by `/control`.

## Try an arm movement

Follow [Get to know the arm](arm.md) to move a simulated joint using Python. That example starts a separate temporary simulator. The camera preview has no image in this simulation.

## Try a dog action

With the simulator running, use the async SDK to select a gear and move:

```python
import asyncio
from lite3_dev_server import AsyncManagedClient, DogAction, SetSpeed

async def main():
    async with AsyncManagedClient('http://127.0.0.1:8080') as robot:
        result = await robot.run_sequence(
            [SetSpeed('low'), DogAction('forward', duration=1.0),
             DogAction('turn_left', speed=0.2, duration=0.5)],
            policy='completed_only',
        )
        if result.phase != 'completed':
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))

asyncio.run(main())
```

Forward and backward use the selected gear: `low`, `medium` or `high`, with nominal maximums of 0.5, 1.3 and 2.5 m/s. Supply `duration` for translation; turns also accept `speed` in rad/s. The managed client handles standing preparation, ownership and cleanup. Gear selection persists until another setter or a service restart.

Read the current gear with `await robot.get_speed()` and dog feedback with `await robot.get_dog_status()`. For arm angles, use `await robot.get_arm_state()` and check its `observed` field. These queries can run while an action is active and do not acquire control. See [managed observation](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#managed-observation) for the full set of methods.

To send an explicit mode switch, use `await robot.set_autonomous(True)` for autonomous mode or `await robot.set_autonomous(False)` for manual mode. The dog must be idle with fresh, stationary feedback. Hardware returns `commanded_unverified` because the physical mode cannot be confirmed from current feedback; later actions may select another mode.

SDK 0.6.0 uses dataclasses for structured input and results, full joint names, server protocol 3, and explicit angle units for arm actions. On supported cold-start feedback, the client prepares standing once and waits for fresh standing confirmation before movement. See the [arm guide](arm.md#choose-an-angle-unit) and the [action and posture guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#predefined-dog-actions) for usage and hardware requirements.

SDK classes use PascalCase, for example `AsyncManagedClient` and `DogAction`. Functions and methods use snake case, for example `set_speed` and `stand_up_if_not`. Existing callers must update imports and method calls to these names.
