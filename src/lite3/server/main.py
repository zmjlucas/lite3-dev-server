#!/usr/bin/env python3
"""Lite3 development server: shared cameras and bounded robot communications."""
import argparse
from contextlib import ExitStack
import logging
import re
import signal
import sys

from lite3.server.camera import wide_angle
from lite3.server._logging import configure_logging
from lite3.server.camera.controller import CaptureController
from lite3.server.camera.sessions import LatestFrame
from lite3.server.camera.sources import validate_camera_ports
from lite3.server.dog.state_capture import validate_interface
from lite3.server.http.server import DEFAULT_BIND, CameraHttpServer
from lite3.server.runtime_info import runtime_identity

STARTUP_SOURCES = ("realsense", "v4l2", "none")
LOG = logging.getLogger('lite3.server')


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=STARTUP_SOURCES, default="realsense")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port (use 0 for a free port)")
    parser.add_argument("--bind", default=DEFAULT_BIND, help="listen address (default: all IPv4 interfaces)")
    parser.add_argument("--width", type=int, default=640, help="frame width in pixels for each stream")
    parser.add_argument("--height", type=int, default=480, help="frame height in pixels for each stream")
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--quality", type=int, default=70, help="camera JPEG quality (1 to 100)")
    parser.add_argument("--depth", action="store_true", help="show RealSense depth with false colors beside RGB")
    parser.add_argument("--serial", help="select a RealSense camera by serial number")
    parser.add_argument("--camera-port", action="append", default=[], metavar="KIND=PORT",
                        help="assign a USB port to a camera without a serial number, e.g. arm=2-1.3 or depth=2-7")
    parser.add_argument("--retry-camera", action="store_true",
                        help="retry failed capture every 5 seconds (used by the boot service)")
    parser.add_argument("--device", help="V4L2 RGB device path (required for --source v4l2)")
    parser.add_argument("--wide-angle-host", metavar="IPV4", help="motion host's RTSP camera address (default: 192.168.1.120)")
    parser.add_argument("--env", choices=("dev", "dist"), default="dist",
                        help="project environment (default: dist, real hardware)")
    parser.add_argument("--control-mode", choices=("disabled", "readonly", "hardware"), default="hardware")
    parser.add_argument("--dog-host", default="192.168.1.120", help="motion host IPv4 for UDP port 43893")
    parser.add_argument("--dog-state-port", type=int, default=43897,
                        help="local UDP port for pushed dog state (default: 43897)")
    parser.add_argument("--dog-state-interface", type=validate_interface, metavar="IFACE",
                        help="passively capture dog state on this Linux interface, preserving ROS UDP ownership (requires CAP_NET_RAW)")
    parser.add_argument("--arm-device", default="/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0")
    parser.add_argument("--arm-host", help="optional SSH host for the R5 serial gateway")
    options = parser.parse_args(argv)
    if options.camera_port and options.source == "none":
        parser.error("--camera-port requires --source realsense or v4l2")
    try:
        validate_camera_ports(options.camera_port)
    except ValueError as error:
        parser.error(str(error))
    if options.wide_angle_host is None and options.source in ("realsense", "v4l2"):
        options.wide_angle_host = "192.168.1.120"
    if not 1 <= options.dog_state_port <= 65535:
        parser.error("--dog-state-port must be between 1 and 65535")
    if options.wide_angle_host is not None:
        try:
            wide_angle.validate_host(options.wide_angle_host)
        except ValueError as error:
            parser.error(str(error))
        if options.source not in ("realsense", "v4l2"):
            parser.error("--wide-angle-host requires --source realsense or v4l2")
    if options.source == "v4l2":
        if not re.fullmatch(r"/dev/(?:video[0-9]+|v4l/by-id/[A-Za-z0-9_][A-Za-z0-9_.:+-]*)", options.device or ""):
            parser.error("--source v4l2 requires --device /dev/videoN or /dev/v4l/by-id/NAME")
        if options.depth or options.serial is not None:
            parser.error("--source v4l2 does not support --depth or --serial")
    elif options.device is not None:
        parser.error("--device requires --source v4l2")
    if not 0 <= options.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if min(options.width, options.height, options.fps) <= 0:
        parser.error("--width, --height and --fps must be positive")
    if not 1 <= options.quality <= 100:
        parser.error("--quality must be between 1 and 100")
    return options


def development_services(options):
    """Construct lazy dog and arm gateways for the selected control mode."""
    from lite3.server.arm.gateway import ArmGateway
    from lite3.server.control.service import ControlService
    from lite3.server.dog.state import DogStateReceiver
    arm_gateway = None
    try:
        if options.control_mode == "hardware":
            from lite3.server.arm.motion import ArmMotionGateway
            arm_gateway = ArmMotionGateway(options.arm_device, host=options.arm_host)
        elif options.control_mode == "readonly":
            arm_gateway = ArmGateway(device=options.arm_device, host=options.arm_host)
        dog_state = (DogStateReceiver(options.dog_host, options.dog_state_port,
                                     interface=options.dog_state_interface)
                     if options.control_mode in ("hardware", "readonly") else None)
        control = ControlService(mode=options.control_mode, dog_host=options.dog_host,
                                 arm_gateway=arm_gateway if options.control_mode == "hardware" else None,
                                 environment=options.env, dog_state=dog_state)
        return control, arm_gateway
    except Exception:
        if arm_gateway is not None:
            arm_gateway.close()
        raise


def main(argv=None):
    configure_logging()
    options = parse_args(argv)
    identity = runtime_identity(options)
    try:
        control, arm_gateway = development_services(options)
    except (OSError, ValueError) as error:
        LOG.error("Invalid development server configuration: %s", error)
        return 2
    controller = None
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    with ExitStack() as listener:
        try:
            with ExitStack() as services:
                if arm_gateway is not None and not control.arm_diagnostics:
                    services.callback(arm_gateway.close)
                services.callback(control.close)
                controller = CaptureController(options) if options.source != "none" else None
                frames = controller.frames if controller else LatestFrame("none")

                for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
                    signum = getattr(signal, name, None)
                    if signum is not None:
                        signal.signal(signum, request_stop)

                try:
                    server = CameraHttpServer(options.port, frames, controller, bind=options.bind,
                                              control=control, arm_gateway=arm_gateway,
                                              runtime_info=identity)
                except OSError as error:
                    LOG.error("Cannot listen on %s:%s: %s", options.bind, options.port, error)
                    return 1

                listener.enter_context(server)
                control.start()
                if controller:
                    controller.start()
                print("http://{}:{}/".format(options.bind, server.server_port), flush=True)
                while not stopping:
                    server.handle_request()
        finally:
            stopped = controller.shutdown() if controller else True
    if not stopped:
        LOG.error("Camera shutdown timed out")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
