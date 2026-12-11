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
