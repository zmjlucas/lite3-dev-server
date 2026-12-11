# R5 arm control

## Joint names

[![R5 arm joint names, command limits, and positive motion directions](assets/images/r5-joints-overview.svg)](assets/images/r5-joints-overview.svg)

Figure: R5 arm joints and positive command directions[^docs/arm/#model]. [View full size](assets/images/r5-joints-overview.svg).

!!! note "Base rotation direction"
    A positive `base` target specifies a counterclockwise angle from the zero position, viewed from above. This direction comes from a hardware test. The R5 product manual, section 5.2.2, states that a positive value turns clockwise. The manual gives no viewing direction.

## Before hardware motion

Clear the arm's work area and make sure cables can move freely. Use a physical stop procedure that works without the service.

!!! warning "Arm motion"
    The service has no physical stop or hold command known to stop or hold this arm. Check that target values are safe for your arm and its surroundings.

Before every action or jog, the server queries the controller with `T=105` for all five joint angles. You can start with a partial target or a jog, including after reconnect or an adaptive elasticity change.

!!! warning "Movement of omitted joints"
    Each `T=122` command includes all five joints. The server fills omitted joints from the new feedback sample. If a feedback angle differs from the command angle for the same physical pose, an omitted joint can move. Check clearance for the whole arm. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md).

## Joint and speed limits

| Command | Allowed range |
| --- | --- |
| `base` target | $[−180^{\circ}, 180^{\circ}]$ |
| `shoulder`, `elbow`, `wrist` targets | $[−90^{\circ}, 90^{\circ}]$ |
| `hand` target | $[−45^{\circ}, 45^{\circ}]$ |
| Speed | $(0^{\circ}/\mathrm{s}, 360^{\circ}/\mathrm{s})$ |

Command limits apply to each explicit target. A jog adds its delta to the observed joint angle. If the result exceeds the command limit, the operation returns `failed` before writing a target. The server logs a warning for a finite feedback angle outside a limit and keeps its value. An omitted joint can therefore receive that same angle in a command.

!!! warning "Speed limit compatibility"
    Arm commands now reject speeds of 0°/s and 360°/s. In radians, use a speed greater than 0 and less than $2\pi$ rad/s. Update existing commands that use either endpoint. Zero-degree joint targets remain valid.

The default speed is 1°/s for a jog and 10°/s for an absolute target action.

### Static checking

`ArmTargets` fields and arm speed parameters carry `typing.Annotated` range metadata. The metadata marks each endpoint as inclusive or exclusive. The SDK also includes an optional mypy plugin that checks literal `Deg(...)` and `Rad(...)` values and simple literal arithmetic. Install mypy and add this to your project's `mypy.ini`:

```ini
[mypy]
plugins = lite3.sdk.mypy_plugin
```

Run mypy on your code after installing the SDK. Computed values are checked at runtime when an action is constructed or submitted. Without the plugin, ordinary type checkers check the underlying `Deg`/`Rad` type and leave the range metadata to other tools. Python 3.8 installations use `typing_extensions` for these annotations.

## Set adaptive elasticity

Use `SetAdaptiveElasticity` to request the R5 controller's adaptive elasticity mode:

```python
from lite3.sdk import AsyncManagedClient, SetAdaptiveElasticity

async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
    result = await robot.run(SetAdaptiveElasticity(True))
    print(result.phase, result.reason, result.cleanup_error)
```

This example skips the default startup status output and sends the mode command explicitly. Use `False` to request the disabled mode. Check the arm after a mode change.

!!! warning "Check the arm"
    A mode change can affect holding torque and cause the arm to move or drop. `commanded_unverified` confirms that the service sent the command; it does not confirm the controller mode or physical effect. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md#adaptive-elasticity).

## Set absolute targets

Use `ArmTargets` along with `ArmAction` to send absolute targets.

```python
import asyncio
from lite3.sdk import ArmAction, ArmTargets, AsyncManagedClient, Deg

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(ArmAction(
            ArmTargets(
                base = Deg(0.0),
                shoulder = Deg(0.0),
                elbow = Deg(0.0),
                wrist = Deg(0.0),
                hand = Deg(0.0)
            )
        ))

        print(result.phase, result.reason, result.cleanup_error)

asyncio.run(main())
```

Use `Deg(...)` for degrees or `Rad(...)` for radians. Targets, speed, and acceleration in one action must use the same unit. Tolerance can use either unit independently. Feedback fields that end in `_deg` use degrees.

!!! note "Angle warnings"
    `Deg(0)` and `Deg(0.0)` do not trigger a warning. A nonzero degree value with magnitude below $\frac{\pi}{4}$, such as `Deg(0.5)`, or a radian value with magnitude above $4\pi$ triggers a `UserWarning`. Check that the unit is correct. The warning does not reject the action.

You can specify one or more joints. By default the server sends one complete target when a write is needed. Set `interpolation="quintic"` to stream a smooth trajectory from the measured pose.

## Set completion tolerance

The server compares each of the five feedback angles with its joint goal. The tolerance is the maximum allowed error for each joint, including omitted joints. The default is `Deg(5)`.

The action timeout starts after the first fresh feedback read and defaults to 30 seconds. For example, use `ArmAction(ArmTargets(elbow=Deg(5)), timeout=8)` to allow 8 seconds. An absolute action already within tolerance can finish with zero writes when the controller reports `move=0`. If the controller still reports movement, the gateway keeps polling.

After target writes, the first fresh sample with `move=0` decides the result. At the deadline the server stops sending trajectory targets and starts a fresh feedback query. It checks all five joints even if this sample still reports `move=1`. The read and result can finish after the deadline.

!!! caution "Check the physical arm"
    Feedback age starts at the service's query. The controller values can differ from the physical pose. Check the arm to confirm its position and that it has stopped.

Use `set_default_tolerance()` to change the default for your Python process. Use `get_default_tolerance()` to read it:

```python
from lite3.sdk import Deg, get_default_tolerance, set_default_tolerance

set_default_tolerance(Deg(3))
print(get_default_tolerance())  # Deg(value=3)
```

The value must be a finite, nonnegative `Deg(...)` or `Rad(...)`. Call `set_default_tolerance(Deg(5))` to restore the initial default.

`ArmAction` and `ArmJog` store the current default when you create them. Both managed clients use that stored value. Existing action objects retain their tolerance when you change the default. `DevClient.arm_action()` and `DevClient.arm_jog()` use the current default when called with an omitted or `None` tolerance.

To select a tolerance for one action, supply `tolerance=`. This value takes precedence over the global default:

```python
from lite3.sdk import ArmJog, Deg

action = ArmJog("elbow", delta=Deg(1), speed=Deg(1), tolerance=Deg(1))
```

!!! note "Setting scope"
    The setting applies to all SDK clients in the current Python process. A new process starts with `Deg(5)`. Each separately launched CLI command uses 5° unless you supply `--tolerance`. HTTP requests that omit `tolerance` use the server's 5° default.

## Move one joint

A jog adds a relative angle to the new measurement for one joint. Make sure its direction and the full arm movement are safe.

```python
from lite3.sdk import ArmJog, AsyncManagedClient, Deg

async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
    result = await robot.run(ArmJog(
        "elbow",
        delta=Deg(1),
        speed=Deg(1)
    ))

    print(result.phase, result.reason, result.cleanup_error)
```

For example, an elbow measurement of 12° and a delta of +1° give a goal of 13°.

## Read arm feedback

This example skips the default startup status output and reads arm feedback.

```python
from lite3.sdk import AsyncManagedClient

async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
    state = await robot.get_arm_state()
    print("Observed:", state.observed)
    if state.observed:
        print("Joint angles in degrees:", state.position_deg)
```

When `observed` is true, `position_deg` contains the feedback angles in degrees. Read [Before hardware motion](#before-hardware-motion) before you use these values to plan a command.

!!! note "Feedback request timeout"
    Managed clients give observation requests 5 seconds. `DevClient` and the CLI use a 2-second request timeout by default. For a slow arm, use `DevClient("http://192.168.1.103:8080", timeout=5)` or add `--timeout 5` to the CLI command. This gives the client more time to receive the reply.

!!! note "Shoulder feedback"
    A positive shoulder angle moves the arm forward from its zero position. The controller's raw `T=1051` shoulder feedback uses the opposite sign convention to shoulder targets. The service reverses that sign before it uses or returns the feedback. For example, raw `s = -π/4` radians becomes +45° in `position_deg` and the operation's `observed_position_deg`. The magnitude stays the same and can differ from the target. Check the physical arm before you use feedback to plan a movement.

## Read the result

| Result | Meaning |
| --- | --- |
| `completed` | All five feedback angles were within the selected tolerance, including its boundary. |
| `failed` | At least one joint missed its goal, or the calculated jog target exceeded a command limit. Read `reason`. |
| `timed_out` | Managed preparation or another managed stage reached its time limit. Read the reason and the available operation data. |
| `fault`, `cancelled`, or `unknown` | The action failed, was cancelled, or its outcome is uncertain. Read `reason` and `cleanup_error`. |

!!! caution "After an uncertain result"
    Compare the full goal (`target_position_deg`), the last actual write (`commanded_position_deg`), and the latest feedback (`observed_position_deg`, `observed_moving`). With zero writes the last command is empty. An interrupted trajectory can end with an intermediate last command. Even a completed result can report movement. Check the physical arm before the next command.

[^docs/arm/#model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
