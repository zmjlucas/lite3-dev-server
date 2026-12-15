# Lite3 dog control

[Read the dog's posture](#read-dog-state) before you request movement. Use [`DogPosture`](#stand-up-and-lie-down) to stand up or lie down. For a [walk or turn](#move-and-turn), `DogAction` prepares the dog to stand if necessary.

These examples use the [default strict mode](sdk-cli.md#action-verification). The argument `startup_hook=None` skips the [startup report](startup-hook.md#skip-the-startup-report) so you can see the output from each example.

## Read dog state

You can read the latest feedback while another client controls the dog. Check the age of the sample before you use the posture.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        dog = await robot.get_dog_status()
        feedback = dog.feedback
        print("Posture:", feedback.posture)
        print("Fresh:", feedback.fresh, "Age (s):", feedback.age_s)
        print("Ready for motion:", feedback.motion_ready)
        print("Balance lost:", feedback.balance_lost)
        print("Reason:", feedback.reason)

asyncio.run(main())
```

| Reading | How to use it |
| --- | --- |
| `fresh=False` | Check `reason`. Feedback can be missing or more than 0.5 seconds old. See [Connection faults](troubleshooting.md#connection-faults). |
| `posture="standing"` or `"lying"` | The latest sample shows a stationary posture. You can choose a [posture request](#stand-up-and-lie-down) from this reading. |
| `posture="unknown"` | Check what the dog is doing. For example, a walking dog can report `motion_ready=True` and `posture="unknown"`. Read the status again when the dog is stationary. |
| `balance_lost=True` | Inspect the dog before you request more movement. See [Loss of balance](#loss-of-balance). |

## Before motion

!!! warning "Prepare to stop the robot"
    Clear the entire path, including the space for a turn. Keep people away and make sure you can stop the robot independently of the software. The service can confirm that it sent a stop command. Watch the dog to confirm that it has stopped.

## Stand up and lie down

Use `standUpIfNot` when the dog could be lying down or standing. If it is already standing, the service skips the posture change.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogPosture

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        result = await robot.run(DogPosture("standUpIfNot"))
        print(result.phase, result.reason)
        dog = await robot.get_dog_status()
        print("Reported posture:", dog.feedback.posture)

asyncio.run(main())
```

For a conditional lie-down, replace `DogPosture("standUpIfNot")` with `DogPosture("lieDownIfNot")`. If your program requires a specific starting posture, use `"standUp"` from lying or `"lieDown"` from standing. These requests fail if the dog is already in the requested posture.

!!! caution "Check the posture before you try again"
    The same command switches the dog in both directions. If the service sends the command and cannot confirm the new posture within the 10-second transition window, strict mode raises `VerificationError`. Inspect the dog and read its status before another request. A second switch can reverse the first one.

At startup, `feedback.initialization` can show `"awaiting_first_stand"`. In that case the service checks that the dog is balanced and stationary before it permits a first stand. If the posture stays `"unknown"`, check `feedback.reason` and [the feedback connection](troubleshooting.md#connection-faults).

## Move and turn

This example requests movement to the dog's left at 0.1 m/s for one second. [Clear the path](#before-motion) on that side and allow space for the dog to stand up and stop. Check the actual speed and stopping distance on your robot.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        action = DogAction("move_left", speed=0.1, duration=1.0)
        result = await robot.run(action)
        print(result.phase, result.reason_code, result.reason)

asyncio.run(main())
```

A `completed` result means the timed command ran for the requested duration. To check how the dog moved, compare the [measured velocity](browser-console.md#dog-feedback) with the requested speed and observe the dog.

!!! note "Heading during a sideways move"
    `move_left` and `move_right` request sideways motion with zero forward speed and zero turn rate. All four `move_` actions use the same feedback checks. The dog can drift slightly in heading. The camera view also changes as the dog moves past objects.

### Speed and mode

Choose the direction with the action name. Supply a positive speed for movement. A speed of zero requests zero velocity for the full duration.

| Action name | Speed range | Default speed |
| --- | --- | --- |
| `"move_forward"` or `"move_backward"` | 0 to 1 m/s | 0.1 m/s |
| `"move_left"` or `"move_right"` | 0 to 0.5 m/s | 0.1 m/s |
| `"turn_left"` or `"turn_right"` | 0 to 0.3 rad/s | 0.2 rad/s |

All speed ranges include the endpoints. The duration defaults to one second and must be greater than zero and at most 10 seconds. To move right, use `DogAction("move_right")`. To turn left in place, use `DogAction("turn_left", speed=0.2, duration=1.0)`.

`duration` sets the requested movement time. The [action timeout](sdk-cli.md#action-timeouts) limits how long the action can run. For example, a 1-second timeout cuts a 2-second walk short. The step reports `timed_out` and any subsequent steps stay unexecuted.

### Feedback during movement

In strict mode, the client needs fresh standing feedback to start walking or turning. If a required check fails, inspect `error.result` as shown in [Run actions and read results](sdk-cli.md#run-actions-and-read-results).

In [relaxed mode](sdk-cli.md#action-verification), the client can start movement with missing posture feedback. It skips the automatic posture switch in that case. A result with `phase="completed"` and `reason_code=ReasonCode.FEEDBACK_UNAVAILABLE` means that the time elapsed with a gap in feedback.

### Loss of balance

!!! warning "If the dog loses balance"
    A confirmed loss of balance blocks or interrupts walks, turns and direct velocity commands in both modes. During movement the service also releases control, which can interrupt an arm operation. Inspect both devices if you were using the arm.

Look for `ReasonCode.DOG_UNBALANCED` in the result or in `ExecutionError.result`. Stop the routine and check the dog's position. The balance flag alone cannot tell you if the dog is upside down. The SDK has no automatic recovery action to turn it upright.

Read `dog.feedback` again. The service keeps `balance_lost=True` until a fresh sample confirms recovery. Decide which step to run after you check the dog and the path.

## Action sequences

Use `run_sequence()` to walk and then turn under one control lease. The lease gives a single client control of both the dog and arm. Consecutive walks and turns can follow one another without a pause.

!!! warning "Check the full path"
    Allow space for both steps. If you need to inspect the dog between movements, call `run()` separately for each one.

```python
import asyncio
import lite3.sdk as sdk

def show_steps(result: sdk.SequenceResult) -> None:
    print("Sequence:", result.status, result.reason)
    for number, step in enumerate(result.trace, start=1):
        if step is None:
            print(number, "No result")
        else:
            print(number, step.phase, step.reason_code, step.reason)

async def main():
    actions = [
        sdk.DogAction("move_forward", speed=0.1, duration=1.0),
        sdk.DogAction("turn_left", speed=0.2, duration=0.5),
    ]
    async with sdk.AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        try:
            result = await robot.run_sequence(actions)
        except (sdk.VerificationError, sdk.ExecutionError, sdk.CleanupError) as error:
            if isinstance(error.result, sdk.SequenceResult):
                show_steps(error.result)
            raise
        show_steps(result)

asyncio.run(main())
```

If the dog loses balance during the walk, the SDK stops the sequence before the turn. The first trace entry describes the walk. The second is `None`. Check the dog and the [reason for the interruption](troubleshooting.md#troubleshoot-a-stopped-sequence) before you decide where to resume.

## Keep the dog standing

Choose the action that matches the reason for the pause. Import it from `lite3.sdk` and call it inside the client context.

| Goal | Call |
| --- | --- |
| Stand in place for two seconds | `await robot.run(StandStill(duration=2))` |
| Wait two seconds without sending a movement command | `await robot.run(Stall(duration=2))` |
| Keep the dog standing and retain control between calls | `await robot.run(SetHolding(True))` |

With holding enabled, the client renews the lease. Other clients must wait to control either device. If an action leaves the dog lying down, the client prepares it to stand again. Release the hold before you request a lasting lie-down.

The example keeps the dog standing while you read its feedback. Use `SetHolding` with `run()`, outside the list you pass to `run_sequence()`.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, SetHolding

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        await robot.run(SetHolding(True))
        try:
            dog = await robot.get_dog_status()
            print("Standing:", dog.feedback.standing)
        finally:
            result = await robot.run(SetHolding(False))
            print("Release:", result.phase, result.reason)

asyncio.run(main())
```

A cancelled release can leave holding active. If the release fails, read `(await robot.get_status()).lease_active` while the client is open and [check the error](troubleshooting.md#troubleshoot-a-stopped-sequence). Closing the client releases any lease it still holds.

In relaxed mode, `StandStill` and `SetHolding(True)` can return `commanded_unverified` when feedback is missing. Check the dog before relying on its posture.

## Switch crawl height

`ToggleCrawl()` switches between normal and crawl height. Start with the dog standing still. Strict mode requires fresh confirmation of that posture.

!!! warning "Check clearance"
    Measure the height of the entire robot, including the arm and its load. Check the height again after preparation, movement and stopping before you use a low passage. The service cannot measure the resulting height.

```python
import asyncio
from lite3.sdk import AsyncManagedClient, ToggleCrawl

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        result = await robot.run(ToggleCrawl())
        print(result.phase, result.reason)

asyncio.run(main())
```

Expect `commanded_unverified` after the service sends the switch command, even in strict mode. Inspect the current height before another request. A second switch can reverse the first one.

Relaxed mode can allow a switch when feedback is missing. A fresh reading that shows the dog lying down blocks the request in both modes.

## Select a control mode

Timed walks and turns select autonomous mode as part of preparation. To request a mode separately, wait until the dog is idle. Import `SetAutonomous` from `lite3.sdk` and use `await robot.run(SetAutonomous(True))` for autonomous mode or `False` for manual mode.

Strict mode requires current feedback from a stationary dog. Relaxed mode can send the request when posture feedback is missing. Expect `commanded_unverified` because the controller gives no confirmation of the selected mode. A later action can change it.

For direct velocity commands or manual lease control, see [Direct dog control](sdk-cli.md#direct-dog-control).
