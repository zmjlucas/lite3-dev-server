"""Check control settings passed to the remote launcher."""
import contextlib
import io
import shlex
import unittest
from unittest.mock import patch
from lite3.tools import launcher as client
from lite3.server import main as server


class DevDeployTests(unittest.TestCase):

    def test_passive_feedback_interface_reaches_receiver_and_remote_service(self):
        for action in ('view', 'deploy'):
            args = client.parser().parse_args([action, 'robot', '--backend', 'none',
                                               '--dog-state-interface', 'eth0'])
            options = server.parse_args(client.control_options(args))
            control, arm = server.development_services(options)
            try:
                self.assertEqual(control._dog_state._interface, 'eth0')
            finally:
                control.close()
                arm.close()
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                server.parse_args(['--dog-state-interface', 'bad/name'])

    def test_camera_port_assignments_reach_both_launch_paths(self):
        for action in ('view', 'deploy'):
            args = client.parser().parse_args([action, 'robot', '--backend', 'realsense',
                                               '--camera-port', 'arm=2-9', '--camera-port', 'depth=1-2.3'])
            options = server.parse_args(client.camera_options(args))
            self.assertEqual(options.camera_port, ['arm=2-9', 'depth=1-2.3'])

    def test_arm_host_reaches_native_detached_and_installed_server(self):
        host = "ysc@192.168.1.103"
        for action in ("view", "deploy"):
            with self.subTest(action=action), contextlib.redirect_stdout(io.StringIO()):
                with patch.object(client.subprocess, "call", return_value=0) as called, \
                        patch.object(client, "run_foreground", return_value=0) as foreground:
                    self.assertEqual(client.main([action, "robot", "--backend", "none", "--direct",
                                                  "--env", "dev", "--control-mode", "hardware",
                                                  "--arm-host", host]), 0)
                command = foreground.call_args[0][0] if action == "view" else called.call_args[0][0]
                remote = shlex.split(command[-1])
                self.assertEqual(remote[-4:], ["--control-mode", "hardware", "--arm-host", host])



if __name__ == '__main__':
    unittest.main()
