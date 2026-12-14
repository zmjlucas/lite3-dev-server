# R5 arm control

## Joint names

[![R5 arm joint names, command limits, and positive motion directions](assets/images/r5-joints-overview.svg)](assets/images/r5-joints-overview.svg)

Figure: R5 arm joints and positive command directions[^docs/arm/#model]. [View full size](assets/images/r5-joints-overview.svg).

!!! bug "Base rotation direction"
    From hardware tests, we discover that a positive `base` target specifies a counterclockwise angle from the zero position, viewed from above. This is different from what the R5 manual states.

## Before hardware motion

Clear the arm's work area and make sure cables can move freely. Use a physical stop procedure that works without the service.

!!! warning "Arm motion"
    The service has no physical stop or hold command known to stop or hold this arm. Check that target values are safe for your arm and its surroundings.

## Joint and speed limits

| Command | Allowed range |
| --- | --- |
| `base` target | $[−180^{\circ}, 180^{\circ}]$ |
| `shoulder`, `elbow`, `wrist` targets | $[−90^{\circ}, 90^{\circ}]$ |
| `hand` target | $[−45^{\circ}, 45^{\circ}]$ |
| Speed | $(0^{\circ}/\mathrm{s}, 360^{\circ}/\mathrm{s})$ |

Command limits apply to each explicit target. A jog adds its delta to the observed joint angle. If the calculated target exceeds a limit, the operation reports `failed` with `ReasonCode.COMMAND_CONSTRUCTION_FAILED` and zero writes. Both [verification modes](sdk-cli.md#action-verification) stop the execution.

The server logs a warning for a finite feedback angle outside a limit and keeps its value. An omitted joint can therefore receive that same angle in a command.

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

Use `SetAdaptiveElasticity` to request the R5 controller's adaptive elasticity mode. To check support, read `arm = await robot.get_arm_status()`. If `arm.capabilities` is available, check `arm.capabilities.adaptive_elasticity_supported`. The operation record can be `None` until the first request.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, SetAdaptiveElasticity

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        result = await robot.run(SetAdaptiveElasticity(True))
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

This example skips the default startup status output and sends the mode command explicitly. Use `False` to request the disabled mode. Check the arm after a mode change.

!!! warning "Check the arm"
    A mode change can affect holding torque and cause the arm to move or drop. Both modes accept `commanded_unverified` for this command. The service can confirm delivery. The controller provides no readback of the setting. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md#adaptive-elasticity).

## Set absolute targets

Pass one or more joint angles to `ArmTargets` and give it to `ArmAction`. The default sends a single target when a write is needed. To stream a smooth trajectory from a measured pose, use `interpolation="quintic"`.

```python
import asyncio
from lite3.sdk import ArmAction, ArmTargets, AsyncManagedClient, Deg

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        targets = ArmTargets(
            base=Deg(0),
            shoulder=Deg(0),
            elbow=Deg(0),
            wrist=Deg(0),
            hand=Deg(0),
        )
        result = await robot.run(ArmAction(targets))
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

Use `Deg(...)` for degrees or `Rad(...)` for radians. Targets, speed, and acceleration in one action must use the same unit. Tolerance can use either unit independently. Feedback fields that end in `_deg` use degrees.

!!! note "Angle warnings"
    `Deg(0)` and `Deg(0.0)` do not trigger a warning. A nonzero degree value with magnitude below $\frac{\pi}{4}$, such as `Deg(0.5)`, or a radian value with magnitude above $4\pi$ triggers a `UserWarning`. Check that the unit is correct. The warning does not reject the action.

## Starting position for arm commands

The R5 requires all five joint angles in a target command (`T=122`). The service first requests a fresh position (`T=105`). Strict mode requires this measurement for every target action and jog. In [relaxed mode](sdk-cli.md#action-verification), the required inputs depend on the command.

| Request | Can relaxed mode proceed without a fresh starting position? |
| --- | --- |
| `ArmAction` with all five targets and no interpolation | Yes, if the connection can still write. The service uses the supplied angles and records `initial_feedback_unavailable=True`. |
| `ArmAction` with one or more omitted joints | No. The service needs the current angles for the omitted joints. |
| `ArmAction` with `interpolation="quintic"` | No. The service needs a measured starting pose to plan the trajectory, even with all five targets. |
| `ArmJog` | No. The service needs the current angle to calculate and check the new target. |
| `SetAdaptiveElasticity` | Yes. The requested setting determines the command in both modes. |

The service never fills a missing angle from a previous command. If the optional query receives no reply, the connection can remain usable. A serial transport failure requires a reconnect. A [preparation timeout](sdk-cli.md#action-timeouts) stops the action in both modes.

!!! example "An absolute target and a jog"
    If the elbow is at 12°, a jog of +1° gives a target of 13°. Without the measurement, the service cannot calculate that target. A direct command with all five angles already contains every value needed for the write.

## Set completion tolerance

The server compares each of the five feedback angles with its joint goal. The tolerance is the maximum allowed error for each joint, including omitted joints. The default is `Deg(5)`.

The initial read uses the preparation budget. The action timeout normally starts at the first fresh reading. If a complete direct command proceeds without that reading, the clock starts when the service begins the first target write. The default is 30 seconds. For example, `ArmAction(ArmTargets(elbow=Deg(5)), timeout=8)` allows 8 seconds.

For an absolute target already within tolerance, the service can skip the write. A jog still uses its delta. If the controller reports movement, the service keeps polling. The default frequency is 20 Hz. Use `get_default_completion_frequency()` or `set_default_completion_frequency(hz)` from `lite3.sdk` to read or change it.

After a complete target write, the first fresh reading with `move=0` before the deadline decides the result. If the controller continues to report movement, the service starts a final query at the deadline. It checks all five angles even if that sample still reports `move=1`. The SDK warns about the movement flag even when the angles pass. The final read can finish after the deadline. Relaxed mode waits for the same checks.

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
import asyncio
from lite3.sdk import ArmJog, AsyncManagedClient, Deg

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        result = await robot.run(ArmJog("elbow", delta=Deg(1), speed=Deg(1)))
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

See [Starting position for arm commands](#starting-position-for-arm-commands) for the measurement required by a jog.

## Read arm feedback

This example skips the default startup status output and reads arm feedback.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        state = await robot.get_arm_state()
        print("Observed:", state.observed)
        if state.observed:
            print("Joint angles in degrees:", state.position_deg)

asyncio.run(main())
```

When `observed` is true, `position_deg` contains the feedback angles in degrees. Read [Before hardware motion](#before-hardware-motion) before you use these values to plan a command.

To inspect the last sample without requesting a serial read, use `arm = await robot.get_arm_status()`. Check `arm.cached_feedback` for `None` before reading its `position_deg`, `age_s` and `fresh` fields.

In read-only mode, `arm.connected` reports the connection state and `arm.reconnect_required` indicates a transport fault. The observation gateway sets `arm.closed` to `True` when it shuts down. A field can be `None` if the service omits it.

!!! note "Feedback request timeout"
    Managed clients give observation requests 5 seconds. `DevClient` and the CLI use a 2-second request timeout by default. For a slow arm, use `DevClient("http://192.168.1.103:8080", timeout=5)` or add `--timeout 5` to the CLI command. This gives the client more time to receive the reply.

!!! note "Shoulder feedback"
    A positive shoulder angle moves the arm forward from its zero position. The controller's raw `T=1051` shoulder feedback uses the opposite sign convention to shoulder targets. The service reverses that sign before it uses or returns the feedback. For example, raw `s = -π/4` radians becomes +45° in `position_deg` and the operation's `observed_position_deg`. The magnitude stays the same and can differ from the target. Check the physical arm before you use feedback to plan a movement.

## Read the result

For managed actions, inspect `result.phase` and `result.reason_code`. In strict mode, read the same fields on `error.result` when the call raises. If `result.operation` is available, check its `kind` before reading the command details.

| `operation.kind` | Status field | Available evidence |
| --- | --- | --- |
| `hardware_targets` | `arm.hardware_operation` | For targets and jogs, compare the goal, last write and measured angles. |
| `adaptive_elasticity` | `arm.elasticity_operation` | Check the requested `enabled` value and the number of writes. The controller provides no mode readback. |

The next table shows the step phase and the corresponding `ReasonCode` member when available.

| Phase and reason | Evidence and consequence |
| --- | --- |
| `completed` | All five angles were within tolerance, including the boundary. A verified skip has `writes == 0`. |
| `failed` with `TARGET_OUTSIDE_TOLERANCE` | The full target was sent. At least one joint missed its goal. Strict mode raises `VerificationError`. Relaxed mode warns and can continue. |
| `commanded_unverified` with `FEEDBACK_UNAVAILABLE` | The service sent the full target but could not obtain a final reading. The same verification rule applies. |
| `failed` with `FEEDBACK_UNAVAILABLE` or `COMMAND_CONSTRUCTION_FAILED` | The starting measurement was missing, a skip could not be confirmed, or the calculated jog exceeded its limit. No target was sent. Both modes stop. |
| `failed` with `INCOMPLETE_COMMAND` | The service never sent the final goal. A trajectory may have ended at an intermediate point, or an initially skipped target moved outside tolerance. Both modes stop. |
| `timed_out`, `fault`, `cancelled` or `unknown` | Execution stopped. Check the reason, action ID and last available operation before deciding what to do next. |

!!! example "A hand target misses by 6°"
    The hand target is 6° and the controller reports 0°. The 6° error exceeds the 5° tolerance. The step stays `failed` even if a relaxed sequence finishes. See the [example log messages](sdk-cli.md#errors-and-logs).

!!! caution "After an uncertain result"
    Compare the full goal (`target_position_deg`), the last actual write (`commanded_position_deg`) and the latest available feedback (`observed_position_deg`, `observed_moving`). If the final reading is missing, the latest available reading can predate the write. With zero writes, `commanded_position_deg` is `None`. Check the physical arm before the next command.

[^docs/arm/#model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
