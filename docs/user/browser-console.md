# Browser console

Open the [observation console](http://192.168.1.103:8080/) on the robot network. You can watch camera images, dog feedback and R5 joint angles while another program controls the robot. The console sends no motion commands and takes no control lease.

If you need an [SSH tunnel](index.md#set-up-an-ssh-tunnel), run this command on your computer. It opens the console in your browser. Keep the terminal open while you use it.

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only
```

**Online** means the console can read the service. Check each card for the state of its device. If the console shows **Offline**, check the [service and network connection](troubleshooting.md#connection-faults).

!!! tip "After a service upgrade"
    Reload the console at `/` to get the matching browser files. If an error persists, check the [service headers](maintenance.md#build-identification).

## Camera

Select a camera from **Source**. The choice applies to this page. Other viewers keep their selection. After you connect a camera, select **Refresh** to update the list.

If a source appears as **unavailable**, read the message below the image. Two source IDs can refer to the same USB camera. If one is already active, select that entry. For connection and permission errors, see [Camera faults](cameras.md#camera-faults).

**Depth view** shows the distance at each pixel. The color scale ends at 5 m. The range below the image gives the smallest and largest valid measurements in that frame. A black pixel has no measurement. You can [read the value in Python](cameras.md#read-depth-at-a-pixel).

## Dog feedback

Check the label on **Dog posture**. **Live** indicates a recent sample. **Waiting** means the console has yet to receive one. For **Stale** or **Unavailable**, check the reported age or error and [troubleshoot dog feedback](troubleshooting.md#connection-faults).

The posture card shows roll, pitch and yaw in degrees. A dog in motion can show **Unknown** even with live feedback. Read the posture again when the dog is stationary.

On **Measured velocity**, compare **Forward / X** and **Lateral / Y** with **Current velocity setpoint**. For example, if the setpoint is 0.1 m/s and the forward reading is 0.08 m/s, the dog reports 0.08 m/s. A dash means the reading is missing or stale.

The main values use the dog's body axes. **World frame** uses fixed axes. Linear speeds are in m/s. Yaw rate and **IMU angular rate** are in rad/s.

## R5 arm

**Joint feedback** shows **Last observed** and **Target** in degrees. Compare them only after you check the sample age. Both columns use the same [shoulder direction](arm.md#joint-names).

!!! warning "Before you start feedback"
    Opening the arm's serial connection can reset the controller. Clear the work area and make sure a reset is safe. To see the last available angles without requesting a new sample, leave feedback paused.

Select **Start feedback** to request new readings in `hardware` or `readonly` mode. Sampling pauses while another client has control, during an arm operation or while the service prepares for deployment.

| Label | What it means |
| --- | --- |
| **Cached controller** | A recent sample is available while feedback is paused. |
| **Live controller** | Feedback is enabled and the latest sample is fresh. |
| **Stale controller** | The sample is more than two seconds old or the service can no longer confirm its freshness. |
| **Waiting** | The console has no sample to display yet. |
| **Unavailable** | Check the service and [arm connection](troubleshooting.md#arm-feedback). Old angles can remain visible after a read fails. |

Select **Pause feedback** to stop new reads. A read already in progress can finish. Leaving the page also pauses feedback. Check the physical arm before you rely on a displayed position or a completed operation.
