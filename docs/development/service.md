# Operate Lite3 Service

Lite3 Service runs on the perception host at `192.168.1.103:8080`. It accesses the motion controller at `192.168.1.120:43893`. Use a trusted private network. A GitHub release leaves the service on the robot unchanged.

## Before installation

Use the [Studio setup panel](../studio/README.md) or the [CLI](cli.md). On the workstation, install OpenSSH with `ssh` and `scp`. Confirm each host fingerprint with the operator, including the gateway at `192.168.2.1` when used. The default account is `ysc`. The default SSH and sudo password is `'`.

```sh
lite3 service inspect --host 192.168.1.103
lite3 doctor --host 192.168.1.103
```

Record the unit names, selected and running builds, listener PID, lease owner, and missing dependencies. The host needs systemd, Python 3.8 or later, sudo, Bash, `ss` and `flock`. Check NumPy, OpenCV and pyrealsense2 for RealSense, and pyserial for the R5. The ZIP includes the service's pinned Python utilities. System packages, USB permissions and device drivers stay on the robot. Verify that the account has access to the selected devices.

## Replace an older unit

Keep the old installation intact while you review the inventory. Agree on a maintenance window with the robot operator. Stop all control sessions, verify idle control and confirm by observation that the dog and arm have stopped. Use an independent physical stop procedure if you cannot verify the current state. Resolve an unknown listener or an incompatible idle check before installing.

1. On the perception host, inspect `systemctl status lite3-dev-server.service lite3-camera-server.service` and `sudo ss -ltnp 'sport = :8080'`. Identify the active unit and its actual installation directory with `systemctl cat UNIT`.
2. Save the old directory, unit file and drop-ins to a separate backup. Record its enabled and running states. For example, for the former development service use `sudo tar -czf "$HOME/old-lite3.tar.gz" -C / home/ysc/lite3-dev-server etc/systemd/system/lite3-dev-server.service`. Include the `.service.d` directory if present. Verify the archive with `tar -tzf "$HOME/old-lite3.tar.gz"`. Keep the original files.
3. After the operator approves replacement, run `sudo systemctl disable --now UNIT` for each installed older unit. Substitute the exact unit name from the inventory. Confirm that port 8080 is free. If a detached process remains, identify its owner and resolve it with the operator.
4. Install the new service. To return to the former installation, verify idle control again, disable and stop `lite3.service`, restore the saved unit and directory if needed, and run `sudo systemctl daemon-reload`. Restore the original enabled and running states with `systemctl`. Confirm the PID and listener before reconnecting.

## Install or upgrade

Run `lite3 deploy` on the workstation. The default mode enables hardware control and the RealSense backend. Review the target, mode and selected build before you confirm. Choose `--control-mode readonly` for arm feedback without motion. Serial access can reset the controller. Use `--backend none` when no camera is configured.

The installed SDK and Studio each carry the release ZIP. For a separately verified release file, use `lite3 deploy --payload lite3-service-1.0.0.zip`. A checkout can build from local files. Developers can select a trusted branch with `--source dev:latest`, which needs Git, uv and network access.

The installer checks idle control, backs up an existing `~/lite3/` installation and its unit, verifies the uploaded SHA-256 and stages a release under `~/lite3/releases/`. Copy the current backup elsewhere before another deployment. The host retains only one automatically managed backup. Activation uses a deployment reservation when a compatible service is running. The unit is `lite3.service`. It starts at boot. Check the listener, process, build and both protocol revisions after the restart.

## Diagnose and recover

```sh
lite3 service status
lite3 service logs --lines 100
lite3 service inspect
```

Compare the running build with `~/lite3/current/_build.json`. For a restart, confirm idle control, then run `lite3 service restart --expect-build BUILD_ID`. If activation fails, keep the log and inspect `previous_build`. With operator approval and verified idle control, use `lite3 service rollback`. It selects the saved release and boot options and verifies the restarted process against its own manifest. Verify the client's control and camera capabilities separately. See [connection diagnostics](../sdk/troubleshooting.md).

If no previous release exists, use the saved archive. After confirming the robot is safe and the service is stopped, inspect the archive contents, extract to a separate directory, and restore the saved files to their original locations. Check the unit, its overrides and the target of `current`. Reload systemd and verify the service identity before allowing control.
