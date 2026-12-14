# Start here

## About

Lite3 Dev Server provides high level API/SDK warping around hardware communications on the Lite3 robot.
It unifies the control and camera interfaces into a single HTTP service.
Instead of communicating directly with hardwares, your Python program sends requests to the service on the robot.
The service then sends commands to the devices and returns their state.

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

    Connect to the robot's Wi-Fi. Make sure the robot is idle, then deploy the package from your active Python environment.

    ```bash
    lite3-deploy
    ```

    The default command is equivalent to `lite3-deploy --source local`. This keeps the client and server on the same version. The command connects to `ysc@192.168.1.103` through `ysc@192.168.2.1`. For a direct connection, use `lite3-deploy --direct`.

    The command saves one backup, installs the new build and restarts the systemd service. It stops the old service automatically when the new build is ready and control is idle. If another client has control, wait for it to release control before you try again.

    !!! note "Version check"
        Local deployment works without internet access. If GitHub is available, the command compares the installed client with the release on `main`. A newer release produces an `INFO` message. The selected source stays the same.

    To deploy the latest commit from a branch, use `--source BRANCH:latest`. This requires Git and access to the repository.

    ```bash
    lite3-deploy --source dev:latest
    ```

    A branch deployment can put the server on a different version from your client. The update check still uses `main`. See [Deploy on the perception host](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/DEV_SERVER.md#deploy-on-the-perception-host) for backup and restart details.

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

This example sets five arm targets, requests an elbow jog and reads the controller feedback. Read [Before hardware motion](arm.md#before-hardware-motion) first.

The SDK starts in [strict mode](sdk-cli.md#action-verification). If the service sends a target and the required check fails, the client raises `VerificationError`. The example stops before the next command. To change how a show handles missing feedback, see [Action sequences](dog.md#action-sequences).

!!! warning "This will move the arm"
    Use target values that are safe for your arm. Make sure a physical stop works without the service.

```python
import asyncio
import lite3.sdk as sdk

targets = sdk.ArmTargets(
    base=sdk.Deg(0),
    shoulder=sdk.Deg(0),
    elbow=sdk.Deg(0),
    wrist=sdk.Deg(0),
    hand=sdk.Deg(0),
)
elbow_delta = sdk.Deg(0)  # Enter a safe change.

async def main():
    async with sdk.AsyncManagedClient("http://192.168.1.103:8080") as robot:
        actions = (
            sdk.ArmAction(targets),
            sdk.ArmJog("elbow", elbow_delta, speed=sdk.Deg(1)),
        )
        try:
            for action in actions:
                result = await robot.run(action)
                if result.phase != "completed":
                    print(result.phase, result.reason_code)
                    return
        except (sdk.VerificationError, sdk.ExecutionError, sdk.CleanupError) as error:
            print(error, error.result.reason_code)
            raise

        state = await robot.get_arm_state()
        if state.observed:
            print("Elbow feedback (degrees):", state.position_deg.elbow)
        else:
            print("Controller feedback is unavailable.")

asyncio.run(main())
```

The example reads the elbow angle after a completed jog. See [Read the result](arm.md#read-the-result) to interpret an incomplete action or a missed target.

[^docs/index/#system-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/index/#ssh-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
