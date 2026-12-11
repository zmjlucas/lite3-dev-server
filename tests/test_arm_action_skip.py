"""Absolute arm actions check fresh feedback before writing targets."""
import asyncio
import copy
import io
import json
import math
import threading
import time
import unittest
from unittest.mock import patch

import lite3.sdk as sdk
from lite3.sdk import _records
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.arm.worker import SerialSession
from lite3.server.control.application import ControlApplication
from lite3.server.control.service import ControlService
from tests.test_continuous_managed import ControlEndpoint
from tests.test_r5_full_control import FakeTransport, finish


class SerialPort:
    def __init__(self, position):
        self.position = dict(position)
        self.commands = []

    def reset_input_buffer(self):
        values = {joint: math.radians(-value if joint == 's' else value)
                  for joint, value in self.position.items()}
        values['t'] = values.pop('h')
        self.data = io.BytesIO((json.dumps(dict(values, T=1051, move=0)) + '\n').encode())

    def write(self, data):
        command = json.loads(data)
        self.commands.append(command)
        if command['T'] == 122:
            self.position = {joint: command[joint] for joint in 'bsewh'}
        return len(data)

    def read(self, count):
        return self.data.read(count)

    def close(self):
        pass


class ArmActionSkipTests(unittest.TestCase):
    def test_initial_action_skips_serial_write_at_tolerance_boundary(self):
        port = SerialPort(dict(b=0, s=0, e=0, w=0, h=-40))
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = ArmMotionGateway('/dev/testR5', transport=session)
        self.addCleanup(gateway.close)
        action = gateway.action(dict(b=0, s=0, e=0, w=0, h=-45), time.monotonic() + 2)
        result = finish(gateway, action)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual([command['T'] for command in port.commands], [105])
        self.assertEqual(result['writes'], 0)
        self.assertIsNone(result['commanded_position_deg'])
        self.assertEqual(result['hold_status'], 'not_needed')
        self.assertEqual(result['observed_position_deg']['h'], -40)
        self.assertEqual(_records.arm_operation(result)['phase'], 'completed')
        for field, value in (('observed_moving', True), ('writes', 1),
                             ('commanded_position_deg', dict.fromkeys('bsewh', 0.))):
            invalid = copy.deepcopy(result)
            invalid[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                _records.arm_operation(invalid)
        partial = gateway.action({'h': -44}, time.monotonic() + 2)
        self.assertEqual(finish(gateway, partial)['writes'], 0)

    def test_outside_tolerance_queries_before_sending_target(self):
        port = SerialPort(dict(b=0, s=0, e=0, w=0, h=-39))
        session = SerialSession('/dev/testR5')
        session._port = port
        gateway = ArmMotionGateway('/dev/testR5', transport=session)
        self.addCleanup(gateway.close)
        action = gateway.action(dict(b=0, s=0, e=0, w=0, h=-45), time.monotonic() + 2)
        result = finish(gateway, action)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual([command['T'] for command in port.commands], [105, 122, 105])
        self.assertEqual(port.commands[1]['h'], -45)

    def test_partial_skip_checks_requested_joints_and_keeps_saved_targets(self):
        transport = FakeTransport()
        transport.position = dict.fromkeys('bsewh', 0.)
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        initial = gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
        self.assertEqual(finish(gateway, initial)['phase'], 'completed')
        transport.position.update(e=30, h=-10)
        skipped = gateway.action({'h': -9}, time.monotonic() + 2, tolerance=1)
        self.assertEqual(finish(gateway, skipped)['writes'], 0)
        self.assertEqual(transport.targets, [])
        action = gateway.action({'h': -20}, time.monotonic() + 2, tolerance=1)
        self.assertEqual(finish(gateway, action)['phase'], 'completed')
        self.assertEqual(transport.targets[-1][0], dict(b=0, s=0, e=0, w=0, h=-20))

    def test_at_target_moving_feedback_waits_without_sending(self):
        entered, release = threading.Event(), threading.Event()

        class MovingTransport(FakeTransport):
            def read_state(self):
                if not entered.is_set():
                    entered.set()
                    return dict(super().read_state(), moving=True)
                release.wait(1)
                return super().read_state()

        transport = MovingTransport()
        transport.position = dict.fromkeys('bsewh', 0.)
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        self.addCleanup(release.set)
        action = gateway.action(dict.fromkeys('bsewh', 0.), time.monotonic() + 2)
        self.assertTrue(entered.wait(.5))
        self.assertEqual(transport.targets, [])
        release.set()
        result = finish(gateway, action)
        self.assertEqual(result['phase'], 'completed')
        self.assertEqual(result['writes'], 0)

    def test_managed_clients_report_a_skipped_action(self):
        transport = FakeTransport()
        transport.position = dict.fromkeys('bsewh', 0.)
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        control = ControlService(environment='dev', dog_enabled=False, arm_gateway=gateway)
        control.start()
        self.addCleanup(control.close)
        endpoint = ControlEndpoint(ControlApplication(control, gateway))
        targets = sdk.ArmTargets(base=sdk.Deg(0), shoulder=sdk.Deg(0), elbow=sdk.Deg(0),
                                 wrist=sdk.Deg(0), hand=sdk.Deg(0))
        stream = io.StringIO()
        async def run_async():
            async with sdk.AsyncManagedClient('http://127.0.0.1:8080', poll_interval=.001,
                                               startup_hook=None) as client:
                return await client.run(sdk.ArmAction(targets), timeout=2)

        with patch('lite3.sdk._client.build_opener', return_value=endpoint), patch('sys.stderr', stream):
            with sdk.ManagedClient('http://127.0.0.1:8080', poll_interval=.001, startup_hook=None) as client:
                result = client.run(sdk.ArmAction(targets), timeout=2)
            async_result = asyncio.run(run_async())
            with sdk.DevClient('http://127.0.0.1:8080') as client:
                client.acquire()
                status = client.arm_action(targets)
                direct_result = client.wait_arm_operation(status.arm.operation.operation_id,
                                                          timeout=2, poll_interval=.001)
            self.assertTrue(sdk.flush_logging())
        self.assertEqual(result.phase, 'completed', result)
        self.assertEqual(async_result.phase, 'completed', async_result)
        self.assertEqual(result.operation.writes, 0)
        self.assertEqual(async_result.operation.writes, 0)
        self.assertEqual(direct_result.writes, 0)
        self.assertEqual(transport.targets, [])
        self.assertEqual(stream.getvalue().lower().count('skipped'), 3)


if __name__ == '__main__':
    unittest.main()
