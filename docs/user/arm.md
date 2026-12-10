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

!!! warning "Managed client startup"
    The default [startup hook](startup-hook.md) sends the adaptive elasticity command when you enter a managed client context. It can affect holding torque and clear saved joint targets. Prepare the arm before you enter the context.

The first arm action after service start must give absolute targets for all five joints. A restart, reconnect, or transport error clears these saved targets. Supply all five again before a jog or partial target action.

Feedback angles can differ from command targets. Find safe command values for your arm before use. A target sent to the controller can reach it after a stop command. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md) for the current limits and test status.

## Joint and speed limits

| Command | Allowed range |
| --- | --- |
| `base` target | $[−180^{\circ}, 180^{\circ}]$ |
| `shoulder`, `elbow`, `wrist` targets | $[−90^{\circ}, 90^{\circ}]$ |
| `hand` target | $[−45^{\circ}, 45^{\circ}]$ |
| Speed | $(0^{\circ}/\mathrm{s}, 360^{\circ}/\mathrm{s})$ |

An invalid target or speed rejects the whole request. A jog is checked against its resulting target, using the last target the service submitted. Reported feedback remains available even when it lies outside the command ranges.

!!! warning "Speed limit compatibility"
    Arm commands now reject speeds of 0°/s and 360°/s. In radians, use a speed greater than 0 and less than $2\pi$ rad/s. Update existing commands that use either endpoint. Zero-degree joint targets remain valid.

When speed is omitted, a jog uses 1°/s. The first action uses 10°/s, and later actions use a planned speed up to 359°/s.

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

This example skips the default startup hook and sends the mode command explicitly. Use `False` to request the disabled mode. The action can run before the first five-joint target. After a mode command, send all five joint targets again before a jog or a partial target action.

!!! warning "Check the arm"
    A mode change can affect holding torque and cause the arm to move or drop. `commanded_unverified` confirms that the service sent the command; it does not confirm the controller mode or physical effect. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md#adaptive-elasticity).

## Set absolute targets

Use `ArmTargets` along with `ArmAction` to send absolute targets.

```python
from lite3.sdk import ArmAction, ArmTargets, AsyncManagedClient, Deg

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
```

Use `Deg(...)` for degrees or `Rad(...)` for radians. Targets, speed, and acceleration in one action must use the same unit. Tolerance can use either unit independently. Feedback fields that end in `_deg` use degrees.

!!! note "Angle warnings"
    `Deg(0)` and `Deg(0.0)` do not trigger a warning. A nonzero degree value with magnitude below $\frac{\pi}{4}$, such as `Deg(0.5)`, or a radian value with magnitude above $4\pi$ triggers a `UserWarning`. Check that the unit is correct. The warning does not reject the action.

After the first complete target, omitted joints keep their last submitted target. The default sends one complete target. Set `interpolation="quintic"` to request interpolation after the initial target.

## Set completion tolerance

Tolerance is the allowed difference between a requested target and its feedback angle during the completion check. The default is `Deg(5)`. The tolerance changes this check; commanded targets keep their specified values.

The completion check uses two consecutive feedback reads. Each read must finish within 2 seconds of its request. A completed result does not verify physical stopping.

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

A jog changes one joint relative to its last submitted target. Complete the five-joint action in [Set absolute targets](#set-absolute-targets) first. This example skips startup to keep those saved targets. Make sure the direction and movement are safe for your arm.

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

The example sends a one-degree target change at a speed of one degree per second. The saved target can be different from the arm's current physical position.

## Read arm feedback

This example skips startup and reads feedback without sending the default mode commands.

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
| `completed` | Two current controller samples met the target tolerance. |
| `commanded_out_of_tolerance` | The service sent the targets. Two consecutive fresh feedback samples did not meet the target tolerance within the verification window. |
| `timed_out` | The client reached its deadline. Examine the available operation data. |
| `fault`, `cancelled`, or `unknown` | The action failed, was cancelled, or its outcome is uncertain. Read `reason` and `cleanup_error`. |

!!! caution "After an uncertain result"
    Examine the arm and the result before you send a new command. For `commanded_out_of_tolerance`, read `reason` and the operation's `observed_position_deg` when available. A completed result does not show that the arm stops.

[^docs/arm/#model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
