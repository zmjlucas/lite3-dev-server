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

### Invalid service working directory

An earlier deployment could write a quoted `WorkingDirectory` path that systemd rejects. The service then reports `LoadState=bad-setting`, and its logs include `WorkingDirectory= path is not absolute`.

Use a package build that includes the service-unit fix. Repeat `lite3-launcher deploy` with your existing camera and control options to generate the corrected unit. Make sure the robot is idle, then use the service restart command above. See [How to install](index.md#how-to-install) for deployment commands.

## Troubleshoot a stopped sequence

In strict mode, inspect `error.result` on `VerificationError` or `ExecutionError`. In relaxed mode, inspect the returned result. A failed release or stop recovery raises `CleanupError` in either mode. Read its `result` before you decide how to proceed.

For a sequence, check `result.reason_code` first. Use `result.trace` to find the affected step, its action ID and the available evidence. A failure before submission can leave that step empty. A finished sequence can still contain warnings.

| `ReasonCode` | What to check |
| --- | --- |
| `DOG_UNBALANCED` | Inspect the dog and read `dog.feedback.balance_lost`. Ordinary movement requires fresh evidence of recovery. See [Loss of balance](dog.md#loss-of-balance). |
| `FEEDBACK_UNAVAILABLE` | For the dog, inspect `dog.feedback.reason` and `age_s`. For the arm, check `operation.writes` and `commanded_position_deg`. A missing starting angle can prevent a jog. A missing final reading can leave a complete command unverified. |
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

The report includes service, feedback, camera, and serial information when available. If a report says `unverified`, get more evidence before you act. For camera errors, see [Camera faults](cameras.md#camera-faults).
