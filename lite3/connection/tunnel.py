"""Select SSH routes and check the HTTP service before publishing a URL."""
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import ipaddress
import logging
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from lite3._compatibility import capabilities


LOG = logging.getLogger('lite3.launcher')
SSH_OPTIONS = ["-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=15",
               "-o", "ServerAliveCountMax=3"]
ROBOT_NETWORK = ipaddress.IPv4Network("192.168.1.0/24")
ROBOT_GATEWAY = "192.168.2.1"


def macos_route(address):
    """Read the kernel's IPv4 route. Do not send packets or change the route."""
    try:
        result = subprocess.run(["route", "-n", "get", address],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    fields = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    if fields.get("route to") != address or not fields.get("destination"):
        return None
    flags = set(fields.get("flags", "").strip("<>").split(","))
    if not fields.get("interface") or "UP" not in flags or flags & {"REJECT", "BLACKHOLE"}:
        return None
    if "GATEWAY" in flags and not fields.get("gateway"):
        return None
    fields["on_link"] = "GATEWAY" not in flags
    return fields


def macos_wifi_interfaces():
    """Find Wi-Fi hardware interfaces. USB network interfaces also use enN names."""
    try:
        result = subprocess.run(["networksetup", "-listallhardwareports"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if result.returncode:
        return set()
    interfaces = set()
    hardware_port = None
    for line in result.stdout.splitlines():
        key, separator, value = line.partition(":")
        if not line.strip():
            hardware_port = None
        elif separator and key.strip() == "Hardware Port":
            hardware_port = value.strip()
        elif separator and key.strip() == "Device" and hardware_port in ("Wi-Fi", "AirPort"):
            if re.fullmatch(r"en[0-9]+", value.strip()):
                interfaces.add(value.strip())
    return interfaces


def resolve_jump(target: str, jump=None, direct: bool = False):
    """Select one path for SSH and SCP per command. Use manual options when supplied."""
    if jump or direct:
        return jump
    if sys.platform != "darwin":
        return None
    username, separator, host = target.rpartition("@")
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        # Let OpenSSH resolve aliases and DNS names with its existing proxy configuration.
        return None
    if address not in ROBOT_NETWORK:
        return None

    destination = macos_route(str(address))
    gateway = macos_route(ROBOT_GATEWAY)
    robot_link = (gateway is not None and gateway["on_link"] and
                  gateway["interface"] in macos_wifi_interfaces())
    path = "route not available"
    if destination:
        path = "{} via {}".format(destination["interface"],
                                 "on-link" if destination["on_link"] else destination["gateway"])
        # A phone can use the same subnet as the perception host.
        # If robot Wi-Fi is available, use it instead of a local link on another network interface.
        direct_link = (destination["on_link"] and
                       (not robot_link or destination["interface"] == gateway["interface"]))
        if direct_link or (robot_link and
                destination.get("gateway") == ROBOT_GATEWAY and
                destination["interface"] == gateway["interface"]):
            LOG.info("Route: direct to %s (%s)", host, path)
            return None
    if robot_link:
        jump = (username + separator if separator else "") + ROBOT_GATEWAY
        LOG.info("Route: %s (%s). SSH jump host: %s on %s",
                 host, path, jump, gateway["interface"])
        return jump
    LOG.warning("Route: direct to %s (%s). The launcher did not find a robot gateway on a local Wi-Fi link. "
                "Check the robot Wi-Fi connection. To select the route manually, use --jump ysc@192.168.2.1 or --direct.",
                host, path)
    return None


def ssh_options(jump=None):
    return SSH_OPTIONS + (["-J", jump] if jump else [])


def ssh_command(host, command, jump=None):
    return ["ssh"] + ssh_options(jump) + [host, command]


def existing_session_options():
    # Keep ownership of the forward when SSH config enables sharing or backgrounding.
    options = ["-N", "-T", "-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ControlPersist=no"]
    try:
        version = subprocess.run(["ssh", "-V"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, timeout=2)
        match = re.search(r"OpenSSH(?:_for_Windows)?_(\d+)\.(\d+)", version.stdout)
    except (OSError, subprocess.TimeoutExpired):
        match = None
    # Older clients have no config setting for backgrounding. Preserve the user's IgnoreUnknown rules.
    if match is None or (int(match[1]), int(match[2])) >= (8, 7):
        options.extend(["-o", "ForkAfterAuthentication=no"])
    return options


def wait_for_existing_server(process, url, timeout, expected_identity=None):
    """Verify the forwarded listener without proxies, redirects or remote commands."""
    def interrupt_probe(sock):
        # A per-read socket timeout alone permits a slow response to exceed the deadline.
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    parsed = urlsplit(url)
    transport = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
    deadline = time.monotonic() + timeout
    last_error = "listener unavailable"
    path = "/healthz"
    while time.monotonic() < deadline:
        code = process.poll() if process else None
        if code is not None:
            raise OSError("SSH tunnel exited before the existing dev server was verified (status {}).".format(code))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        # Windows can retry a refused loopback connection until its timeout.
        # Leave time for another probe while SSH opens the forwarding listener.
        connection = transport(parsed.hostname, parsed.port, timeout=min(0.25, remaining))
        timer = None
        try:
            connection.connect()
            connection.sock.settimeout(max(0.001, deadline - time.monotonic()))
            timer = threading.Timer(max(0, deadline - time.monotonic()), interrupt_probe, [connection.sock])
            timer.daemon = True
            timer.start()
            connection.request("GET", path)
            with connection.getresponse() as response:
                if time.monotonic() >= deadline:
                    last_error = "HTTP response exceeded the readiness deadline"
                    break
                if response.status != 200 and not (path == "/healthz" and response.status == 503):
                    raise RuntimeError("The forwarded listener returned HTTP {} at {}. "
                                       "Check the target and --remote-port.".format(response.status, path))
                support = capabilities(response.headers)
                if not (support.control or support.camera or support.maintenance):
                    raise RuntimeError("Incompatible X-Lite3-Dev-Protocol and camera protocol.")
                if expected_identity and any(response.headers.get(key) != value
                                             for key, value in expected_identity.items()):
                    raise RuntimeError("The forwarded service has different control settings.")
                if path == "/healthz":
                    path = "/api/diagnostics"
                    continue
                if process is None or process.poll() is None:
                    return support
        except (OSError, HTTPException) as error:
            last_error = str(error)
        finally:
            if timer is not None:
                timer.cancel()
                timer.join()
            connection.close()
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(0.15, remaining))
    raise OSError("Existing dev server did not become ready within {} seconds: {}. "
                  "Check SSH, the running service and --remote-port; adjust --wait-timeout if needed.".format(
                      timeout, last_error))


def free_port(port: int) -> int:
    with socket.socket() as listener:
        # Windows SO_REUSEADDR can take an occupied listener address.
        listener.setsockopt(socket.SOL_SOCKET,
                            getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        try:
            listener.bind(("127.0.0.1", port))
            listener.listen(1)
            return int(listener.getsockname()[1])
        except OSError as error:
            raise OSError("Cannot use the local port. Select another --local-port: " + str(error)) from error


def stop(process):
    """Close only the child that created this forward."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
