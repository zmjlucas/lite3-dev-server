"""R5 serial feedback through the gateway and public SDK."""
import io
import json
import math
import unittest
from unittest.mock import patch

from lite3.sdk import DevClient
from lite3.server.arm.gateway import ArmGateway
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from tests.test_continuous_managed import ControlEndpoint


class ArmPublicFeedbackTests(unittest.TestCase):
    def test_raw_shoulder_sign_reaches_live_and_cached_sdk_feedback(self):
        class SerialPort:
            shoulder = 0.0

            def reset_input_buffer(self):
                frame = {'T': 1051, 'b': math.pi / 6, 's': self.shoulder,
                         'e': 0, 'w': 0, 't': 0}
                self.input = io.BytesIO(json.dumps(frame).encode() + b'\n')

            def write(self, data):
                return len(data)

            def read(self, count):
                return self.input.read(count)

            def close(self):
                pass

        port = SerialPort()
        session = SerialSession('/dev/testR5')
        session._port = port
        self.addCleanup(session.close)
        transport = ArmGateway('/dev/testR5')
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(ControlApplication(control, gateway))

        def exchange(deadline):
            reply = {'id': transport._request_id, 'ok': True, 'state': session.read_state()}
            return transport._validate_reply(reply)

        with patch.object(transport, '_start'), patch.object(transport, '_exchange', side_effect=exchange), \
                patch('lite3.sdk._client.build_opener', return_value=endpoint):
            with DevClient('http://127.0.0.1:8080') as client:
                for raw_shoulder, expected in ((-math.pi / 4, 45), (math.pi / 6, -30)):
                    with self.subTest(raw_shoulder=raw_shoulder):
                        port.shoulder = raw_shoulder
                        state = client.arm_state()
                        cached = client.status().arm.cached_feedback
                        self.assertTrue(state.observed)
                        self.assertIsNotNone(cached)
                        self.assertAlmostEqual(state.position_deg.shoulder, expected)
                        self.assertAlmostEqual(cached.position_deg.shoulder, expected)
                        self.assertAlmostEqual(state.position_deg.base, 30)
                        self.assertAlmostEqual(cached.position_deg.base, 30)


if __name__ == '__main__':
    unittest.main()
