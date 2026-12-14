# R5 arm control

[Read the joint angles](#read-arm-feedback) first. Choose a [jog](#move-one-joint) to change a joint angle by a given amount, or an [absolute target](#set-absolute-targets) to request a specific angle. For example, a +1° jog from 12° sets the same goal as a 13° target.

## Read arm feedback

For a quick check, call `arm = await robot.get_arm_status()`. This reads the last available sample without opening the serial connection. If `arm.cached_feedback` is `None`, the service has no sample yet. Otherwise, check its `fresh` and `age_s` fields before using the angles.

!!! caution "Before you request a new reading"
    `get_arm_state()` asks the controller for a measurement. Opening the serial connection can reset the controller. Clear the work area and make sure a reset is safe before you run the example.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        state = await robot.get_arm_state()
        if state.observed:
            print("Joint angles (degrees):", state.position_deg)
            print("Controller reports movement:", state.moving)
        else:
            print("No arm measurement:", state.reason)

asyncio.run(main())
```

When `observed` is true, read a joint by name, for example `state.position_deg.elbow`. If an operation is in progress, a new read can fail with `Arm gateway is busy`. Use [cached feedback during the action](sdk-cli.md#read-state-during-an-action) and request a new reading after it finishes.

## Joint names

[![R5 arm joints, angle limits and positive directions for each command](assets/images/r5-joints-overview.svg)](assets/images/r5-joints-overview.svg)

The arrows show how each joint moves when its target angle increases.[^docs/arm/#model] [View full size](assets/images/r5-joints-overview.svg).

!!! note "Base and shoulder directions"
    In a hardware test, a positive `base` angle turned the arm counterclockwise when viewed from above. The R5 manual describes clockwise rotation without specifying the viewing direction. Check the direction on your arm.

    A positive `shoulder` angle moves the arm forward from zero. The SDK already uses the target direction for shoulder feedback. For example, a reading of +45° in `position_deg.shoulder` uses the same sign as `shoulder=Deg(45)`.

## Before hardware motion

!!! warning "Allow space for all five joints"
    Clear the full path of the arm and check that the cables can move freely. Even a single-joint request sends targets for all five joints. An omitted joint can move if its reported angle differs from its physical position.

    Have an independent way to stop the arm. The service has no verified command to stop or hold it in place. Check the arm itself before each new movement.

The examples use [strict mode](sdk-cli.md#action-verification) and skip the [startup report](startup-hook.md#skip-the-startup-report). Check the direction, target and speed on your robot before you run them.

## Move one joint

A jog adds `delta` to the measured angle. This example requests a 1° increase in the elbow angle at 1°/s. It prints the angle before the jog and the last reading from the operation.

```python
import asyncio
from lite3.sdk import ArmJog, AsyncManagedClient, Deg

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        before = await robot.get_arm_state()
        if not before.observed:
            print("No starting angle:", before.reason)
            return

        print("Elbow before jog (degrees):", before.position_deg.elbow)
        result = await robot.run(ArmJog("elbow", delta=Deg(1), speed=Deg(1)))
        print(result.phase, result.reason)
        operation = result.operation
        if operation is not None and operation.kind == "hardware_targets":
            angles = operation.observed_position_deg
            if angles is not None:
                print("Last elbow reading (degrees):", angles.elbow)

asyncio.run(main())
```

The jog takes its own starting measurement. For a 1° decrease, use `delta=Deg(-1)`. If the new target is outside the [joint limits](#joint-and-speed-limits), the service stops before it sends a target.

!!! example "A completed jog can have the same reading"
    Suppose the elbow starts at 12°. A jog of +1° sets a goal of 13°. With the default 5° tolerance, a final reading of 12° still passes. Compare both readings to see the reported change. Check the arm itself before the next move.

## Set absolute targets

Set only the joints you want to change in `ArmTargets`. Omitted joints keep their measured starting angles. An explicit `Deg(0)` requests a move toward zero.

This example requests an elbow angle of 13° with a tolerance of 1°. [Check the entire path](#before-hardware-motion) from the current angle first. For example, starting at −60° would require a 73° change.

```python
import asyncio
from lite3.sdk import ArmAction, ArmTargets, AsyncManagedClient, Deg

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        targets = ArmTargets(elbow=Deg(13))
        action = ArmAction(targets, speed=Deg(1), tolerance=Deg(1))
        result = await robot.run(action)
        print(result.phase, result.reason)

asyncio.run(main())
```

If the elbow already reads 12°, the 1° error is within tolerance. The service can skip this absolute command. A jog still applies its delta.

To set several joints together, replace the assignment with `targets = ArmTargets(elbow=Deg(13), wrist=Deg(5))`. Check both targets and the space for the entire movement first.

For a smooth start and finish, add `interpolation="quintic"` to `ArmAction`. The service sends intermediate targets from the measured pose to the goal. A jog already uses this type of trajectory. With the default `ArmAction` settings, the service sends the final target in one command when a move is necessary.

## Joint and speed limits

| Value | Allowed range | Default |
| --- | --- | --- |
| `base` | −180° to 180° | Measured angle |
| `shoulder`, `elbow`, `wrist` | −90° to 90° | Measured angle |
| `hand` | −45° to 45° | Measured angle |
| `speed` | Greater than 0°/s and less than 360°/s | 1°/s for a jog, 10°/s for an absolute target |
| `acceleration` | Positive and finite | 10°/s² |

The joint ranges include both endpoints. Limits apply to explicit targets and the calculated goal of a jog. If a measured angle is outside a limit, the service logs a warning and keeps that value for an omitted joint. Inspect the arm before you proceed.

Use `Deg` for degrees or `Rad` for radians. Keep the same unit for targets, delta, speed and acceleration in an action. You can specify `tolerance` in either unit. In radians, the speed must be greater than 0 and less than 2π rad/s.

!!! tip "Check the unit if you see a warning"
    `Deg(0.5)` triggers a warning because it is a small nonzero angle. The SDK warns when the absolute value is between 0 and π/4 degrees, excluding both endpoints, or above 4π radians. Check the units and the limits before you run the action.

## Set completion tolerance

The tolerance is the largest allowed error **for each of the five joints**, including those you omit. The default is 5°. For a hand target of 6°, a reading of 1° passes at the boundary. A reading of 0° misses the goal by 6°.

For one action, set `tolerance` as in the [absolute target example](#set-absolute-targets). To change the default for new actions in this Python process, run the following code before you create them.

```python
from lite3.sdk import Deg, get_default_tolerance, set_default_tolerance

set_default_tolerance(Deg(3))
print(get_default_tolerance())  # Deg(value=3)
```

Existing `ArmAction` and `ArmJog` objects keep their original tolerance. Call `set_default_tolerance(Deg(5))` to restore the initial setting. See [Arm tolerance settings](sdk-cli.md#arm-tolerance-settings) for direct clients and [command-line options](sdk-cli.md#command-line-examples) for the CLI.

At the [action deadline](sdk-cli.md#action-timeouts), the service can make a final check even if the controller still reports movement. The angles can pass this check. If you see a movement warning, watch the arm until it stops.

## Read the result

After `run()` returns, check `result.phase` and `result.reason_code`. If the call raises a managed exception, use [`error.result`](sdk-cli.md#run-actions-and-read-results). Save `result.operation` if you need to inspect this command later. Arm status shows the active or most recent operation.

For a target or jog, first check that `result.operation` exists and its `kind` is `"hardware_targets"`. Compare `target_position_deg` (the goal), `commanded_position_deg` (the last target sent) and `observed_position_deg` (the last reading). If `writes` is zero, `commanded_position_deg` is `None`.

| Result | What to check |
| --- | --- |
| `completed` | All five readings passed. If `writes == 0`, the arm was already within tolerance. |
| `TARGET_OUTSIDE_TOLERANCE` | At least one measured angle missed its goal. Compare the angles and the tolerance in the error message. |
| `FEEDBACK_UNAVAILABLE` | With zero writes, the service sent no target. With `commanded_unverified`, it sent the full target and lacks a final reading. The last available angle can predate the command. |
| `COMMAND_CONSTRUCTION_FAILED` | Check the starting angle plus the jog delta against the joint range. |
| `INCOMPLETE_COMMAND` | An intermediate target can be the last one sent. A skipped target can also drift outside tolerance before the final check. Inspect `writes` and the actual arm. |

If the operation times out, stops or loses its connection, [check the action ID and the last result](troubleshooting.md#troubleshoot-a-stopped-sequence) before you send another command.

## Starting position for arm commands

Strict mode requires fresh feedback for each absolute target and jog. After a restart or reconnect, you can still start with a partial target if the controller supplies the current angles.

| Request | Why it needs a starting position |
| --- | --- |
| `ArmJog` | The service adds the delta to the measured angle. |
| `ArmAction` with omitted joints | The missing angles come from the current measurement. |
| `ArmAction` with `interpolation="quintic"` | The trajectory starts at the measured pose. |

These three requests need the reading in both modes. In [relaxed mode](sdk-cli.md#action-verification), a direct `ArmAction` with all five targets can proceed after a missing reading if the connection still accepts commands. The operation then records `initial_feedback_unavailable=True`. A preparation timeout stops either mode.

## Set adaptive elasticity

!!! warning "The arm can move or drop"
    Changing adaptive elasticity can change the torque that holds the arm in place. Check the arm and its load before you change this setting. Keep the work area clear.

The example checks that the service supports the command before it requests the enabled setting. Use `SetAdaptiveElasticity(False)` to request the disabled setting.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, SetAdaptiveElasticity

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        arm = await robot.get_arm_status()
        if arm.capabilities is None or not arm.capabilities.adaptive_elasticity_supported:
            print("Adaptive elasticity is unavailable.")
            return
        result = await robot.run(SetAdaptiveElasticity(True))
        print(result.phase, result.reason)

asyncio.run(main())
```

Expect `commanded_unverified` in either mode. The service sent the command. The controller provides no confirmation of this setting. Check the physical arm. The [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md#adaptive-elasticity) describes the controller command.

## Static checking

To catch out-of-range literals before you run a program, install mypy in the SDK environment and add the following lines to `mypy.ini`.

```ini
[mypy]
plugins = lite3.sdk.mypy_plugin
```

Run `python -m mypy --check-untyped-defs your_program.py` to include functions without type annotations. The plugin checks literal angles and simple arithmetic. For example, it flags `ArmTargets(elbow=Deg(90 + 1))` because the result exceeds 90°. The SDK also checks computed values when you create or submit the action.

[^docs/arm/#model]: The drawing uses the supplied R5 STEP model and additional artwork made with ChatGPT. The [joint diagram metadata](assets/images/r5-joints-overview.svg) identifies the manual and hardware observations used for the directions.
