# Lite3 dog control

The examples use `AsyncManagedClient`. Replace the URL with your service address. See [Set up an SSH tunnel](index.md#set-up-an-ssh-tunnel) for a local address.

## Before motion

Put the robot in a clear area. Keep people and objects away from its movement path. Use a physical stop procedure that works without the service.

!!! warning "Physical stop"
    The service can send stop commands. Its results do not show that the robot stops. Make sure you can stop the robot independently before you send motion commands.

The service must receive stationary, balanced feedback for posture changes and timed actions. The feedback must be less than 0.5 seconds old. The robot must send its state to the service host on the configured UDP port. The default port is `43897`. See [Read dog state](#read-dog-state) before you start.

## Read dog state

This read does not take control of the robot:

```python
import asyncio
from lite3_dev_server import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        dog = await robot.get_dog_status()
        print("Posture:", dog.feedback.posture)
        print("Fresh feedback:", dog.feedback.fresh)
        print("Motion ready:", dog.feedback.motion_ready)
        print("Reason:", dog.feedback.reason)

asyncio.run(main())
```

`posture` can be `standing`, `lying`, or `unknown`. If feedback is missing or old, read `reason` and see [Connection faults](troubleshooting.md#connection-faults). An `unknown` posture can also occur during supported cold-start preparation.

## Stand up and lie down

This program sends a stand-up command. The `if_not` method also accepts a dog that is standing.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        result = await robot.stand_up_if_not()
        print(result.phase, result.reason, result.cleanup_error)

asyncio.run(main())
```

Use `await robot.lie_down_if_not()` to send a lie-down command. The strict methods `stand_up()` and `lie_down()` return an error result if the dog is in the target posture. Current feedback is necessary for each command. Read the result before you send a new command.

## Move and turn

This example sends a command to move forward for one second. The managed client prepares the dog and releases control after the action.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient, DogAction

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        result = await robot.run(DogAction("forward", duration=1.0))
        print(result.phase, result.reason, result.cleanup_error)

asyncio.run(main())
```

Use `backward`, `turn_left`, or `turn_right` in place of `forward`. For a turn, set `speed` in radians per second, for example `DogAction("turn_left", speed=0.2, duration=1.0)`. The duration must be greater than zero and at most 10 seconds. Turn speed must be greater than zero and at most `0.3` rad/s.

## Speed and mode

Forward and backward actions use the selected speed level. The nominal maximum speeds are `0.5`, `1.3`, and `2.5` m/s for `low`, `medium`, and `high`. Hardware tests are necessary to establish actual motion and stopping distance.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        result = await robot.set_speed("low")
        print(result.phase, result.reason)
        print("Selected level:", await robot.get_speed())

asyncio.run(main())
```

Use `await robot.set_autonomous(True)` to send an autonomous-mode command. Use `False` for manual mode. The dog must be idle and have current, stationary feedback. Hardware returns `commanded_unverified` after the command is sent. The available feedback cannot show the selected mode. A subsequent action can select its own mode.

## Action sequences

A sequence holds one control lease for its steps. The `completed_only` policy stops the sequence if a step has a different result.

```python
import asyncio
from lite3_dev_server import AsyncManagedClient, DogAction, SetSpeed

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        result = await robot.run_sequence(
            [SetSpeed("low"), DogAction("forward", duration=1.0),
             DogAction("turn_left", speed=0.2, duration=0.5)],
            policy="completed_only",
        )
        print("Sequence:", result.phase, result.reason, result.cleanup_error)
        for step in result.results:
            print("Step:", step.action_id, step.phase, step.reason)

asyncio.run(main())
```

The sequence result includes the attempted steps. A cleanup error can make the sequence result uncertain even if a step completed. See [Run actions and read results](sdk-cli.md#run-actions-and-read-results).
