"""USB phone tethering inputs at the launcher's OS command boundary."""

import contextlib
import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from lite3.connection import tunnel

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
    def test_windows_and_linux_prefer_the_robot_gateway_when_usb_overlaps(self):
        for platform, wifi, usb in (('win32', 12, 24), ('linux', 'wlan0', 'usb0')):

            def route(device, gateway=None):
                selection = {'dev': device}
                if platform == 'win32':
                    selection['gateway'] = gateway or '0.0.0.0'
                    output = selection
                else:
                    if gateway:
                        selection['gateway'] = gateway
                    output = [selection]
                return subprocess.CompletedProcess([], 0, json.dumps(output))

            responses = [
                route(usb),
                route(wifi),  # Same host subnet on a USB network.
                route(wifi, '192.168.2.1'),
                route(wifi),  # Operating system already routes the robot.
                route(usb),
                route(usb, '192.168.1.1'),  # Direct cable with no gateway on-link.
            ]
            with (
                self.subTest(platform=platform),
                patch.object(sys, 'platform', platform),
                patch.object(tunnel.subprocess, 'run', side_effect=responses),
            ):
                self.assertEqual(tunnel.resolve_jump('ysc@192.168.1.103'), 'ysc@192.168.2.1')
                self.assertIsNone(tunnel.resolve_jump('ysc@192.168.1.103'))
                self.assertIsNone(tunnel.resolve_jump('ysc@192.168.1.103'))

    def test_usb_attach_and_remove_rechecks_the_route(self):
        # A cached choice would remain sticky after the USB link changes.
        for name, gateway, expected in (
            ('wifi', GATEWAY, None),
            ('usb_default', GATEWAY, 'ysc@192.168.2.1'),
            ('usb_overlap', GATEWAY, 'ysc@192.168.2.1'),
            ('wifi', GATEWAY, None),
            ('direct_cable', '', None),
        ):

            def run(command, **kwargs):
                if command == ['networksetup', '-listallhardwareports']:
                    return subprocess.CompletedProcess(command, 0, WIFI)
                if command == ['route', '-n', 'get', '192.168.2.1']:
                    return subprocess.CompletedProcess(command, 0 if gateway else 1, gateway)
                self.assertEqual(command, ['route', '-n', 'get', '192.168.1.103'])
                return subprocess.CompletedProcess(command, 0, ROUTES[name])

            with (
                self.subTest(link=name),
                patch.object(sys, 'platform', 'darwin'),
                patch.object(tunnel.subprocess, 'run', side_effect=run),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(tunnel.resolve_jump('ysc@192.168.1.103'), expected)


class SetupTests(unittest.IsolatedAsyncioTestCase):
    async def test_verify_both_hosts_before_first_install(self):
        import tempfile
        from pathlib import Path
        import asyncssh
        from lite3.sdk import Profile, ssh_setup

        class LocalSSH(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, username, password):
                return username == 'ysc' and password == "'"

            def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
                return dest_host == '127.0.0.1' and dest_port == target.get_port()

        def complete(process):
            process.exit(0 if process.command == 'true' else 1)

        async def start(key):
            server = await asyncssh.create_server(
                LocalSSH, '127.0.0.1', 0, server_host_keys=[key], process_factory=complete
            )
            self.addAsyncCleanup(server.wait_closed)
            self.addCleanup(server.close)
            return server

        gateway_key = asyncssh.generate_private_key('ssh-ed25519')
        target_key = asyncssh.generate_private_key('ssh-ed25519')
        target = await start(target_key)
        gateway = await start(gateway_key)
        with tempfile.TemporaryDirectory(prefix='lite3-ssh-') as directory:
            config = Path(directory) / 'ssh_config'
            hosts = Path(directory) / 'known_hosts'
            config.write_text(
                f'Host target\n Port {target.get_port()}\nHost gateway\n Port {gateway.get_port()}\n'
                f'Host *\n HostName 127.0.0.1\n UserKnownHostsFile "{hosts.as_posix()}"\n'
                ' GlobalKnownHostsFile none\n IdentityAgent none\n ConnectTimeout 3\n',
                encoding='utf-8',
            )
            with patch(
                'lite3.connection.setup.ssh_options',
                side_effect=lambda jump: ['-F', str(config)] + (['-J', jump] if jump else []),
            ):
                profile = Profile(host='target', jump='gateway')
                first = await ssh_setup(profile)
                self.assertEqual(first.fingerprint, gateway_key.get_fingerprint())
                self.assertFalse(hosts.exists())
                second = await ssh_setup(profile, approved=first)
                self.assertEqual(second.fingerprint, target_key.get_fingerprint())
                self.assertEqual(await ssh_setup(profile, approved=first), second)
                self.assertTrue((await ssh_setup(profile, approved=second)).verified)
                self.assertTrue((await ssh_setup(profile)).verified)
                with self.assertRaisesRegex(OSError, 'sign-in failed') as failure:
                    await ssh_setup(profile, password='temporary-test-value')
                self.assertNotIn('temporary-test-value', str(failure.exception))
