# Browser console

Open [the observation console](http://192.168.1.103:8080/) on the robot network. The console uses the root path `/`. To open it through an SSH tunnel to the running service, use this command and keep the terminal open.

```bash
lite3-launcher view ysc@192.168.1.103 --existing-only
```

The console displays camera frames, dog feedback and R5 arm status. Data updates while the page is open. The page does not acquire control or send motion commands.

!!! tip "After a service upgrade"
    Open the root URL again and reload the page to get the matching browser files. If a protocol error remains, check the [service headers](maintenance.md#build-identification).

## Camera

Choose a camera from **Source**. This choice applies to the current page and leaves the service's shared camera selection unchanged. Use **Refresh** to find cameras after a connection change. An unavailable camera stays in the list. The camera card reports when a frame is unavailable or stale.

A depth camera can provide a depth view alongside its image. The colors cover a range from 0 to 5 m. The range below the image gives the minimum and maximum valid distances in that frame. A zero sample has no distance measurement. Camera frames are captured independently and are not time-synchronized.

!!! note "Shared camera hardware"
    Two source IDs can refer to the same USB device. If a direct read would replace another active capture, the console reports the source as unavailable. Use the existing source, or change the shared selection from a client that manages it.

## Dog feedback

The posture card shows the robot's reported posture and roll, pitch and yaw in degrees. The velocity card shows body-frame and world-frame velocity in meters per second, with yaw rate and IMU angular rates in radians per second. It also labels the current velocity setpoint separately. A dash means that the value is unavailable or the feedback is stale.

The service receives dog state on UDP port `43897` in both hardware and read-only service modes. Set the robot's upload destination to the perception host. If ROS already owns the UDP port, use `--dog-state-interface` with the receiving Linux interface. See [dog feedback and ROS coexistence](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#hardware-capabilities).

## R5 arm

The table shows the last feedback angle for each joint and any available target. The service converts the shoulder feedback to the target direction; see [shoulder feedback](arm.md#read-arm-feedback). The status and age identify a current, stale or unavailable sample. The operation row shows the latest available operation state.

The sample age starts when the service requests feedback. The console marks a sample as stale when its age exceeds 2 seconds or the arm connection is unavailable.

Select **Start feedback** to read the arm controller in either hardware or read-only service mode. Opening the serial connection can reset the controller. Start feedback when it is safe. **Pause feedback** stops new reads; a read already in progress can finish. Leaving the page pauses feedback.

The service defers new observation reads while another client holds the control lease. If an arm action starts during a read, the action waits for that read to finish. Stop and lease-expiry handling remain available while it waits. A connection fault can require an explicit reconnect through another client. Use one service for the arm serial device; separate services can compete for its exclusive connection.

!!! note "Feedback and physical state"
    The displayed values come from the service and device feedback. Check the robot and its surroundings when you need to confirm its physical state.
