"""Inspect and explicitly restart the native systemd service on the SSH host."""
import argparse
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


SERVICE = "lite3-dev-server.service"
LEGACY_SERVICE = "lite3-camera-server.service"
PROPERTIES = ("Id", "LoadState", "UnitFileState", "ActiveState", "SubState", "MainPID",
              "ExecMainStartTimestampMonotonic", "ExecMainStatus", "Result",
              "FragmentPath", "DropInPaths", "WorkingDirectory", "ExecStart")
STATUS_PROTOCOLS = {str(version) for version in range(1, 11)}


def installed_build(directory, expected):
    manifest = json.loads((directory / "_build.json").read_text(encoding="utf-8"))
    build = manifest.get("build_id") if isinstance(manifest, dict) else None
    if not isinstance(build, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", build):
        raise RuntimeError("Missing or invalid installed build")
    if expected and expected != build:
        raise RuntimeError("Installed build changed. Inspect the selected release before restarting.")
    return build


def process_identity(state):
    return state.get("MainPID", "0"), state.get("ExecMainStartTimestampMonotonic", "0")


def socket_pids(line):
    return set(re.findall(r"\bpid=(\d+)\b", line))


def port_conflicts(state, sockets):
    pid = state.get("MainPID", "0")
    return [line for line in sockets.splitlines() if line.strip()
            and (pid == "0" or socket_pids(line) != {pid})]


def require_legacy_idle(status):
    """Protocols 1 through 10 report control state without a reservation."""
    if (not isinstance(status, dict) or status.get("lease_active") is not False
            or not isinstance(status.get("dog"), dict) or status["dog"].get("phase") != "disarmed"
            or not isinstance(status.get("arm"), dict)):
        raise RuntimeError("Cannot verify idle control. Check the control lease, dog and arm.")
    finished = ("completed", "commanded_unverified", "commanded_out_of_tolerance", "cancelled", "fault", "failed")
    for field in ("operation", "hardware_operation", "elasticity_operation"):
        operation = status["arm"].get(field)
        if operation is not None and (not isinstance(operation, dict) or operation.get("phase") not in finished):
            raise RuntimeError("Cannot verify idle control. Check the R5 arm operation.")


@contextmanager
def probe_timeout(seconds):
    # The remote Linux helper runs on the main thread. An interval timer bounds
    # the whole exchange, including a peer that trickles individual header bytes.
    if not hasattr(signal, "setitimer"):
        # Permit portable offline HTTP tests; deployed hosts always have setitimer.
        yield
        return
    def expired(_signum, _frame):
        raise TimeoutError("HTTP probe exceeded {:.2f}s".format(seconds))
    handler = signal.signal(signal.SIGALRM, expired)
    started = time.monotonic()
    timer = signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
        if timer[0]:
            signal.setitimer(signal.ITIMER_REAL, max(0.001, timer[0] - (time.monotonic() - started)), timer[1])


class ServiceManager:
    def __init__(self, port=8080, lines=50, timeout=30, expect_build=None):
        self.port = port
        self.lines = lines
        self.timeout = timeout
        self.expect_build = expect_build
        self.privilege = []
        self.deadline = None

    def remaining(self, maximum):
        if self.deadline is None:
            return maximum
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Timed out waiting for the restarted service")
        return min(remaining, maximum)

    def command(self, args, allow_missing=False, timeout=10):
        try:
            result = subprocess.run(self.privilege + args, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, universal_newlines=True,
                                    timeout=self.remaining(timeout))
        except subprocess.TimeoutExpired as error:
            output = error.output or ""
            if isinstance(output, bytes):
                output = output.decode("utf-8", errors="replace")
            raise RuntimeError("Timed out running {}: {}".format(" ".join(args), output.strip()))
        except OSError as error:
            raise RuntimeError("Cannot run {}: {}".format(args[0], error))
        # Some systemd versions return nonzero for an absent unit with properties.
        if result.returncode and not (allow_missing and "LoadState=not-found" in result.stdout.splitlines()):
            raise RuntimeError("{} failed (exit {}): {}".format(" ".join(args), result.returncode, result.stdout.strip()))
        return result.stdout

    def unit(self, name):
        output = self.command(["systemctl", "show", "--no-pager", "--all",
                               "--property=" + ",".join(PROPERTIES), name], allow_missing=True)
        state = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if not all(key in state for key in ("LoadState", "ActiveState", "MainPID")):
            raise RuntimeError("Incomplete systemd state for {}: {}".format(name, output.strip()))
        return state

    def sockets(self):
        # Inspect IPv4 and IPv6 listeners, including listeners bound to a LAN address.
        return self.command(["ss", "-H", "-ltnp", "sport = :{}".format(self.port)])

    def http_identity(self):
        timeout = self.remaining(1)
        connection = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            with probe_timeout(timeout):
                connection.request("GET", "/api/status")
                response = connection.getresponse()
                if (response.status != 200 or response.getheader("X-Lite3-Dev-Protocol") != "12"
                        or response.getheader("X-Lite3-Camera-Protocol") != "1"):
                    raise RuntimeError("HTTP port {} returned status {} with unsupported Lite3 protocol headers".format(
                        self.port, response.status))
                body = response.read(65537)
                if len(body) > 65536:
                    raise ValueError("status body exceeds 64 KiB")
                status = json.loads(body.decode("utf-8"))
                if (not isinstance(status, dict) or status.get("environment") not in ("dev", "dist")
                        or status.get("mode") not in ("disabled", "readonly", "hardware")):
                    raise ValueError("invalid development status")
                build = response.getheader("X-Lite3-Build")
                return "HTTP ready on port {}: environment={}, mode={}, build={}".format(
                    self.port, status["environment"], status["mode"], build or "unavailable"), build
        except (OSError, HTTPException, ValueError) as error:
            raise RuntimeError("HTTP port {} is unavailable: {}".format(self.port, error))
        finally:
            connection.close()

    def report(self):
        states = []
        for name in (SERVICE, LEGACY_SERVICE):
            state = self.unit(name)
            states.append(state)
            print("{}: {}".format(name, ", ".join("{}={}".format(key, state.get(key, ""))
                                                   for key in PROPERTIES if key != "Id")), flush=True)
        sockets = self.sockets()
        print("Listeners on port {}:\n{}".format(self.port, sockets.strip() or "none"), flush=True)
        pids = sorted(socket_pids(sockets))
        if pids:
            print(self.command(["ps", "-ww", "-p", ",".join(pids), "-o", "pid=,ppid=,args="]).strip(), flush=True)
        legacy = states[1]["ActiveState"] == "active"
        if port_conflicts(states[1] if legacy else states[0], sockets):
            print("Listener conflict: a process outside {} owns this port (possibly detached). "
                  "Inspect the PID and command above and resolve it before restart.".format(SERVICE), flush=True)
        if legacy:
            print("Restart will stop {} after the control check.".format(LEGACY_SERVICE), flush=True)
        try:
            print(self.http_identity()[0], flush=True)
        except RuntimeError as error:
            print(str(error), flush=True)

    def logs(self):
        print(self.command(["journalctl", "--no-pager", "-b", "-n", str(self.lines),
                            "-o", "short-iso", "-u", SERVICE, "-u", LEGACY_SERVICE]).rstrip(), flush=True)

    def deployment_approval(self, action, legacy=False):
        """Check idle control before upload and immediately before activation."""
        timeout = self.remaining(2)
        connection = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            with probe_timeout(timeout):
                try:
                    connection.request("POST", "/api/deployment/" + action, b"{}",
                                       {"Content-Type": "application/json"})
                except ConnectionRefusedError:
                    if action != "check":
                        raise
                    print("No listener on port {}. The restart check will verify the service state.".format(self.port))
                    return None
                response = connection.getresponse()
                protocol = response.getheader("X-Lite3-Dev-Protocol")
                if response.status == 404 and protocol in STATUS_PROTOCOLS:
                    connection.close()
                    connection.request("GET", "/api/status")
                    status = connection.getresponse()
                    if status.status != 200 or status.getheader("X-Lite3-Dev-Protocol") != protocol:
                        raise RuntimeError("Cannot verify idle control on the older Lite3 server.")
                    require_legacy_idle(json.loads(status.read(65536)))
                    print("Robot control is idle. Protocol {} has no deployment reservation.".format(protocol))
                    return None
                if (response.status == 404 and protocol is None and response.getheader("X-Lite3-Camera-Protocol") == "1"
                        and (action == "check" or legacy)):
                    print("The legacy camera server has no robot control.")
                    return None
                if protocol not in ("11", "12"):
                    raise RuntimeError("Cannot verify idle control. Unsupported Lite3 protocol on port {}.".format(
                        self.port))
                record = json.loads(response.read(4096))
                if not isinstance(record, dict):
                    raise RuntimeError("Invalid deployment approval")
                if response.status != 200:
                    raise RuntimeError(str(record.get("error", "Control is busy.")))
                if type(record.get("pid")) is not int or record["pid"] <= 0:
                    raise RuntimeError("Missing server PID in the deployment approval")
                return record
        except (OSError, HTTPException, ValueError) as error:
            raise RuntimeError("Cannot {} idle control: {}".format(action, error)) from error
        finally:
            connection.close()

    def reserve(self, previous, legacy=False):
        record = self.deployment_approval("reserve", legacy)
        if record is None:
            return None
        if str(record["pid"]) != previous["MainPID"]:
            raise RuntimeError("The listener does not match the systemd process")
        # The manager and the process use the same monotonic clock.
        expires = record.get("expires_at")
        if type(expires) not in (float, int) or not math.isfinite(expires):
            raise RuntimeError("Invalid deployment reservation deadline")
        return expires

    def prepare_activation(self, *, stop_current=False):
        """Check control before a local restart or a handoff to a branch launcher."""
        previous = self.unit(SERVICE)
        if previous["LoadState"] != "loaded":
            raise RuntimeError("{} has LoadState={}; deploy the service and resolve any mask before restart".format(
                SERVICE, previous["LoadState"]))
        if stop_current:
            # Older branches install in the home directory. Newer ones select a release.
            directory = previous.get("WorkingDirectory")
            if not directory:
                raise RuntimeError("Cannot locate the installed service directory.")
            installed_build(Path(directory), self.expect_build)
        legacy = self.unit(LEGACY_SERVICE)
        migrating = legacy["ActiveState"] not in ("inactive", "failed")
        if migrating and (previous["ActiveState"] not in ("inactive", "failed") or previous["MainPID"] != "0"):
            raise RuntimeError("Cannot verify idle control while both Lite3 services are active.")
        owner = legacy if migrating else previous
        sockets = self.sockets()
        conflicts = port_conflicts(owner, sockets)
        if conflicts:
            raise RuntimeError("Restart refused: listener conflict on port {}:\n{}\n"
                               "Inspect and explicitly stop the conflicting process first.".format(
                                   self.port, "\n".join(conflicts)))
        self.deadline = time.monotonic() + self.timeout
        if owner["ActiveState"] == "active" and owner["MainPID"] != "0":
            if not sockets.strip():
                raise RuntimeError("Cannot reserve idle control without a systemd listener.")
            expires = self.reserve(owner, migrating)
            unit = LEGACY_SERVICE if migrating else SERVICE
            current = self.unit(unit)
            if current["ActiveState"] != "active" or process_identity(owner) != process_identity(current):
                raise RuntimeError("Server changed during the control check. Inspect it before restarting.")
            if expires is not None and time.monotonic() >= expires:
                raise RuntimeError("Deployment reservation expired before restart")
            if migrating or stop_current:
                print("Stopping {} before starting the new build.".format(unit), flush=True)
                self.command(["systemctl", "stop", unit], timeout=self.timeout)
                return previous, "start"
            return previous, "restart"
        elif (owner["ActiveState"] in ("inactive", "failed") and
              owner["MainPID"] == "0" and not sockets.strip()):
            # A start cannot interrupt a process that appeared after the check.
            return previous, "start"
        raise RuntimeError("Cannot establish a stable service state for release activation")

    def restart(self):
        previous, action = self.prepare_activation()
        self.command(["systemctl", action, SERVICE], timeout=self.timeout)
        last = "waiting for a fresh systemd process"
        while time.monotonic() < self.deadline:
            state = self.unit(SERVICE)
            if state["ActiveState"] == "failed":
                raise RuntimeError("{} failed: Result={}, ExecMainStatus={}".format(
                    SERVICE, state.get("Result"), state.get("ExecMainStatus")))
            fresh = (state["ActiveState"] == "active" and state.get("SubState") == "running"
                     and state["MainPID"] != "0" and process_identity(state) != process_identity(previous))
            if fresh:
                sockets = self.sockets()
                if port_conflicts(state, sockets):
                    raise RuntimeError("Listener conflict after restart on port {}:\n{}".format(self.port, sockets.strip()))
                if sockets.strip():
                    try:
                        message, build = self.http_identity()
                    except RuntimeError as error:
                        last = str(error)
                    else:
                        if self.expect_build and build != self.expect_build:
                            raise RuntimeError("HTTP build mismatch: expected {}, received {}".format(
                                self.expect_build, build or "unavailable"))
                        # Recheck process identity after I/O so a crash/restart cannot pass readiness.
                        after = self.unit(SERVICE)
                        if (after["ActiveState"] == "active" and after.get("SubState") == "running"
                                and process_identity(after) == process_identity(state)):
                            print("Restarted {} (PID {}). {}".format(SERVICE, state["MainPID"], message), flush=True)
                            return
                        last = "systemd process changed during HTTP verification"
                else:
                    last = "systemd PID {} has no listener on port {}".format(state["MainPID"], self.port)
            time.sleep(min(0.2, max(0, self.deadline - time.monotonic())))
        raise RuntimeError("Timed out after {}s: {}".format(self.timeout, last))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("idle", "status", "logs", "prepare", "restart"))
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--lines", type=int, default=50)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--expect-build")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or not 1 <= args.lines <= 10000 or not 1 <= args.timeout <= 300:
        parser.error("port, lines or timeout is outside its allowed range")
    if args.action == "prepare" and not args.expect_build:
        parser.error("Branch activation requires --expect-build")
    if args.expect_build is not None and args.action not in ("restart", "prepare"):
        parser.error("--expect-build requires activation")
    manager = ServiceManager(args.port, args.lines, args.timeout, args.expect_build)
    try:
        if args.action == "idle":
            if manager.deployment_approval("check") is not None:
                print("Robot control is idle.")
            return 0
        if os.getuid() != 0:
            print("Service management uses sudo to inspect all listener owners and the journal.", flush=True)
            subprocess.run(["sudo", "-v"], check=True)
            manager.privilege = ["sudo", "-n"]
        if args.action == "status":
            manager.report()
        elif args.action == "logs":
            manager.logs()
        elif args.action == "prepare":
            manager.prepare_activation(stop_current=True)
        else:
            selection = Path.home() / "lite3-dev-server" / "current"
            manager.expect_build = installed_build(selection, manager.expect_build)
            manager.restart()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        if args.action == "idle":
            print("Deployment stopped: {}".format(error), file=sys.stderr, flush=True)
            return 1
        print("Service {} failed: {}".format(args.action, error), file=sys.stderr, flush=True)
        if args.action in ("restart", "prepare"):
            manager.deadline = None
            for diagnostic in (manager.report, manager.logs):
                try:
                    diagnostic()
                except (OSError, RuntimeError) as detail:
                    print("Diagnostic unavailable: {}".format(detail), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
