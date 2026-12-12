"""Linux camera source discovery and user-visible source labels."""
from collections import Counter
import errno
import hashlib
import os
from pathlib import Path
import re
import struct
from typing import Dict, Iterable

from lite3.server.camera import wide_angle

SOURCE_LABELS = {"realsense": "RealSense", "v4l2": "V4L2 RGB", "none": "No camera",
                 "rtsp": wide_angle.LABEL}
SOURCE_KINDS = {"d435i": "depth", "sxw": "arm", "rtsp": "wide_angle"}
_DISCOVERY_SESSION = os.urandom(16).hex()


def validate_camera_ports(assignments: Iterable[str]) -> Dict[str, str]:
    """Map each assigned Linux USB port to its permitted camera kind."""
    ports: Dict[str, str] = {}
    for assignment in assignments:
        kind, _, port = assignment.partition("=")
        if kind not in ("arm", "depth") or not re.fullmatch(r"[1-9]\d*-[1-9]\d*(?:\.[1-9]\d*)*", port):
            raise ValueError("--camera-port requires arm=PORT or depth=PORT, for example arm=2-1.3")
        if port in ports:
            raise ValueError("Assign USB port {} only once".format(port))
        ports[port] = kind
    return ports


def source_for_id(detected, source_id):
    """Resolve only unambiguous source IDs, including unavailable matches."""
    matches = [entry for entry in detected if entry["id"] == source_id]
    if len(matches) > 1:
        raise ValueError("Multiple USB nodes match this camera source ID")
    return matches[0] if matches else None


def physical_port_matches(physical_port, usb_path):
    if not physical_port or not usb_path:
        return False
    port, parent = Path(physical_port), Path(usb_path)
    return port == parent or parent in port.parents


def v4l2_formats(device):
    """Read Linux V4L2 capabilities/formats without configuring or starting capture."""
    import fcntl  # Keep the module importable on Windows and macOS.

    descriptor = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    try:
        # Linux videodev2.h: v4l2_capability (104 bytes), v4l2_fmtdesc (64 bytes).
        capabilities = bytearray(104)
        fcntl.ioctl(descriptor, 0x80685600, capabilities)  # VIDIOC_QUERYCAP
        caps, device_caps = struct.unpack_from("=II", capabilities, 84)
        if caps & 0x80000000:  # V4L2_CAP_DEVICE_CAPS: use this node, not the parent union.
            caps = device_caps
        if not caps & 0x00000001 or not caps & 0x04000000:  # VIDEO_CAPTURE and STREAMING
            return set()
        formats = set()
        for index in range(256):
            description = bytearray(64)
            struct.pack_into("=II", description, 0, index, 1)  # VIDEO_CAPTURE buffer type
            try:
                fcntl.ioctl(descriptor, 0xc0405602, description)  # VIDIOC_ENUM_FMT
            except OSError as error:
                if error.errno == errno.EINVAL:
                    break
                raise
            fourcc = struct.unpack_from("=I", description, 44)[0]
            formats.add(struct.pack("<I", fourcc).decode("ascii", errors="replace"))
        if formats and not os.access(device, os.R_OK | os.W_OK):
            raise PermissionError(errno.EACCES, "Capture requires read/write access", device)
        return formats
    finally:
        os.close(descriptor)


def camera_device_owners(proc_root):
    """Best-effort read-only scan; never treat our shared capture as a conflict."""
    owners = {}
    try:
        processes = list(Path(proc_root).iterdir())
    except OSError:
        return owners
    for process in processes:
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            descriptors = list((process / "fd").iterdir())
        except OSError:
            continue  # Process exited or procfs denies access to its descriptors.
        for descriptor in descriptors:
            try:
                device = os.readlink(str(descriptor))
            except OSError:
                continue
            if not re.fullmatch(r"/dev/(video[0-9]+|bus/usb/[0-9]+/[0-9]+)", device):
                continue
            try:
                name = Path(os.readlink(str(process / "exe"))).name
            except OSError:
                try:
                    name = (process / "comm").read_text(errors="replace").strip()
                except OSError:
                    name = "another process"
            owners[device] = "{} (PID {})".format(name, process.name)
    return owners


def sysfs_rgb_node(node, usb, kind):
    """Identify an inaccessible RGB node without guessing its /dev/video number."""
    if (node / "index").read_text().strip() != "0":
        return False  # UVC metadata has a separate index on the same interface.
    if kind == "sxw":
        return True
    names = [(node / "name").read_text()]
    for parent in node.resolve().parents:
        if parent == usb:
            break
        if (parent / "interface").is_file():
            names.append((parent / "interface").read_text())
    return any(re.search(r"\brgb\b", name, re.I) for name in names)


def discover_sources(sysfs_root=Path("/sys/class/video4linux"), probe=None, proc_root=Path("/proc"),
                     *, camera_ports=()):
    """Identify supported RGB nodes through their USB parent and capture formats."""
    probe = probe or v4l2_formats
    ports = validate_camera_ports(camera_ports)
    root = Path(sysfs_root)
    try:
        nodes = [node for node in root.iterdir() if re.fullmatch(r"video[0-9]+", node.name)]
    except FileNotFoundError:
        return []
    owners = camera_device_owners(proc_root)
    found = []
    for node in sorted(nodes, key=lambda item: int(item.name[5:])):
        try:
            resolved = node.resolve()
            usb = next((parent for parent in resolved.parents if (parent / "idVendor").is_file()), None)
            if usb is None:
                continue
            vendor = (usb / "idVendor").read_text().strip().lower()
            product_id = (usb / "idProduct").read_text().strip().lower()
            product = (usb / "product").read_text().strip() if (usb / "product").is_file() else ""
            serial = (usb / "serial").read_text().strip() if (usb / "serial").is_file() else ""
            if (vendor, product_id) == ("8086", "0b3a") or (
                    "realsense" in product.lower() and re.search(r"435i\b", product, re.I)):
                kind, label, pixel_format = "d435i", "D435i RGB", "YUYV"
            elif (vendor, product_id) == ("0bda", "525a"):
                kind, label, pixel_format = "sxw", "Arm camera (SXW USB Camera)", "MJPG"
            else:
                continue
            device = "/dev/" + node.name
            error = None
            try:
                if pixel_format not in probe(device):
                    continue
            except (OSError, ImportError) as failure:
                if not sysfs_rgb_node(node, usb, kind):
                    continue
                error = "Cannot inspect {}: {}. Check camera usage, connection and permissions; then Refresh.".format(device, failure)
            # SDK capture can own a sibling depth interface or the USB device itself.
            related = ["/dev/" + sibling.name for sibling in nodes if usb in sibling.resolve().parents]
            devnum = ""
            try:
                devnum = (usb / "devnum").read_text().strip()
                related.append("/dev/bus/usb/{:03d}/{:03d}".format(
                    int((usb / "busnum").read_text()), int(devnum)))
            except (OSError, ValueError):
                pass
            busy = next((path for path in related if path in owners), None)
            if busy:
                error = "Camera is in use by {} ({}). Release it in that application, then Refresh.".format(owners[busy], busy)
            if serial:
                identity = (kind, "serial", serial)
            elif ports.get(usb.name) == SOURCE_KINDS[kind]:
                identity = (kind, "port", usb.name)
            else:
                # Limit an unassigned ID to this attachment and server lifetime.
                identity = (kind, _DISCOVERY_SESSION, str(usb), str(usb.stat().st_ino), devnum)
            source_id = "camera-" + hashlib.sha256("\0".join(identity).encode()).hexdigest()[:24]
            found.append({"id": source_id, "label": device + " — " + label, "device": device,
                          "backend": "v4l2", "kind": kind, "serial": serial,
                          "usb_path": str(usb), "usb_port": usb.name, "pixel_format": pixel_format,
                          "related_devices": related,
                          "available": error is None, "error": error})
        except (OSError, ImportError):
            # An inaccessible/disconnected node must not hide other supported cameras.
            continue
    counts = Counter(entry["id"] for entry in found)
    for entry in found:
        if counts[entry["id"]] > 1:
            entry["ambiguous"] = True
            entry["available"] = False
            entry["error"] = "Multiple USB nodes match this camera. Check the serial number and port."
    return found
