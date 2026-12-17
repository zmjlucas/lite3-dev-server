# Connect and inspect a robot

Use the [status check](index.md) first when the service already runs at `http://192.168.1.103:8080`. A connection opens when Python enters `async with`. The SDK checks the service identity and reports support for control and cameras separately.

| Connection | When to use it |
| --- | --- |
| `Robot("http://192.168.1.103:8080")` | The service is reachable over HTTP on your private network. |
| `Robot.from_profile("lab")` | You saved the connection settings under the name `lab`. |
| `Robot.connect(profile)` | Your code already has a `Profile` object. |
| `Robot.from_ssh(host="192.168.1.103")` | The host runs the service and accepts SSH. The SDK opens a local tunnel and closes it on exit. |

For SSH, the default user is `ysc`. The default password is a single apostrophe (`'`). Use a password prompt and pass its result as `password=` for the connection. Leave `jump` unset for automatic route selection. Set `jump="192.168.2.1"` to use the robot gateway. Verify each host key before the first connection.

## Save a profile and check startup

Run `python lab_profile.py` to save the direct HTTP profile `lab`. This replaces any profile with that name. The example limits timed movement to a maximum speed value of 0.15 and a duration of one second.

```python
--8<-- "docs/sdk/examples/lab_profile.py"
```

The SDK starts quietly. The example supplies an async `startup_hook` to print a report each time the connection opens. The same report is available later from `await robot.diagnose()`. A camera error appears in `camera_error`. If control is unavailable, `status` can be `None`.

Profiles live in `~/.config/lite3/profiles.json` by default. `LITE3_PROFILES` selects another file. Use `list_profiles()` to inspect saved entries and `load_profile("lab")` to read a single entry. Run file operations with `asyncio.to_thread` inside an async program. Keep passwords out of profile files and logs.

## Inspect the host before deployment

Install OpenSSH with `ssh` and `scp`. Run `python inspect_host.py`. It checks the route and requests the service inventory over SSH. This check works before the HTTP service starts.

```python
--8<-- "docs/sdk/examples/inspect_host.py"
```

!!! warning "Check each fingerprint"
    Ask the operator for the fingerprint through a trusted channel. Compare the complete value for each host. Approve only a match. If a known key changes, stop and ask the operator to check the host.

## Install or upgrade the service

Use the `Maintenance` object from the example. Check `inventory.data["installed"]`, then run `await service.doctor()` and inspect its `output` for missing dependencies. Compare the packaged build from `await service.payload()` with the inventory.

1. Ask all operators to release control. Confirm that the robot has stopped.
2. With approval to change the host, call `await service.install()` for a first installation or `await service.upgrade()` for an existing service. Both operations upload the packaged service and restart it.
3. Keep the returned `build_id` and `backup`. Run `await service.inspect()` again and compare the active build. Repeat the [status check](index.md).
4. If activation fails, collect `await service.logs()`. Check the previous build with the operator before using `await service.rollback()`. See [upgrade recovery](troubleshooting.md#recover-an-upgrade).

Keep the credentials in memory for the current operation only. The [CLI reference](https://github.com/zmjlucas/lite3-studio/blob/dev/docs/development/cli.md) covers the terminal workflow.
