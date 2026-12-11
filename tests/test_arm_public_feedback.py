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
from tests.test_r5_full_control import FakeTransport


class ArmPublicFeedbackTests(unittest.TestCase):
    def test_raw_shoulder_sign_reaches_live_and_cached_sdk_feedback(self):
        class SerialPort:
            shoulder = 0.0
            move = 0

            def reset_input_buffer(self):
                frame = {'T': 1051, 'b': math.pi / 6, 's': self.shoulder,
                         'e': 0, 'w': 0, 't': 0, 'move': self.move}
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
                for raw_shoulder, expected, move in ((-math.pi / 4, 45, 1), (math.pi / 6, -30, 0)):
                    with self.subTest(raw_shoulder=raw_shoulder):
                        port.shoulder = raw_shoulder
                        port.move = move
                        state = client.arm_state()
                        cached = client.status().arm.cached_feedback
                        self.assertTrue(state.observed)
                        self.assertIsNotNone(cached)
                        self.assertTrue(hasattr(state, 'moving'), 'live feedback must expose movement')
                        self.assertTrue(hasattr(cached, 'moving'), 'cached feedback must expose movement')
                        self.assertIs(state.moving, bool(move))
                        self.assertIs(cached.moving, bool(move))
                        self.assertAlmostEqual(state.position_deg.shoulder, expected)
                        self.assertAlmostEqual(cached.position_deg.shoulder, expected)
                        self.assertAlmostEqual(state.position_deg.base, 30)
                        self.assertAlmostEqual(cached.position_deg.base, 30)

    def test_explicit_and_readonly_reads_warn_once_and_preserve_the_position(self):
        sample = FakeTransport()
        sample.position['e'] = 97.25
        raw = ArmGateway('/dev/testR5')
        self.addCleanup(raw.close)
        with patch.object(raw, '_start'), patch.object(raw, '_exchange', side_effect=lambda _: sample.read_state()):
            for mode, transport in (('readonly', raw), ('hardware', raw), ('hardware', sample)):
                with self.subTest(mode=mode, transport=type(transport).__name__):
                    gateway = ArmMotionGateway('/dev/testR5', transport=transport) if mode == 'hardware' else raw
                    service = ControlService(mode=mode, dog_enabled=False,
                                             arm_gateway=gateway if mode == 'hardware' else None)
                    self.addCleanup(service.close)
                    app = ControlApplication(service, gateway)
                    with self.assertLogs('lite3.server.arm', level='WARNING') as log:
                        state = app.dispatch('arm/state', {})
                    self.assertEqual(len(log.records), 1)
                    self.assertRegex(log.records[0].getMessage(), r'joint e .*97\.25')
                    self.assertEqual(state['position_deg']['e'], 97.25)
                    self.assertTrue(state['observed'])

    def test_invalid_or_missing_move_faults_the_serial_session(self):
        class SerialPort:
            def __init__(self, frame):
                self.frame = frame

            def reset_input_buffer(self):
                self.input = io.BytesIO(json.dumps(self.frame).encode() + b'\n')

            def write(self, data):
                return len(data)

            def read(self, count):
                return self.input.read(count)

            def close(self):
                pass

        for value in (None, 2, True):
            with self.subTest(move=value):
                frame = {'T': 1051, 'b': 0, 's': 0, 'e': 0, 'w': 0, 't': 0}
                if value is not None:
                    frame['move'] = value
                session = SerialSession('/dev/testR5')
                session._port = SerialPort(frame)
                with self.assertRaises(ValueError):
                    session.read_state()
                self.assertFalse(session.connected)
                with self.assertRaisesRegex(RuntimeError, 'reconnect'):
                    session.read_state()


if __name__ == '__main__':
    unittest.main()
