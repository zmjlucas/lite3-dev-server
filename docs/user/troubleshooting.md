# Encountering problems

## Service status

Run these commands on your computer. Replace the SSH target and jump host with your values.

```bash
lite3-launcher service status ysc@192.168.1.103 --jump ysc@192.168.2.1
lite3-launcher service logs ysc@192.168.1.103 --jump ysc@192.168.2.1
```

The status command reports the service state. The logs command shows recent service messages. For a direct SSH route, use `--direct` in place of `--jump` and its value.

If a restart is needed, make sure the robot is idle first:

```bash
lite3-launcher service restart ysc@192.168.1.103 --jump ysc@192.168.2.1
```

!!! caution "After a restart"
    Check the arm and its clearance. The next action or jog uses a new controller measurement for all omitted joints. See [Before hardware motion](arm.md#before-hardware-motion).

## Deployment and upgrade problems

Check the [release and protocol headers](maintenance.md#build-identification) on the port you use. A different release number can produce a warning when the protocols match. A missing or incompatible protocol blocks the affected request.

| Symptom | Action |
| --- | --- |
| The new SDK rejects a running `0.12.0` service. | Use the new deployment tools to [install and activate the matching service](index.md#how-to-install). Reload open console pages after restart. |
| The deployment check reports an unsupported protocol. | Identify the service on the selected port. Automatic upgrades require a service that supports the current deployment reservation or the one from `0.12.0`. |
| Control is busy or `lease_busy` appears. | Wait for the owner to release the lease, the dog to reach `disarmed` and any arm operation to finish. |
| `deployment_reserved` appears. | Wait for activation or reservation expiry. Check service status before acquiring a new lease. |
| The installer reports `lite3-camera-server.service`. | If you still need that service, keep it running and review the installation first. To replace it, stop and disable the camera-only unit before deployment. The installer leaves it unchanged. |
| The launcher reports a listener conflict. | Identify the process using the port. Check the selected host and port before stopping any process. See [Boot service](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#boot-service). |
| A branch lacks the packaged launcher or deployment result. | Use the installed package with `lite3-deploy --source local`, or select a branch that supports [deployment and restart](development.md#deployment-and-restart). |
| The expected build ID differs from the running build. | Check the installed release and the service logs. Compare `X-Lite3-Build` with the build ID from the intended deployment before you send commands. |

### Invalid service working directory

An earlier deployment could write a quoted `WorkingDirectory` path that systemd rejects. The service then reports `LoadState=bad-setting`, and its logs include `WorkingDirectory= path is not absolute`.

Use a package build that includes the service-unit fix. Repeat `lite3-launcher deploy` with your existing camera and control options to generate the corrected unit. Make sure the robot is idle, then use the service restart command above. See [How to install](index.md#how-to-install) for deployment commands.

## Troubleshoot a stopped sequence

In strict mode, inspect `error.result` on `VerificationError` or `ExecutionError`. In relaxed mode, inspect the returned result. A failed release or stop recovery raises `CleanupError` in either mode. Read its `result` before you decide how to proceed.

For a sequence, check `result.reason_code` first. Use `result.trace` to find the affected step, its action ID and the available evidence. A failure before submission can leave that step empty. A finished sequence can still contain warnings.

| `ReasonCode` | What to check |
| --- | --- |
| `DOG_UNBALANCED` | Inspect the dog and read `dog.feedback.balance_lost`. Ordinary movement requires fresh evidence of recovery. See [Loss of balance](dog.md#loss-of-balance). |
| `FEEDBACK_UNAVAILABLE` | For the dog, inspect `dog.feedback.reason` and `age_s`. For an arm target or jog, check `writes` and `commanded_position_deg` on the [target operation](arm.md#read-the-result). A missing starting angle can prevent a jog. A missing final reading can leave a complete command unverified. |
| `TARGET_OUTSIDE_TOLERANCE` | Compare `target_position_deg` and `observed_position_deg` on the arm operation. The warning or error identifies the affected joints and the tolerance. |
| `COMMAND_CONSTRUCTION_FAILED` | Check the required input and the command limits. For a jog, add the delta to the measured starting angle. |
| `INCOMPLETE_COMMAND` | Inspect the last write. An arm trajectory can stop before its final target. A dog action can end before its requested duration. |
| `PREPARATION_TIMEOUT` or `ACTION_TIMEOUT` | Check which stage expired. A preparation timeout can occur before the client has an action ID. |
| `CONTROL_UNAVAILABLE` | Check control ownership, device availability and the emergency stop state. |
| `TRANSPORT_ERROR` or `OUTCOME_UNKNOWN` | Check the connection and the available operation record before you send any further command. A lost reply can leave delivery uncertain. |
| `CANCELLED` | Check who requested the stop and whether cleanup finished. The SDK leaves subsequent steps unexecuted. |

!!! tip "Find the verification message"
    The SDK writes verification diagnostics to the Python program's standard error by default. If the terminal shows no warnings, check the SDK log level and the application's logging filters. See [Errors and logs](sdk-cli.md#errors-and-logs).

## Connection faults

| Symptom | Action |
| --- | --- |
| Connection refused | Make sure the service is running and the URL has the correct port. |
| Connection timeout | Examine the robot network, SSH route, and firewall. |
| Incorrect address | Use the robot host address for a direct connection or the printed local URL for a tunnel. |
| Tunnel closed | Run the [tunnel command](index.md#set-up-an-ssh-tunnel) again and keep its terminal open. |
| Dog feedback missing or too old | Make sure the robot state upload destination and UDP port are correct. Read `dog.feedback.reason`. |

The launcher can give a read-only report of the host and device state:

```bash
lite3-launcher doctor ysc@192.168.1.103 --jump ysc@192.168.2.1
```

The report includes service, feedback, camera and serial information when available. By default, `doctor` inspects `/home/ysc/lite3-dev-server/current`. To inspect another [installed release](development.md#robot-deployment-layout), pass its full directory path with `--install-dir`. If a report says `unverified`, get more evidence before you act. For camera errors, see [Camera faults](cameras.md#camera-faults).
