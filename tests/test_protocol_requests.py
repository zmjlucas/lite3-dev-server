"""Request serialization contracts for the SDK."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from lite3.protocol.requests import request_body


class ProtocolRequestTests(unittest.TestCase):
    def test_arm_motion_requests_carry_the_completion_frequency(self):
        action = {'lease': 'owned', 'seq': 1, 'targets': {'b': 0}, 'completion_frequency': 10}
        jog = {'lease': 'owned', 'seq': 2, 'joint': 'b', 'delta': 1, 'speed': 1,
               'completion_frequency': 5}
        for route, body in (('arm/action', action), ('arm/jog', jog)):
            with self.subTest(route=route):
                try:
                    result = request_body(route, body)
                except ValueError as error:
                    self.fail('A completion rate must be accepted: {}'.format(error))
                self.assertEqual(result['completion_frequency'], body['completion_frequency'])

    def test_request_records_enforce_route_shapes_and_body_presence(self):
        encode = request_body
        self.assertIsNone(encode('status', None))
        try:
            camera_get = encode('camera/sources', None)
        except ValueError as error:
            self.fail('camera GET must have a request definition: {}'.format(error))
        self.assertIsNone(camera_get)
        with self.assertRaises(ValueError):
            encode('camera/sources', {})
        self.assertEqual(encode('control/estop', {}), {})
        self.assertEqual(encode('arm/observe', {}), {})
        self.assertEqual(encode('camera/source', {'id': 'front'}), {'id': 'front'})
        self.assertEqual(encode('camera/frame/read', {'kind': 'arm', 'timeout': 1}),
                         {'kind': 'arm', 'timeout': 1})
        with self.assertRaises(ValueError):
            encode('camera/frame/read', {'kind': 'arm', 'source_id': 'arm', 'timeout': 1})
        with self.assertRaises(ValueError):
            encode('camera/frame/read', {'timeout': 1})
        self.assertEqual(encode('dog/action', {'lease': 'owned', 'seq': 2, 'name': 'forward',
                                               'duration': 1.0}),
                         {'lease': 'owned', 'seq': 2, 'name': 'forward', 'duration': 1.0})
        self.assertEqual(encode('dog/action', {'lease': 'owned', 'seq': 3, 'name': 'turn_left',
                                               'speed': .2, 'duration': 1.0})['speed'], .2)
        self.assertEqual(encode('dog/action', {'lease': 'owned', 'seq': 4, 'name': 'forward',
                                               'speed': .75, 'duration': 1.0})['speed'], .75)
        with self.assertRaises(ValueError):
            encode('control/heartbeat', {'lease': 'owned', 'seq': 4})
        with self.assertRaises(ValueError):
            encode('control/estop', None)

