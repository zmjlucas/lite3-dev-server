# R5 arm control

The examples use the Python SDK. Replace the URL with your service address. See [Set up an SSH tunnel](index.md#set-up-an-ssh-tunnel) for a local address.

## Joint names

The SDK uses five names: `base`, `shoulder`, `elbow`, `wrist`, and `hand`. The `hand` name refers to the gripper.

!!! example "Image placeholder"
    An image of the R5 arm with the five joint names. Before you add the image, make sure the labels agree with the hardware or the manufacturer's material.

*Rendered using publically available model file*[^/docs/arm/#model].

## Before hardware motion

Clear the arm's work area and make sure cables can move freely. Use a physical stop procedure that works without the service.

!!! warning "Arm motion"
    The service has no physical stop or hold command known to stop or hold this arm. The service cannot show that the arm stops or holds its position. The service does not enforce software joint limits. Use target values that are safe for your arm.

The first arm action after service start must give absolute targets for all five joints. A restart, reconnect, or transport error clears these saved targets. Supply all five again before a jog or partial target action.

Controller feedback angles can be different from command coordinates. Find safe command values for your arm before use. A target sent to the controller can reach it after a stop command. See the [R5 hardware guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/R5_DIAGNOSTICS.md) for the current limits and test status.

## Set absolute targets

Use `ArmTargets` along with `ArmAction` to send absolute targets.

```python
from lite3_dev_server import ArmAction, ArmTargets, AsyncManagedClient, Deg

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run(ArmAction(
        ArmTargets(
            base = Deg(0.0),
            shoulder = Deg(0.0),
            elbow = Deg(0.0),
            wrist = Deg(0.0),
            hand = Deg(0.0)
        ),
        duration=2.0
    ))

    print(result.phase, result.reason, result.cleanup_error)
```

Use `Deg(...)` for degrees or `Rad(...)` for radians. Targets, speed, and acceleration in one action must use the same unit. Tolerance can use either unit and defaults to one degree. Feedback fields that end in `_deg` use degrees.

!!! note "Angle warnings"
    `Deg(0)` and `Deg(0.0)` do not trigger a warning. A nonzero degree value with magnitude below $\frac{\pi}{4}$, such as `Deg(0.5)`, or a radian value with magnitude above $4\pi$ triggers a `UserWarning`. Check that the unit is correct. The warning does not reject the action.

After the first complete target, omitted joints keep their last submitted target. The requested duration is a minimum; speed and acceleration can make the planned duration longer.

## Move one joint

A jog changes one joint relative to its last submitted target. Complete the five-joint action in [Set absolute targets](#set-absolute-targets) first. Make sure the direction and movement are safe for your arm.

```python
from lite3_dev_server import ArmJog, AsyncManagedClient, Deg

async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
    result = await robot.run(ArmJog(
        "elbow",
        delta=Deg(1),
        speed=Deg(1)
    ))

    print(result.phase, result.reason, result.cleanup_error)
```

The example sends a one-degree target change at a speed of one degree per second. The saved target can be different from the arm's current physical position.

## Read arm feedback

```python
from lite3_dev_server import AsyncManagedClient

async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
    state = await robot.get_arm_state()
    print("Observed:", state.observed)
    if state.observed:
        print("Joint angles in degrees:", state.position_deg)
```

When `observed` is true, `position_deg` contains the controller-reported angles. Read [Before hardware motion](#before-hardware-motion) before you use these values to plan a command.

## Read the result

| Result | Meaning |
| --- | --- |
| `completed` | Two current controller samples met the target tolerance. |
| `commanded_unverified` | The service sent the targets. Feedback did not show the target positions within tolerance before the deadline. |
| `timed_out` | The client reached its deadline. Examine the available operation data. |
| `fault`, `cancelled`, or `unknown` | The action failed, was cancelled, or its outcome is uncertain. Read `reason` and `cleanup_error`. |

!!! caution "After an uncertain result"
    Examine the arm and the result before you send a new command. A completed result does not show that the arm stops.

[^/docs/arm/#model]: Rendered using publically available model file, with secondary drawings.
