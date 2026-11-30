"""Run SDK, HTTP, lease and fake R5 transport together without a robot."""
import threading
import unittest

from src.arm_motion import ArmMotionGateway
from src.camera import LatestFrame
from src.control import ControlService
from src.http_server import CameraHTTPServer
from src.lite3_dev_server import DevClient
from tests.test_r5_full_control import FakeTransport


class ArmIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        self.control = ControlService(mode='hardware', environment='dist', dog_host='127.0.0.1',
                                      arm_gateway=self.gateway, dog_enabled=False)
        self.addCleanup(self.control.close)
        self.server = CameraHTTPServer(0, LatestFrame('none'), bind='127.0.0.1',
                                      control=self.control, arm_gateway=self.gateway)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)
        self.control.start()
        self.client = DevClient('http://127.0.0.1:{}'.format(self.server.server_port),
                                timeout=1, target='hardware')
        self.addCleanup(self.client.close)

    def initialize_gripper(self):
        self.client.acquire('initial-target')
        accepted = self.client.arm_action(dict(b=10, s=20, e=30, w=40, h=-16), .05)
        result = self.client.wait_arm_operation(accepted['arm']['operation']['operation_id'], timeout=3)
        self.assertEqual(result['phase'], 'commanded_unverified')
        self.client.release()

    def test_sdk_initializes_gripper_and_controls_all_axes(self):
        self.assertFalse(self.client.status()['arm']['gripper_initialized'])
        self.client.acquire('integration')
        accepted = self.client.arm_action(dict(b=150, s=-30, e=30, w=40, h=-16), .05,
                                          speed=45, acceleration=20)
        operation = self.client.wait_arm_operation(accepted['arm']['operation']['operation_id'], timeout=3)
        self.assertEqual(operation['phase'], 'commanded_unverified')
        self.assertEqual(operation['commanded_position_deg']['b'], 150)
        self.assertIsNone(operation['gripper_position_deg'])
        self.assertEqual(self.transport.targets[-1][1:], (45, 20))
        accepted = self.client.arm_jog('w', 25, 500, acceleration=30)
        operation = self.client.wait_arm_operation(accepted['arm']['operation']['operation_id'], timeout=3)
        self.assertEqual(operation['commanded_position_deg']['w'], 65)
        self.assertEqual(operation['commanded_position_deg']['h'], -16)
        self.assertEqual(self.transport.targets[-1][1:], (500, 30))
        self.assertTrue(self.client.status()['arm']['gripper_initialized'])


if __name__ == '__main__':
    unittest.main()
