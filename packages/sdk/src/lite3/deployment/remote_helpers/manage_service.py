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


SERVICE = "lite3.service"
PROPERTIES = ("Id", "LoadState", "UnitFileState", "ActiveState", "SubState", "MainPID",
              "ExecMainStartTimestampMonotonic", "ExecMainStatus", "Result",
              "FragmentPath", "DropInPaths", "WorkingDirectory", "ExecStart")


def process_identity(state):
    return state.get("MainPID", "0"), state.get("ExecMainStartTimestampMonotonic", "0")


def socket_pids(line):
    return set(re.findall(r"\bpid=(\d+)\b", line))


def port_conflicts(state, sockets):
    pid = state.get("MainPID", "0")
    return [line for line in sockets.splitlines() if line.strip()
            and (pid == "0" or socket_pids(line) != {pid})]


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
    def __init__(self, port=8080, lines=50, timeout=30, expect_build=None, client_protocol=None):
        if client_protocol is None:
            from lite3.protocol.common import PROTOCOL_VERSION
            client_protocol = PROTOCOL_VERSION
        self.client_protocol = client_protocol
        self.port = port
        self.lines = lines
        self.timeout = timeout
        self.expect_build = expect_build
        self.expect_release = None
        self.protocols = None
        self.privilege = []
        self.deadline = None

    def select_release(self, directory):
        """Bind both the build and its protocol checks to the selected installation."""
        manifest = json.loads((directory / "_build.json").read_text(encoding="utf-8"))
        build = manifest.get("build_id") if isinstance(manifest, dict) else None
        if not isinstance(build, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", build):
            raise RuntimeError("Missing or invalid installed build")
        if self.expect_build and self.expect_build != build:
            raise RuntimeError("Installed build changed. Inspect the selected release before restarting.")
        version = manifest.get("version")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise RuntimeError("Missing or invalid installed release")
        self.expect_build = build
        self.expect_release = version
        self.protocols = (manifest.get("control_protocol"), manifest.get("camera_protocol"))
        if not all(isinstance(v, str) and v.isdecimal() for v in self.protocols):
            raise RuntimeError("Invalid service protocol revisions in manifest")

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
                release = response.getheader("X-Lite3-Release")
                if self.expect_release and release != self.expect_release:
                    raise RuntimeError("Expected Lite3 release {}, received {}".format(self.expect_release, release))
                expected = self.protocols
                protocols = (response.getheader("X-Lite3-Dev-Protocol"),
                             response.getheader("X-Lite3-Camera-Protocol"))
                if response.status != 200 or (expected is not None and protocols != expected):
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
        state = self.unit(SERVICE)
        print("{}: {}".format(SERVICE, ", ".join("{}={}".format(key, state.get(key, ""))
                                                  for key in PROPERTIES if key != "Id")), flush=True)
        sockets = self.sockets()
        print("Listeners on port {}:\n{}".format(self.port, sockets.strip() or "none"), flush=True)
        pids = sorted(socket_pids(sockets))
        if pids:
            print(self.command(["ps", "-ww", "-p", ",".join(pids), "-o", "pid=,ppid=,args="]).strip(), flush=True)
        if port_conflicts(state, sockets):
            print("Listener conflict: a process outside {} owns this port (possibly detached). "
                  "Inspect the PID and command above and resolve it before restart.".format(SERVICE), flush=True)
        try:
            print(self.http_identity()[0], flush=True)
        except RuntimeError as error:
            print(str(error), flush=True)

    def logs(self):
        print(self.command(["journalctl", "--no-pager", "-b", "-n", str(self.lines),
                            "-o", "short-iso", "-u", SERVICE]).rstrip(), flush=True)

    def deployment_approval(self, action):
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
                if protocol != self.client_protocol:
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

    def reserve(self, previous):
        record = self.deployment_approval("reserve")
        if str(record["pid"]) != previous["MainPID"]:
            raise RuntimeError("The listener does not match the systemd process")
        # The manager and the process use the same monotonic clock.
        expires = record.get("expires_at")
        if type(expires) not in (float, int) or not math.isfinite(expires):
            raise RuntimeError("Invalid deployment reservation deadline")
        return expires

    def prepare_activation(self):
        """Reserve idle control before replacing a running service."""
        previous = self.unit(SERVICE)
        if previous["LoadState"] != "loaded":
            raise RuntimeError("{} has LoadState={}; deploy the service and resolve any mask before restart".format(
                SERVICE, previous["LoadState"]))
        sockets = self.sockets()
        conflicts = port_conflicts(previous, sockets)
        if conflicts:
            raise RuntimeError("Restart refused: listener conflict on port {}:\n{}\n"
                               "Inspect and explicitly stop the conflicting process first.".format(
                                   self.port, "\n".join(conflicts)))
        self.deadline = time.monotonic() + self.timeout
        if previous["ActiveState"] == "active" and previous["MainPID"] != "0":
            if not sockets.strip():
                raise RuntimeError("Cannot reserve idle control without a systemd listener.")
            expires = self.reserve(previous)
            current = self.unit(SERVICE)
            if current["ActiveState"] != "active" or process_identity(previous) != process_identity(current):
                raise RuntimeError("Server changed during the control check. Inspect it before restarting.")
            if time.monotonic() >= expires:
                raise RuntimeError("Deployment reservation expired before restart")
            return previous, "restart"
        elif (previous["ActiveState"] in ("inactive", "failed") and
              previous["MainPID"] == "0" and not sockets.strip()):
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
    parser.add_argument("action", choices=("idle", "status", "logs", "restart"))
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--lines", type=int, default=50)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--expect-build")
    parser.add_argument("--client-protocol")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or not 1 <= args.lines <= 10000 or not 1 <= args.timeout <= 300:
        parser.error("port, lines or timeout is outside its allowed range")
    if args.expect_build is not None and args.action != "restart":
        parser.error("--expect-build requires activation")
    manager = ServiceManager(args.port, args.lines, args.timeout, args.expect_build, args.client_protocol)
    try:
        if args.action == "idle":
            if manager.deployment_approval("check") is not None:
                print("Robot control is idle.")
            return 0
        if os.getuid() != 0:
            print("Service management uses sudo to inspect all listener owners and the journal.", flush=True)
            subprocess.run(["sudo", "-v"] if sys.stdin.isatty() else ["sudo", "-S", "-v"], check=True)
            manager.privilege = ["sudo", "-n"]
        if args.action == "status":
            manager.report()
        elif args.action == "logs":
            manager.logs()
        else:
            selection = Path.home() / "lite3" / "current"
            manager.select_release(selection)
            manager.restart()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        if args.action == "idle":
            print("Deployment stopped: {}".format(error), file=sys.stderr, flush=True)
            return 1
        print("Service {} failed: {}".format(args.action, error), file=sys.stderr, flush=True)
        if args.action == "restart":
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
