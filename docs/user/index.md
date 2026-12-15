# Start here

Use the Python SDK on your computer to control the Lite3 dog and R5 arm, read camera frames, or switch the speaker on and off. Your program connects to the service on the robot's perception host.

For a new setup, [install the SDK and service](#how-to-install) first. With a working installation, connect to the robot's Wi-Fi and run the check below. To view feedback without writing a program, open the [browser console](browser-console.md).

!!! warning "Use a trusted network"
    Anyone who can reach the service can send requests without a password. Keep the robot network isolated from the public internet.

<a id="first-example"></a>

## Check the connection

Save this program as `check_robot.py`. For an [SSH tunnel](#set-up-an-ssh-tunnel), set `url` to the address the launcher prints.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

url = "http://192.168.1.103:8080"

async def main():
    async with AsyncManagedClient(url) as robot:
        status = await robot.get_status()
        print("Connected. Control mode:", status.mode)

asyncio.run(main())
```

Run `python check_robot.py` with the SDK environment active. The [default startup hook](startup-hook.md) prints `Dog status`, `Arm status` and `Camera sources`. The program then prints the control mode.

| What you see | What to do next |
| --- | --- |
| `Connected. Control mode: hardware` | The service supports motion. Check the device feedback in the guide for your task before you move the robot. |
| `readonly` or `disabled` | Motion is unavailable. Ask the operator which service configuration to use. |
| An empty camera list | The service answered. Check [camera discovery](cameras.md#choose-a-camera) if you need an image. |
| An error before the final line | Check the [connection](troubleshooting.md#connection-faults) or the [installed versions](troubleshooting.md#deployment-and-upgrade-problems). |

## Choose a task

- [Read dog feedback](dog.md#read-dog-state) before you [stand the dog up](dog.md#stand-up-and-lie-down) or [walk and turn](dog.md#move-and-turn).
- [Read the arm angles](arm.md#read-arm-feedback) and choose between [a relative jog](arm.md#move-one-joint) and [an absolute target](arm.md#set-absolute-targets).
- [Save a camera image](cameras.md#save-a-camera-image) or [measure depth at a pixel](cameras.md#read-depth-at-a-pixel).
- [Switch the speaker on or off](speakers.md) and check the reported setting.

For synchronous Python programs or terminal commands, see the [SDK and command-line reference](sdk-cli.md).

## How to install

Install the SDK on each computer that runs your program. If the robot already has a matching service, skip deployment and [choose a connection](#choose-a-connection).

### Install the SDK on your computer

You need Python 3.8 or later, Git and internet access. For deployment and SSH tunnels, install OpenSSH with both `ssh` and `scp`.

=== "macOS / Linux"

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

=== "Windows"

    Open PowerShell. If `ssh` or `scp` is missing, install the [OpenSSH Client](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse).

    ```powershell
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

Keep this environment active for deployment and for the Python examples. In a new terminal, run the activation command again.

### Deploy the service on the robot

The perception host needs Python 3.8 or later, Bash, a running systemd service manager and the [packages for the connected devices](development.md#robot-deployment-layout). The account must have `sudo` access.

The commands use SSH through `ysc@192.168.2.1` to reach `ysc@192.168.1.103`. For direct SSH access, use `lite3-deploy --direct` or replace `--jump ysc@192.168.2.1` with `--direct` in each launcher command.

1. Connect your computer to the robot's Wi-Fi.
2. Make sure control is idle. The current operator must release control, the dog must be disarmed and the arm must finish any operation.
3. Run the commands below on your computer. At the default SSH or `sudo` password prompt, enter `'` (one single quote).

=== "macOS / Linux"

    `lite3-deploy` installs the package from the active environment and restarts the service. The default setup uses RealSense and receives dog feedback on `eth0`.

    !!! caution "Keep any backup you need"
        Before it saves the current installation, `lite3-deploy` deletes earlier `lite3-dev-server-backup-*.tar.gz` archives on the robot. Copy any archive you need to another location first.

    ```bash
    lite3-deploy
    ```

    Look for `Deployment succeeded`. The summary shows the client and server versions and the running server commit. An `unknown` commit means the tool could not identify that revision.

=== "Windows"

    Run the second command after the first finishes successfully. It restarts the service with the new installation.

    ```powershell
    lite3-launcher deploy ysc@192.168.1.103 --backend realsense --jump ysc@192.168.2.1
    lite3-launcher service restart ysc@192.168.1.103 --jump ysc@192.168.2.1
    ```

    Look for `HTTP ready on port 8080` and `mode=hardware`. If ROS already uses UDP port `43897`, add `--dog-state-interface eth0` to the first command when `eth0` receives the dog feedback.

If installation stops, check the [deployment message](troubleshooting.md#deployment-and-upgrade-problems) before you try again. After an upgrade, reload any open browser console pages.

## Choose a connection

On the robot network, open [http://192.168.1.103:8080/](http://192.168.1.103:8080/). If the console opens, keep the URL in the [connection check](#check-the-connection). If you need the jump host to reach the service, open a tunnel.

### Set up an SSH tunnel

Run this command in a separate terminal with the SDK environment active.

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080
```

The launcher prints the client and server versions and a local URL. Keep the terminal open and use `http://127.0.0.1:18080` in your program. If you choose a different local port, copy the URL that the launcher prints. Run the [connection check](#check-the-connection) in a second terminal. When you finish, press Ctrl+C in the tunnel terminal. The service keeps running.

[![Direct HTTP access and an SSH tunnel through the jump host](assets/images/ssh-connection-paths.png)](assets/images/ssh-connection-paths.png)

Direct access uses the robot's address. A tunnel gives your program a local address.[^docs/index/#ssh-model] [View full size](assets/images/ssh-connection-paths.png).

## Other installation options

The GitHub commands install the latest code on `main`. For a local checkout, replace the GitHub install command with `python -m pip install --upgrade .` in the repository root. Add `--force-reinstall` to replace a build with the same version number.

On macOS and Linux, `lite3-deploy --source local` is the default. It can deploy without internet access. If the tool reports a newer release on `main`, it still uses the installed package. For a branch such as `dev`, see [Deployment and restart](development.md#deployment-and-restart).

For a different camera setup, see [Camera deployment](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#connect-to-the-robot). When you update an existing program, check the [SDK 0.14.0 upgrade guide](sdk-cli.md#upgrade-to-0140).

## About

[![Computer running the SDK connected to the service, dog, arm and cameras](assets/images/system-overview.png)](assets/images/system-overview.png)

The SDK uses one service address for the dog, arm and cameras.[^docs/index/#system-model] [View full size](assets/images/system-overview.png).

[^docs/index/#ssh-model]: The figure includes a rendering from a publicly available model and additional drawings made with ChatGPT.
[^docs/index/#system-model]: The figure includes a rendering from a publicly available model and additional drawings made with ChatGPT.
