# Troubleshooting

<a id="encountering-problems"></a>

| What went wrong? | Start here |
| --- | --- |
| Python or the console cannot reach the robot | [Connection faults](#connection-faults) |
| An action or sequence stopped | [Read the result and reason code](#troubleshoot-a-stopped-sequence) |
| The arm shows old angles or asks for a reconnect | [Arm feedback](#arm-feedback) |
| A camera has no image or the speaker gives no reply | [Camera faults](cameras.md#camera-faults) or [Speaker feedback](speakers.md#connection-faults) |
| Installation stopped or the SDK reports a protocol error | [Deployment and upgrade problems](#deployment-and-upgrade-problems) |

## Connection faults

First, open the [console](http://192.168.1.103:8080/) from the computer that runs your program. For a tunnel, open the URL that the launcher printed.

| Symptom | What to do |
| --- | --- |
| Connection refused | Check the host and port in your program. Run [service status](#service-status) to see which process is listening on port `8080`. |
| Connection timed out | Confirm that your computer is on the robot's Wi-Fi. If a second network also uses the robot's address range, try the [SSH tunnel](index.md#set-up-an-ssh-tunnel) through `192.168.2.1`. |
| The tunnel closed | Run the tunnel command again. Keep it open and run the Python program in another terminal with the printed URL. |
| The console works and Python fails | Compare the two addresses, including the port. For an incompatible protocol, [check the running build](#deployment-and-upgrade-problems). |
| Dog feedback is missing or stale | Read `dog.feedback.reason` and `dog.feedback.age_s`. Check the `UDP` section of the [host report](#inspect-the-robot-host). |

The default dog feedback destination is `192.168.1.103` on UDP port `43897`. If ROS already receives data on that port, identify the Linux interface that receives the uploads. For example, if it is `eth0`, use `--dog-state-interface eth0` when you deploy. See [Sharing dog feedback with ROS](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#hardware-capabilities).

## Service status

Run these commands on your computer. For direct SSH access, replace `--jump ysc@192.168.2.1` with `--direct`.

```bash
lite3-launcher service status ysc@192.168.1.103 --jump ysc@192.168.2.1
lite3-launcher service logs ysc@192.168.1.103 --jump ysc@192.168.2.1
```

Look for `HTTP ready on port 8080` in the status report. Check `mode` and `build` on that line. Motion requires `mode=hardware`. If the service failed to start, read the recent log messages from the second command. For a `Listener conflict`, check the process ID and command in the report before you stop any process.

### Restart the service

Restart after you install a new release or correct a service setting. Wait until the operator releases control, the dog reaches `disarmed` and any arm operation finishes.

```bash
lite3-launcher service restart ysc@192.168.1.103 --jump ysc@192.168.2.1
```

Check for `Restarted lite3-dev-server.service` and `HTTP ready`. Reload the console. Before the next arm command, [check the work area](arm.md#before-hardware-motion). A new controller measurement supplies any omitted joint angles.

## Inspect the robot host

The following command checks the installation and device configuration without starting a motion or opening the arm's serial connection.

```bash
lite3-launcher doctor ysc@192.168.1.103 --jump ysc@192.168.2.1
```

| Report section | Finding | Next step |
| --- | --- | --- |
| `INSTALLED` | `matches_running` is `false` | Check that the installed release is the one you want. [Restart](#restart-the-service) when control is idle to load it. |
| `UDP` | `feedback_missing` or `feedback_stale` | Check the upload destination, port and route from the dog at `192.168.1.120`. |
| `UDP` | `port_conflict` | Check which process owns the port. If it is ROS, follow the [interface setup](#connection-faults). |
| `CAMERA` | `occupancy` is `other_process` | Identify the program listed under `owners`. Release the camera there before you try again. |
| `SERIAL` | The device is missing or inaccessible | Check the USB cable, device path and service account's group permissions. |
| `RUNNING` | `unverified` | Read the reported error. Confirm the service and port with [service status](#service-status). |

By default, the report checks `/home/ysc/lite3-dev-server/current`. To inspect a different [release directory](development.md#robot-deployment-layout), pass its full path with `--install-dir`.

## Troubleshoot a stopped sequence

!!! warning "Check the robot before you retry"
    A lost reply can leave you unsure whether a command ran. Inspect the dog and the arm. Repeating a movement can add another jog or reverse a posture change.

1. Get the [sequence result](sdk-cli.md#sequence-results). For `VerificationError`, `ExecutionError` or `CleanupError`, use `error.result`. If the call returned normally, use the returned result.
2. Read `status` and `reason_code`. Check `trace` in step order. A step can have a result before it has an action ID. A `None` entry means the SDK has no result for that step.
3. Find the reason below. Check the affected device before you decide which step to run next. In relaxed mode, inspect the trace even if the overall status is `FINISHED`.

| `ReasonCode` | What to check |
| --- | --- |
| `DOG_UNBALANCED` | Inspect the dog. Wait for fresh feedback with `balance_lost=False`. See [Loss of balance](dog.md#loss-of-balance). |
| `FEEDBACK_UNAVAILABLE` | For the dog, read `feedback.reason` and `feedback.age_s`. For an arm target, inspect `operation.writes` and `commanded_position_deg`. A missing starting angle can block the command. A missing final reading can leave a sent command unverified. |
| `TARGET_OUTSIDE_TOLERANCE` | Compare the goal and measured angles on the [arm operation](arm.md#read-the-result). The log identifies the joint and its permitted error. |
| `COMMAND_CONSTRUCTION_FAILED` | Check the action inputs. For example, an elbow at 89° plus a 2° jog exceeds the 90° limit. |
| `INCOMPLETE_COMMAND` | Check the last target sent or the duration of the dog action. The robot can be partway through the requested movement. |
| `PREPARATION_TIMEOUT` | Check for a busy lease or missing initial reading. The affected step can have `action_id=None`. |
| `ACTION_TIMEOUT` | Compare `timeout` with the requested duration. See [Action timeouts](sdk-cli.md#action-timeouts). |
| `CONTROL_UNAVAILABLE` | Check `mode`, `lease_active`, `deployment_reserved` and `estop` in the service status. |
| `TRANSPORT_ERROR` or `OUTCOME_UNKNOWN` | Check the connection and the latest operation record. Confirm the physical position before issuing a command. |
| `CANCELLED` | Identify what interrupted the action. Check whether the service released control and the robot stopped. |

A `CleanupError` can follow a completed step. Check `status.lease_active` and `status.dog.phase` on a fresh service snapshot. If the dog reports `error`, inspect `status.dog.error` and the service logs.

!!! tip "Find a missing warning"
    Look at your Python program's standard error. Check the SDK log level and any application filters. See [Errors and logs](sdk-cli.md#errors-and-logs).

## Arm feedback

For `Arm gateway is busy`, read [cached feedback](sdk-cli.md#read-state-during-an-action) and wait for the current operation to finish. If `arm.reconnect_required` is true, check the `SERIAL` section of the [host report](#inspect-the-robot-host) first. Make sure only one service uses the device.

!!! caution "A new connection can reset the controller"
    Clear the arm's work area and confirm that a reset is safe. Wait until the arm is idle before you reconnect.

```bash
lite3-control --url http://192.168.1.103:8080 arm reconnect
```

After reconnect, `reconnect_required=False` and `connected=False` can appear together. The next [arm reading](arm.md#read-arm-feedback) opens the connection. Check `observed` before using the angles.

## Deployment and upgrade problems

Compare the [release and protocol headers](maintenance.md#build-identification) on the port that your program uses. A release mismatch can produce a warning. A missing or incompatible protocol blocks the affected request.

| What you see | What to do |
| --- | --- |
| The SDK rejects a running 0.12.0 or 0.13.0 service | [Deploy the matching service](index.md#how-to-install) with the new tools. Reload open console pages after restart. |
| The deployment check reports an unsupported protocol | Identify the listener. Automatic upgrades require control protocol 12, 13 or 14 and support for [deployment reservations](system-design.md#control-lifecycle). |
| `lease_busy` or control is busy | Wait for the owner to release control, the dog to reach `disarmed` and the arm operation to finish. |
| `deployment_reserved` | Wait for activation or for the reservation to expire. Check status again before you request control. |
| `lite3-camera-server.service` blocks installation | If the camera-only service is still needed, leave it running and review the [service setup](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#boot-service). To replace it, stop and disable that unit before deployment. |
| A branch lacks the packaged launcher or deployment result | Use `lite3-deploy --source local` with the matching installed package or select a [compatible branch](development.md#deployment-and-restart). |
| HTTP build mismatch | Compare `X-Lite3-Build` with the deployment result. Check the installed release and service logs before sending commands. |

### Invalid service working directory

If systemd reports `LoadState=bad-setting` and the logs contain `WorkingDirectory= path is not absolute`, an older installer may have added quotes to the directory name.

Update the SDK. Run `lite3-launcher deploy` again with your existing camera and control options to write a corrected service file. When control is idle, [restart the service](#restart-the-service).
