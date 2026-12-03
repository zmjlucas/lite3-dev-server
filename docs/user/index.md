# Start here

## About

Lite3 Dev Server connects a computer to a Lite3 robot, an R5 arm, and cameras. Your Python program sends requests to the service on the robot. The service sends commands to the devices and returns their state.

[![System overview showing the client computer, robot service, dog, arm, and cameras](assets/images/system-overview.png)](assets/images/system-overview.png)

System overview[^docs/index/#system-model]. [View full size](assets/images/system-overview.png).

!!! warning "Use a trusted network"
    The service accepts requests without authentication. Connect it to a trusted network with no public internet access.

## How to install

The client computer must have Python 3.8 or a newer version, Git, and OpenSSH. The robot host must have Python 3, Bash, and the dependencies for its devices. Connect the computer to the robot network before deployment.

=== "macOS / Linux"

    Make a virtual environment and install the package:

    ```bash
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

    Install the service with `lite3-deploy`. Replace the account and addresses with the values for your robot:

    ```bash
    lite3-deploy --target ysc@192.168.1.103 --jump ysc@192.168.2.1
    ```

    This command downloads the `main` branch and installs the service. It then starts the service again. It can show SSH and sudo password prompts. Use `--branch BRANCH` to select a different branch, or `--direct` for a direct SSH connection.

=== "Windows"

    Install the [OpenSSH Client](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) if `ssh` or `scp` is unavailable. Then make a virtual environment and install the package:

    ```powershell
    py -3 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install --upgrade 'git+https://github.com/zmjlucas/lite3-dev-server.git@main'
    ```

    Use the launcher to install the service. Start it again after deployment:

    ```powershell
    lite3-launcher deploy ysc@192.168.1.103 --backend realsense --jump ysc@192.168.2.1
    lite3-launcher service restart ysc@192.168.1.103 --jump ysc@192.168.2.1
    ```

These examples select the RealSense backend. The host must have the camera dependencies. For other camera options, see the [camera deployment guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#connect-to-the-robot).

## Set up an SSH tunnel

A USB phone hotspot can change the route to the robot network. A jump host can send the SSH connection through the robot network. The tunnel gives your program a local address for the service.

[![Direct HTTP access and an SSH tunnel through a jump host](assets/images/ssh-connection-paths.png)](assets/images/ssh-connection-paths.png)

Direct HTTP and SSH tunnel connections[^docs/index/#ssh-model]. [View full size](assets/images/ssh-connection-paths.png).

For an installed service, run this command in a terminal:

```bash
lite3-launcher view ysc@192.168.1.103 --jump ysc@192.168.2.1 --existing-only --url-only --local-port 18080
```

Use the URL printed by the command in your Python program. With the default ports, it is `http://127.0.0.1:18080`. Keep the terminal open while your program uses the tunnel. Use **Ctrl+C** to close it.

!!! note "Addresses"
    The IP addresses above are examples. Use your robot's SSH account, host address, and gateway address. On macOS, the launcher can also select a route automatically when `--jump` is omitted.

## First example

This example sends five initial arm targets, moves the elbow, and reads feedback. Read [Before hardware motion](arm.md#before-hardware-motion) first. Replace each `None` with an angle in degrees. Make sure the angles are safe for your arm and work area.

!!! warning "The first command can move the arm"
    Controller feedback and command coordinates can be different. Use target values that are safe for your arm. Make sure a physical stop works without the service.

Save this as `first_arm_move.py`:

```python
import asyncio
from lite3_dev_server import ArmAction, ArmJog, ArmTargets, AsyncManagedClient, Deg

angles = {"base": None, "shoulder": None, "elbow": None, "wrist": None, "hand": None}
elbow_delta = None  # Enter a safe change in degrees.

async def main():
    if any(value is None for value in angles.values()) or elbow_delta is None:
        raise SystemExit("Enter five safe target angles and an elbow change.")
    targets = ArmTargets(**{name: Deg(value) for name, value in angles.items()})
    async with AsyncManagedClient("http://192.168.1.103:8080") as robot:
        result = await robot.run(ArmAction(targets, duration=2))
        if result.phase != "completed":
            raise RuntimeError((result.phase, result.reason, result.cleanup_error))
        result = await robot.run(ArmJog("elbow", Deg(elbow_delta), speed=Deg(1)))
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

Run `python first_arm_move.py`. If `observed` is true, the output includes the controller-reported elbow angle. See [Read the result](arm.md#read-the-result) if the action does not complete.

[^docs/index/#system-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
[^docs/index/#ssh-model]: Part of the figure is rendered using publically available model file, with secondary drawings leveraging ChatGPT.
