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

    def test_native_platform_and_explicit_routes(self):
        # Linux and Windows delegate routing to OpenSSH. Explicit flags take
        # priority on every platform, including when a USB network is present.
        for options, expected in ((['--direct'], None), (['--jump', 'ysc@192.168.2.1'],
                                                           'ysc@192.168.2.1')):
            args = launcher.parser().parse_args(['view', 'ysc@192.168.1.103'] + options)
            with self.subTest(options=options), patch.object(
                    launcher.subprocess, 'run', side_effect=AssertionError('Unexpected route probe')):
                self.assertEqual(launcher.resolve_jump(args), expected)
        if sys.platform != 'darwin':
            args = launcher.parser().parse_args(['view', 'ysc@192.168.1.103'])
            with patch.object(launcher.subprocess, 'run', side_effect=AssertionError('Unexpected route probe')):
                self.assertIsNone(launcher.resolve_jump(args))

    def test_usb_gateway_is_not_mistaken_for_robot_wifi(self):
        replies = [ROUTES['usb_default'], GATEWAY.replace('en0', 'en7'), WIFI]
        args = launcher.parser().parse_args(['view', 'ysc@192.168.1.103'])
        with patch.object(sys, 'platform', 'darwin'), patch.object(
                launcher.subprocess, 'run', side_effect=[
                    subprocess.CompletedProcess([], 0, value) for value in replies]), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(launcher.resolve_jump(args))

    def test_missing_or_rejected_route_can_use_robot_wifi(self):
        args = launcher.parser().parse_args(['view', 'ysc@192.168.1.103'])
        for destination in ('', ROUTES['usb_default'].replace('UP,GATEWAY', 'UP,REJECT,GATEWAY')):
            with self.subTest(destination=destination), patch.object(sys, 'platform', 'darwin'), \
                    patch.object(launcher.subprocess, 'run', side_effect=[
                        subprocess.CompletedProcess([], 0, destination),
                        subprocess.CompletedProcess([], 0, GATEWAY),
                        subprocess.CompletedProcess([], 0, WIFI)]), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(launcher.resolve_jump(args), 'ysc@192.168.2.1')
