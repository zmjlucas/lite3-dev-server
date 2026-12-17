# Lite3 command line

The wheel installs `lite3`. In a checkout, use `uv run lite3`. Run `lite3 --help` or append `--help` to a command to see its arguments.

## Connect and observe

```sh
lite3 profile save lab --host 192.168.1.103 --direct
lite3 profile show lab
lite3 profile list
lite3 status --profile lab --json
lite3 camera sources --profile lab
lite3 camera snapshot wide_angle frame.jpg --profile lab
```

The profile is shared with Studio and Python. Saving the same name replaces its settings. To use managed SSH, omit `--direct` or specify `--jump 192.168.2.1`. An explicit `--url http://192.168.1.103:8080` selects HTTP. Keep passwords out of URLs and profiles.

| Command | Result |
| --- | --- |
| `lite3 studio` | Launch the installed desktop app. Set `LITE3_STUDIO` to its executable if necessary. |
| `lite3 connect` | Print a verified URL. Keep the terminal open for the lifetime of an owned SSH tunnel. Ctrl+C closes it. |
| `lite3 doctor`, `lite3 service inspect` | Check the host over SSH, even before first deployment. |
| `lite3 deploy`, `lite3 service status`, `lite3 service logs` | Install, inspect or diagnose [Lite3 Service](service.md). |
| `lite3 dog status`, `lite3 arm status` | Read cached feedback. `arm state` requests a fresh device sample and can open the serial port. |
| `lite3 arm operation ID` | Read the operation with the specified ID. |
| `lite3 speaker status` | Read cached speaker state. Use `speaker query` for a device query. |
| `lite3 sequence check FILE` | Load and validate a sequence locally. |

## Control changes

Review the target profile and the work area with the operator before a command. Use the complete `--execute` flag for motion, arm reconnect, speaker changes, reset and sequence execution. A missing or abbreviated flag stops the command before connection. Use `lite3 estop` to request an emergency stop without taking control. Confirm physical stopping independently.

- Timed dog actions need `--duration` in seconds. Translation speed is in m/s. Turn speed is in rad/s. See `lite3 dog --help`.
- Use full joint names, `--unit deg` or `--unit rad` and an explicit speed for `arm jog`. See [the arm notes](arm.md) for omitted joints and feedback.
- `sequence run FILE` stops at a checkpoint. Use the [SDK runner](../sdk/sequences.md) to decide whether to continue.
- Inspect the fault and read the current safety revision before `reset --revision REVISION`. Only the observed revision can clear its latch.
- Deployment has a separate confirmation. Review the inventory and build before selecting `--yes`.

## Scripts

Use `--json` for one JSON response on stdout. Check `ok` and the operation's `result`, including the reported phase and any incomplete verification. Diagnostics go to stderr. JSON maintenance uses noninteractive SSH. Use a terminal or Studio for initial authentication and sudo prompts.

| Exit | Meaning |
| --- | --- |
| 0 | Command returned a result. Check its physical verification status separately. |
| 1 | Operation failed or the operator declined the installation |
| 2 | Invalid command or input |
| 130 | Interrupted with Ctrl+C |
