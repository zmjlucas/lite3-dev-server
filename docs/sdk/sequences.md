# Prepare and run a sequence

Build a `Sequence` locally, check each step and save it as JSON. Construction validates arguments and leaves the robot untouched. Execution requires a [control session](control.md).

## Build and export

Save the example as `sequence.py`. Run `python sequence.py` in a new directory. It prints the step names and writes `approach.json` and `approach.py`. Keep those two files together.

```python
--8<-- "docs/sdk/examples/sequence.py"
```

`build()` prepares a checkpoint, two movements and a wait. A continuous group can contain timed dog translations and turns. The SDK submits the group together during a normal run. A pause takes effect at the next instruction boundary, after the group. `step()` lets you submit one instruction at a time.

To add a named arm pose, call `plan.save_pose("inspection", elbow=Deg(30))` and then `plan.move_to_pose("inspection")`. The JSON file includes the named pose. Review the starting position for each omitted joint.

## Run after review

!!! warning "The exported program can move the dog"
    The example requests forward motion and a left translation at 0.1 m/s for 0.5 seconds each. Confirm a stable standing posture, clear both paths and obtain the operator's approval. Stay ready to stop the robot independently.

Read `approach.json` and check the target in `approach.py`. Run `python approach.py` only when ready for the reviewed movement. It opens a control session and asks for `yes` at the checkpoint. Any other answer ends the run at that checkpoint.

Both export modes provide `build()` and `async def run(robot)`. The default `readable` mode embeds the instructions in Python. The `loader` mode reads a companion file next to the program when you build the sequence. Imports have no device effect. In a notebook, import the program and use `await approach.run(robot)` with an open robot. A caller without an interactive terminal receives the checkpoint result for a decision.

## Inspect the result

For a single pass, use `await plan.execute(control)`. To keep the current position, create `runner = plan.runner(control)` before starting. `await runner.run()` returns a `RunResult` with a phase, a zero-based `next_index`, a reason and one trace entry per instruction. `None` means no result was recorded for that instruction.

| Phase | Next action |
| --- | --- |
| `checkpoint` | Read `reason`. With explicit approval, call `runner.confirm()` and then `await runner.run()`. Confirmation alone sends no command. |
| `paused` | Inspect the trace. Continue with `await runner.step()` or `await runner.run()`. Use `runner.pause()` while a run is in progress to request a pause. |
| `pending` | A wait ended early. Use `await runner.reconcile()` to collect the original result. Inspect it before continuing. |
| `blocked` or `failed` | Read the reason and the last available trace item. Check device state before preparing another run. |
| `completed` | Inspect all results, including any verification warnings. Confirm the physical outcome. |

[Cancelling the executing task](control.md#cancel-a-wait-or-a-task) requests stop and releases the session. `runner.result.phase` records `cancelled`. Start a new session only after you have checked the robot.
