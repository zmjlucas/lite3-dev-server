# Read your first Lite3 status

Connect your computer to the robot network. With the [Python SDK installed](https://github.com/zmjlucas/lite3-studio#readme) and the robot service running, save this program as `status.py`. It reads the service and dog state without taking control.

```python
--8<-- "docs/sdk/examples/status.py"
```

Run `python status.py` in your SDK environment. In a notebook, import `main` from the file and use `await main()`.

| What you see | What to check |
| --- | --- |
| `Control mode hardware` | The service can accept commands. Check each device before an operation. |
| `readonly` or `disabled` | Ask the operator which control mode this robot needs. |
| A controller name | A client owns the control lease. You can continue to read status. |
| `Emergency stop True` | Find the reason for the stop. Keep the robot stopped until the operator clears it. |
| `Fresh feedback False` | Check [dog feedback](devices.md#read-feedback) before you use the reported posture. |
| A connection error | Check [the route and service](connections.md) or use the [fault guide](troubleshooting.md). |

!!! warning "Use a trusted network"
    The HTTP service accepts requests from any client that can reach it. Keep the robot network isolated from the public internet.

## Choose a task

- [Save a profile or check the host before first installation](connections.md).
- [Read joint angles and speaker feedback](devices.md), or [save a camera frame](cameras.md).
- [Take control and handle cancellation](control.md).
- [Prepare a sequence with checkpoints](sequences.md) or [review a recording](recordings.md).
- [Develop the SDK](development.md) and [submit a change](contributing.md).

The SDK supports CPython 3.11 through 3.15. Get the wheel for your release from [GitHub Releases](https://github.com/zmjlucas/lite3-studio/releases). For terminal commands, see the [CLI reference](https://github.com/zmjlucas/lite3-studio/blob/dev/docs/development/cli.md).
