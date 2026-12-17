# Take and release control

Use the [status check](index.md) before a command. A connection allows observation. Entering `async with robot.control() as control` requests one exclusive lease for both the dog and the arm. The SDK renews it while the session is active. On exit the SDK releases control and waits for stop recovery.

!!! warning "Prepare for movement"
    Clear the path and keep people away from the robot. Have an independent way to stop it. Confirm that the dog is stable and standing. Watch the robot until it stops. A software result cannot verify a physical stop.

## Request one timed movement

The following program requests forward motion at 0.1 m/s for 0.5 seconds after confirmation. Use it only with the operator's approval. It leaves posture changes to the operator.

```python
--8<-- "docs/sdk/examples/move_forward.py"
```

The result contains a phase, an action ID when available, and a reason code. Use `await robot.dog.operation(action_id)` to check a known dog action. Inspect the endpoint state before deciding whether to send another command.

If another operator holds the lease, the default policy rejects acquisition. To wait for release, set `lease_policy="wait"` and a finite `preparation_timeout` on `Robot`. Two overlapping motion submissions on one session raise `ControlBusyError`. Status and camera requests can continue.

## Interpret verification

Strict verification is the default. The setting applies to one control session. `robot.control(strict=False)` permits specific verification misses to continue with a warning. It preserves the measured result and the reason code.

| Evidence | What happens |
| --- | --- |
| The target is outside tolerance or final feedback is missing | Strict mode raises `VerificationError` for a verification miss. Relaxed mode can return the original result with a warning. |
| A required starting sample is missing, a command is incomplete, or the dog loses balance | Execution stops in either mode. Inspect `ExecutionError.result`. |
| `commanded_unverified` | The command was sent. Check the physical effect. Some operations have no sensor confirmation. |
| Release or stop recovery fails | `CleanupError.result` retains the available evidence. Check the robot and service before a new session. |

The default arm tolerance is five degrees. Use an explicit `tolerance=Deg(1)` on the control session if the task needs it. A request can also supply its own tolerance. See [arm feedback](devices.md#move-the-arm) and [fault handling](troubleshooting.md).

## Cancel a wait or a task

Run this example only when the robot is idle. It acquires control and uses timed waits so you can observe both outcomes without a movement request.

```python
--8<-- "docs/sdk/examples/cancellation.py"
```

- `control.cancel_wait()` ends the wait for a submitted operation. `WaitCancelled` means the result is pending. Await `control.pending_result()` before the next submission, or end the session. For a sequence, use [runner reconciliation](sequences.md#inspect-the-result).
- `task.cancel()` on an executing control call requests a stop. Await the task. The SDK waits for cleanup and propagates `asyncio.CancelledError`. Inspect its `__cause__` for cleanup failures. Acquire a new session before issuing another command.

## Stop and inspect

Call `await control.stop_and_release()` to end your session early. For an emergency, a viewer can call `await robot.emergency_stop()` independently of lease ownership. Confirm the physical stop and inspect `await robot.status()`.

Only after the operator authorizes a reset, pass the latest `state.safety_revision` to `await robot.reset(state.safety_revision)`. Check the new state. A new motion request requires a new control session.
