# Diagnose a failed operation

Start with the [status check](index.md). Record the exact error, the operation ID if available and the time of the failure. For a connection that opens, call `await robot.diagnose()`. Its `compatibility` record includes feature availability and the reported client and server releases.

!!! warning "An uncertain result"
    A missing reply can follow a successful write. Stop and check the robot before sending another command. Pay particular attention to a relative jog or a crawl toggle. Repeating either can change the outcome.

## Connection faults

| Symptom | What to do |
| --- | --- |
| Connection refused or timeout | Check the private network and the perception host `192.168.1.103`. For direct HTTP, check port `8080`. For SSH, verify the selected route and each host key. |
| SSH opens but the service stays unavailable | Use [host inspection](connections.md#inspect-the-host-before-deployment) over SSH. Check `await service.status()` and `await service.logs()`. |
| Cameras work but control is unavailable | Read `robot.compatibility.control` and the installed releases. Ask the operator to check the service build. |
| `ControlBusyError` | Finish the active operation. If a wait ended early, [reconcile its result](control.md#cancel-a-wait-or-a-task). |
| Another owner holds the lease | Wait for the operator to release control. Read `state.owner` and `state.lease_active` again. |
| Event loop error | Use the same loop from connection entry through exit. In a notebook, await your coroutine directly. |

## Device and verification faults

Read `error.result` on `ExecutionError`, `VerificationError` or `CleanupError`. For an action, inspect `phase`, `reason_code` and `operation`. A continuous batch supplies a trace. For a sequence runner, inspect the [run result](sequences.md#inspect-the-result).

- For stale dog feedback, check `feedback.age_s` and `feedback.reason`. Ask the operator to inspect the motion controller and its telemetry link. The default motion command endpoint is `192.168.1.120:43893`.
- For a reported balance loss, stop and check the physical robot. Confirm stability before a new request.
- If the R5 reports `reconnect_required`, inspect the controller, power and serial connection with the operator. After approval, call `await robot.arm.reconnect()` and check a fresh sample. A reconnect can clear a fault without proving the arm's position.
- For a target miss, compare the requested, resolved and observed angles. Check units and the permitted tolerance. Inspect the operation before you consider [relaxed verification](control.md#interpret-verification).

## Camera faults

Check the available IDs and each source's `error` in `await robot.camera.sources()`. `CameraFrameUnavailable` carries the latest `health` information. Check the selected camera, cable and source availability with the operator. If the image arrives but a depth pixel has no measurement, follow [Read depth](cameras.md#read-depth).

## Recover an upgrade

Compare the service inventory and the packaged build. Record the returned build ID and backup location. If activation fails, collect the service logs and compare the selected and running builds. Leave control released. With the operator's approval, restore the previous build with `await service.rollback()` when the inventory reports one. Verify the service status, active build and [read-only connection](index.md) before any movement.

## Report a problem

Use your application's logging configuration for the `lite3.sdk` logger. Capture the shortest sequence of steps that reproduces the fault. Remove passwords, private addresses and personal media before sharing logs. Include the Python version and SDK release in a [bug report](https://github.com/zmjlucas/lite3-studio/issues/new/choose). Follow the [security reporting process](https://github.com/zmjlucas/lite3-studio/blob/dev/SECURITY.md) for sensitive issues.
