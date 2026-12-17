"""Install the native server's systemd boot service as the SSH deployment user."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile


SERVICE = "lite3.service"
LEGACY_SERVICES = ("lite3-dev-server.service", "lite3-camera-server.service")


def unit_quote(value, command=False):
    """Quote one systemd list item or command argument, including expansions."""
    value = str(value)
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError("Control characters are not allowed in service paths or arguments")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if command:
        value = value.replace("$", "$$")
    return '"' + value + '"'


def stage_release(root, filename, checksum, expected_build):
    """Verify the captured archive and manifest before publishing any path."""
    if not re.fullmatch(r"[0-9a-f]{32}\.zip", filename):
        raise ValueError("Invalid release filename")
    upload = root / filename
    data = upload.read_bytes()
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError("Incomplete or damaged upload")
    releases = root / "releases"
    releases.mkdir(exist_ok=True)
    destination = releases / upload.stem
    with tempfile.TemporaryDirectory(dir=str(root), prefix=".unpack-") as temporary:
        directory = Path(temporary) / "payload"
        with ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(directory)
        # Standalone SSH helper. Load the bundle reader from the verified upload.
        sys.path.insert(0, str(directory))
        try:
            from lite3.bundle import server_build_info
            build = server_build_info(directory)
        finally:
            sys.path.remove(str(directory))
        if build.build_id == "unknown" or build.build_id != expected_build:
            raise ValueError("Release contents do not match the expected build")
        directory.rename(destination)
    upload.unlink()
    return destination


def install_service(home, options, directory):
    home = Path(home).absolute()
    root = home / "lite3"
    directory = directory.absolute()
    server = directory / "lite3" / "server" / "__main__.py"
    if not server.is_file():
        raise RuntimeError("The deployed Lite3 Service is missing: " + str(server))
    # systemd expands dollars in arguments, but not in its executable path. env
    # keeps a Python path containing a literal dollar in the argument position.
    command = ["/usr/bin/env", sys.executable, "-u", "-m", "lite3.server", "--retry-camera"] + options
    capture_options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    capture_options.add_argument('--dog-state-interface')
    capture_options.add_argument('--control-mode', default='hardware')
    capture, _ = capture_options.parse_known_args(options)
    passive_capture = capture.dog_state_interface and capture.control_mode in ('hardware', 'readonly')
    capabilities = (["AmbientCapabilities=CAP_NET_RAW", "CapabilityBoundingSet=CAP_NET_RAW",
                     "NoNewPrivileges=true"] if passive_capture else [])
    unit = "\n".join([
        "[Unit]",
        "Description=Lite3 Service",
        "After=network.target",
        "RequiresMountsFor=" + unit_quote(directory),
        "StartLimitIntervalSec=0",
        "",
        "[Service]",
        "Type=simple",
        "User=" + str(os.getuid()),
        # WorkingDirectory is a scalar path; quotes become literal characters.
        "WorkingDirectory=" + str(directory).replace("%", "%%"),
        "Environment=" + unit_quote("HOME=" + str(home)),
        "ExecStart=" + " ".join(unit_quote(argument, command=True) for argument in command),
    ] + capabilities + [
        "Restart=on-failure",
        "RestartSec=5",
        "TimeoutStopSec=15",
        "StandardOutput=journal",
        "StandardError=journal",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])
    publish(root, directory, unit)


def rollback(home, expected):
    root = home / 'lite3'
    directory = (root / 'previous').resolve()
    if not (directory / SERVICE).is_file():
        raise RuntimeError('The previous release has no saved boot service.')
    sys.path.insert(0, str(directory))
    try:
        from lite3.bundle import server_build_info
        build = server_build_info(directory)
    finally:
        sys.path.remove(str(directory))
    if build.build_id == 'unknown' or build.build_id != expected:
        raise RuntimeError('The previous release has changed. Inspect the target again.')
    publish(root, directory)


def publish(root, directory, unit=None):
    # Detect an unavailable system manager before requesting privileges or writing /etc.
    subprocess.run(["systemctl", "show", "--property=Version", "--value"],
                   stdout=subprocess.DEVNULL, check=True)
    for legacy in LEGACY_SERVICES:
        legacy_units = subprocess.run(
            ["systemctl", "list-unit-files", "--no-legend", "--no-pager", legacy],
            stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
        if legacy_units.strip():
            state = subprocess.run(
                ["systemctl", "show", "--property=ActiveState,UnitFileState", legacy],
                stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout
            if not ({"ActiveState=inactive", "UnitFileState=disabled"} <= set(state.splitlines())):
                raise RuntimeError("Stop and disable {} before installation.".format(legacy))
    privilege = []
    if os.getuid() != 0:
        print("Installing the Lite3 boot service requires sudo on the perception host.", flush=True)
        subprocess.run(["sudo", "-v"] if sys.stdin.isatty() else ["sudo", "-S", "-v"], check=True)
        privilege = ["sudo", "-n"]
    # Pin the unit to an immutable release. Keep its options for manual rollback.
    source = directory / SERVICE
    if unit is not None:
        source.write_text(unit, encoding="utf-8")
    target = "/etc/systemd/system/" + SERVICE
    pending = target + "." + directory.name
    subprocess.run(privilege + ["install", "-o", "root", "-g", "root", "-m", "644",
                                str(source), pending], check=True)
    current = root / "current"
    with tempfile.TemporaryDirectory(dir=str(root)) as temporary:
        link = Path(temporary) / "current"
        link.symlink_to(directory.relative_to(root), target_is_directory=True)
        subprocess.run(privilege + ["mv", "-fT", pending, target], check=True)
        if current.is_symlink():
            previous = Path(temporary) / "previous"
            previous.symlink_to(current.resolve().relative_to(root), target_is_directory=True)
            previous.replace(root / "previous")
            print("Previous release retained at {}".format(current.resolve()), flush=True)
        link.replace(current)
    subprocess.run(privilege + ["systemctl", "daemon-reload"], check=True)
    subprocess.run(privilege + ["systemctl", "enable", SERVICE], check=True)
    print("Enabled {} for every boot. Use lite3 service status to inspect it.".format(SERVICE), flush=True)


def main():
    try:
        home = Path.home()
        if sys.argv[1] == 'rollback':
            rollback(home, sys.argv[2])
            return 0
        directory = stage_release(home / "lite3", *sys.argv[1:4])
        install_service(home, sys.argv[4:], directory)
    except (ImportError, BadZipFile, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print("Lite3 Service installation failed: {}. A running systemd host and root/sudo "
              "access are required.".format(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
