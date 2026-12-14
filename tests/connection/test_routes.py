"""USB phone tethering inputs at the launcher's OS command boundary."""
import contextlib
import io
import subprocess
import sys
import unittest
from unittest.mock import patch

from lite3.tools import launcher

WIFI = "Hardware Port: Wi-Fi\nDevice: en0\n\nHardware Port: iPhone USB\nDevice: en7\n"
GATEWAY = """route to: 192.168.2.1
destination: 192.168.2.0
interface: en0
flags: <UP,DONE,CLONING,STATIC>
"""
ROUTES = {
    'wifi': """route to: 192.168.1.103
destination: 192.168.1.0
gateway: 192.168.2.1
interface: en0
flags: <UP,GATEWAY,DONE,STATIC>
""",
    'usb_default': """route to: 192.168.1.103
destination: default
gateway: 172.20.10.1
interface: en7
flags: <UP,GATEWAY,DONE,STATIC>
""",
    'usb_overlap': """route to: 192.168.1.103
destination: 192.168.1.0
interface: en7
flags: <UP,DONE,CLONING,STATIC>
""",
    'direct_cable': """route to: 192.168.1.103
destination: 192.168.1.0
interface: en4
flags: <UP,DONE,CLONING,STATIC>
""",
}


class RouteTests(unittest.TestCase):
    def test_usb_attach_and_remove_rechecks_the_route(self):
        # A cached choice would remain sticky after the USB link changes.
        args = launcher.parser().parse_args(['view', 'ysc@192.168.1.103', '--existing-only'])
        for name, gateway, expected in (
                ('wifi', GATEWAY, None),
                ('usb_default', GATEWAY, 'ysc@192.168.2.1'),
                ('usb_overlap', GATEWAY, 'ysc@192.168.2.1'),
                ('wifi', GATEWAY, None),
                ('direct_cable', '', None)):
            def run(command, **kwargs):
                if command == ['networksetup', '-listallhardwareports']:
                    return subprocess.CompletedProcess(command, 0, WIFI)
                if command == ['route', '-n', 'get', '192.168.2.1']:
                    return subprocess.CompletedProcess(command, 0 if gateway else 1, gateway)
                self.assertEqual(command, ['route', '-n', 'get', '192.168.1.103'])
                return subprocess.CompletedProcess(command, 0, ROUTES[name])

            with self.subTest(link=name), patch.object(sys, 'platform', 'darwin'), \
                    patch.object(launcher.subprocess, 'run', side_effect=run), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(launcher.resolve_jump(args), expected)
