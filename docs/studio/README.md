# Use Lite3 Studio

Start with **Connect as viewer** if the robot already runs Lite3 Service.
For a new robot, select **Set up Lite3 Service** on the home screen.
You can also open a recording or edit a sequence while disconnected.

## Install Studio

Download the installer and checksum list from the [same release](https://github.com/zmjlucas/lite3-studio/releases/latest).
Check the file's SHA-256 against the list before opening it. Check the
release notes for the tested systems, signature status and known limitations.

| Computer | Installation |
| --- | --- |
| Windows 10 22H2 or Windows 11, x64 | Run the `.exe` installer. It includes the offline WebView2 installer. |
| macOS 15 or later | Select the Apple Silicon or Intel `.dmg` for your Mac. Open it and drag Lite3 Studio to Applications. |
| Linux x64, Ubuntu 22.04 baseline | Open the `.deb` in the software installer. For the AppImage, allow execution in the file properties and open it. |

Windows can warn about an unsigned installer. macOS can block an app that
has only an ad hoc signature. Follow your organization's software policy.
Studio includes Python and the service archive.

Use a trusted private robot network. The HTTP service has no login.
Keep the robot off public networks. Obtain the SSH fingerprints for the
perception host and gateway from the robot operator before first use.

## Choose a profile

Select **Edit profile**. The default perception host is `192.168.1.103`
and the HTTP port is `8080`. The robot uses `192.168.1.120:43893` for
motion control. Keep the perception host in the profile.

| Route | When to choose it |
| --- | --- |
| **Managed SSH** | Let Studio check the local routes and open an SSH tunnel. |
| **SSH via gateway** | Use `192.168.2.1` as the jump host. Try this if another Wi-Fi or USB interface uses the same subnet. |
| **Direct HTTP** | Connect to an existing service at `http://192.168.1.103:8080` over a reachable private network. |
| **External URL** | Supply a service base URL, for example `http://192.168.1.103:8080`. Omit credentials, paths and query parameters. |

Choose a name and select **Save profile**. The SDK and CLI share saved
profiles with Studio. **Motion requirements** can set speed and duration
limits and require specific cameras or fresh arm feedback. Check these
settings with the operator before use.

SSH uses the account `ysc`. The default password is a single apostrophe
(`'`). An empty password field selects the robot default. For a different
password, enter it in **Edit profile** and connect from that panel.
Studio leaves passwords out of saved profiles. Enter the password separately
for service setup.

## Verify SSH and install Lite3 Service

Installation and maintenance use SSH to the **Perception host** in the
profile, even if you selected an external URL for viewing. Check this
address before you proceed.

1. Install OpenSSH Client on the computer if Studio reports a missing
   `ssh` or `scp` command. On Windows, use **Optional features** in Settings.
   Restart Studio after installing the tools. Direct HTTP viewing works
   without them.
2. Select **Set up Lite3 Service** and **Inspect**. On the first connection,
   compare the full SHA-256 fingerprint in **Verify SSH host key** with the
   operator's copy. Select the checkbox and **Trust this host** only for a
   match. For a new gateway and target, verify the gateway first, then the
   perception host. Cancel on a mismatch. OpenSSH saves accepted keys.
3. Read the inspection result. The perception host needs Python 3.8 or
   later, systemd, `ss` and `flock`. The default configuration also needs
   NumPy, OpenCV, `pyrealsense2` and `pyserial`. Have the robot operator
   resolve missing requirements and inspect again.
4. Confirm that all controllers have released control, the dog is disarmed
   and the arm has stopped. Review the current listener, installed units
   and selected build. If Studio finds an earlier installation, read the
   [backup and restoration procedure](../development/service.md) before
   changing it.
5. Select **Install** for a new installation or **Upgrade** for an existing
   Lite3 Service installation. Verify the host and build in the confirmation
   dialog. Confirm to transfer the bundled archive, activate the service and
   restart it. Select **status** to check the result.

For later maintenance, inspect again before selecting **Restart** or
**Rollback**. Rollback restores the previous build of `lite3.service` when
available. Earlier `lite3-dev-server.service` and
`lite3-camera-server.service` installations require manual restoration.
Keep their files and boot settings. See [Service maintenance](../development/service.md)
if Studio cannot confirm idle control or if activation fails.

## View the robot

Return home and select **Connect as viewer**. Verify the profile and owner
in the top bar. Follow the first-connection tour. In **Monitor**, choose
a camera tab and select a source from its toolbar. Check **Dog Status**,
**Arm Status** and **Telemetry Plots**. Drag a tab to rearrange panels
or use **+ Panel** to add a view.

Open **Diagnostics** to compare control and camera support. A camera
mismatch can leave control available. A control mismatch can leave cameras
available. Select **Inspect service for upgrade** to review the installed
build. A release number difference alone does not require an upgrade.

## Control and stop

Clear the work area and agree on a stop procedure with the operator.
Keep the robot in sight. Check its actual posture and the space around
the arm. Camera images and feedback can lag.

1. Select **Control** and **Take control**. Verify the robot and leave
   **Strict verification** enabled. Confirm to acquire control of the dog
   and arm together. Acquiring control leaves the posture unchanged.
2. In **Dog Control**, check the speed, turn rate and time before selecting
   a direction. A timed movement starts when you select it. For keyboard
   drive, select **Enable keyboard**, focus the pad and hold one of its
   displayed keys. Release it to request a stop.
3. Review the joint targets and speed before submitting an arm command.
   Wait for the result and verify the physical position. If you select
   **Cancel waiting**, the operation can continue. Use **Check operation**
   to obtain its result before sending the next command.
4. Select **Stop and release** when finished. Verify standstill. Select the
   profile in the top bar and **Disconnect** to return home.

**E-STOP** requests an emergency stop over the network. If movement
continues or the link fails, follow the operator's physical stop procedure.
Check that the robot has stopped and resolve the cause before you select
**Reset stop**. Reset leaves control released.

## Record and review

Select **Record** and choose a mode.

| Mode | Contents |
| --- | --- |
| **Teaching · ZIP** | Local actions and samples from the selected sources. |
| **Events · JSONL** | Local command events. |
| **Continuous · MCAP** | Time-based samples for review, including observations while a separate script controls the robot. |

Check available disk space before continuous recording. Select sources
and a frame rate, then select **Start recording** and choose the file.
Enter a bookmark name and select **Mark** to identify a moment. Select
**Finish** before disconnecting.

From home, select **Open recording** and choose the file. In **Timeline**,
play, seek or select a bookmark. Check the sample ages and gaps. Sensors
can use different clocks. Playback reads the recording while disconnected.

To reuse recorded actions, select the steps and review **Preserve relative
movements**. Relative moves depend on the robot's starting pose. Select
**Create editable sequence**, check each target, then **Save** the JSON
file. Use **Close playback** to leave the review.

## Edit and export a sequence

Open **More** → **Sequence Editor** from home, or choose **Teach** while
connected. Review the order, units, tolerances and limits. Select **Apply
changes** after editing a step. Save your work before starting a run.

With control active, **Step** executes the next step. **Run** continues
through the sequence. **Pause** requests a pause between operations. At
a checkpoint, inspect the robot before you select **Confirm checkpoint**.
Treat an unverified result as an unknown physical outcome.

Select **Python** to preview the program. Choose **Readable Python** to
include the sequence in the script. For **JSON loader**, save the JSON
first and keep it beside the exported script. Check **Script target**
and choose **Export .py**. Use a service URL reachable from the computer
that will run the program.

Install the [Python SDK](../../README.md) on that computer. Importing the
program and calling `build()` leave the robot disconnected. Running the
script or calling `await run(robot)` can move it. Release Studio control
first. An interactive terminal asks you to type `yes` at a checkpoint.
Without a terminal, the function returns the checkpoint for review.

## Troubleshoot a connection

| Symptom | What to check |
| --- | --- |
| SSH reports a changed key | Stop. Ask the operator to verify the host and update the saved key through the site's SSH procedure. |
| Connection times out | Check the selected network, profile and gateway. In service setup, use **status** and **logs** to check the listener. |
| **Take control** is unavailable | Check the owner, stop state, pending work and control protocol in **Diagnostics**. Wait for the current controller to release. |
| A camera has no samples | Check the selected source and camera protocol. Ask the operator to inspect the device and review service logs. |
| A command has an unknown result | Check the robot and use **Check operation** when available. Repeating a relative move can move the robot twice. |
