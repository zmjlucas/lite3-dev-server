# Start here

## About

Lite3 Dev Server provides high level API/SDK warping around hardware communications on the Lite3 robot. It unifies the control and camera interfaces into a single HTTP service. Your Python program sends requests to the service on the robot. The service then sends commands to the devices and returns their state.

[![System overview showing the client computer, robot service, dog, arm, and cameras](assets/images/system-overview.png)](assets/images/system-overview.png)

Figure: System overview[^docs/index/#system-model]. [View full size](assets/images/system-overview.png).

!!! warning "Use a trusted network"
    The service accepts requests without authentication. Connect it to a trusted network with no public internet access.

## How to install

The client computer and robot host must have Python 3.8 or later. The client also needs OpenSSH. The robot host needs Bash and the dependencies for its devices. The GitHub installation commands below also need Git and internet access.

=== "macOS / Linux"

    Connect to the internet, then make a virtual environment and install the package:

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

    Connect to the robot's Wi-Fi. If GitHub is still available, install the service with `lite3-deploy`:

    ```bash
    lite3-deploy --target ysc@192.168.1.103 --jump ysc@192.168.2.1 --branch main
    ```

    This command downloads the selected branch, installs the service, and starts it again. Use `--branch BRANCH` to select another branch, or `--direct` for a direct SSH connection.

    !!! note "Deploy without internet access"
        If the robot's Wi-Fi cannot reach GitHub, deploy the package you installed before switching networks:

        ```bash
        lite3-deploy --offline --direct
        ```

        This command uses the installed package and connects directly to the robot over SSH. Git and internet access are not needed for this deployment. The client still needs `ssh` and `scp`. For a connection through a jump host, replace `--direct` with `--jump ysc@192.168.2.1`.

        The `--offline` option uses the installed version and ignores `--branch`. Install the version you want before you switch networks.

=== "Windows"

    Install the [OpenSSH Client](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) if `ssh` or `scp` is unavailable. Connect to the internet, then make a virtual environment and install the package:

    ```powershell
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

    Connect to the robot's Wi-Fi. Use the launcher to install the service from the installed package. Start it again after deployment:

    ```powershell
    lite3-launcher deploy ysc@192.168.1.103 --backend realsense --jump ysc@192.168.2.1
    lite3-launcher service restart ysc@192.168.1.103 --jump ysc@192.168.2.1
    ```

    For a direct SSH connection, replace `--jump ysc@192.168.2.1` with `--direct` in both commands.

!!! note "Deployment output"
    `lite3-deploy` uses Rich for progress and diagnostic logs. When the terminal supports colors, `Robot control is idle` and `Deployment succeeded` appear in green. Set `NO_COLOR=1` to disable colors. Add `--verbose` to show local Git, launcher, SSH, and SCP commands on standard error.

For another camera backend, see the [camera deployment guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#connect-to-the-robot).

!!! note "Update a development build"
    To replace an installed development build that has the same version, add `--force-reinstall` to the pip command. A release with a higher version can use the normal upgrade command.

## Set up an SSH tunnel

If you are using USB phone Hotspot, it will change the route to the robot network. Follow the instructions below to setup an SSH tunnel.

[![Direct HTTP access and an SSH tunnel through a jump host](assets/images/ssh-connection-paths.png)](assets/images/ssh-connection-paths.png)

Figure: Direct HTTP and SSH tunnel connections[^docs/index/#ssh-model]. [View full size](assets/images/ssh-connection-paths.png).

After installing the service, run this command and keep your terminal open:

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080
```

Replace `192.168.1.103:8080` with the SSH endpoint it provides. By default, it is `127.0.0.1:18080`. That is to say, write `AsyncManagedClient("http://127.0.0.1:18080")` instead of `AsyncManagedClient("http://192.168.1.103:8080")`.

!!! note "Addresses"
    The IP addresses above are examples. Use your robot's SSH account, host address, and gateway address. On macOS, the launcher can also select a route automatically when `--jump` is omitted.

## First example

This example sends five initial arm targets, moves the elbow, and reads feedback. Read [Before hardware motion](arm.md#before-hardware-motion) first.

!!! warning "This will move the arm"
    Use target values that are safe for your arm. Make sure a physical stop works without the service.

```python
import asyncio
from lite3.sdk import ArmAction, ArmJog, ArmTargets, AsyncManagedClient, Deg

targets = ArmTargets(
    base = Deg(0),
    shoulder = Deg(0),
    elbow = Deg(0),
    wrist = Deg(0),
    hand = Deg(0),
)
elbow_delta = Deg(0)  # Enter a safe change.

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(ArmAction(targets))
        if result.phase != "completed":
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))
        
        result = await robot.run(ArmJog("elbow", elbow_delta, speed=Deg(1)))
        if result.phase != "completed":
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))
        
        state = await robot.get_arm_state()
        print("Observed:", state.observed)
        if state.observed:
            print("Elbow feedback (degrees):", state.position_deg.elbow)
        else:
            print("Controller feedback is unavailable.")

asyncio.run(main())
```

If `observed` is true, the output includes the controller-reported elbow angle. See [Read the result](arm.md#read-the-result) if the action does not complete.

[^docs/index/#system-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/index/#ssh-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
