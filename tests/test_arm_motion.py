"""Exercise cancellation and the R5 worker protocol with synthetic transports."""
import io
import json
import threading
import time
import unittest
from unittest import mock

from src.arm_gateway import ArmGateway
from src.arm_motion import ArmMotionGateway
from src.remote import arm_worker
from tests.test_arm_gateway import FakeProcess, STATE
from tests.test_r5_full_control import FakeTransport, finish


class MotionRaceTests(unittest.TestCase):
    def test_stop_during_in_flight_write_admits_no_further_writes(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingTransport(FakeTransport):
            def write_targets(self, targets, speed, acceleration=10):
                entered.set()
                release.wait(2)
                super().write_targets(targets, speed, acceleration)

        transport = BlockingTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        operation = gateway.action(dict(b=90, s=0, e=0, w=0, h=20), 1, time.monotonic() + 2)
        self.assertTrue(entered.wait(1))
        self.assertEqual(gateway.stop()['phase'], 'stopping')
        release.set()
        result = finish(gateway, operation)
        self.assertEqual(result['phase'], 'cancelled')
        self.assertEqual(result['hold_status'], 'unavailable')
        self.assertFalse(result['stop_verified'])
        self.assertEqual(len(transport.targets), 1)

    def test_lease_expiry_before_admission_prevents_target_submission(self):
        transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=transport)
        self.addCleanup(gateway.close)
        entered, release = threading.Event(), threading.Event()
        real_write = gateway._write
        def pending(*args):
            entered.set()
            release.wait(2)
            return real_write(*args)
        with mock.patch.object(gateway, '_write', side_effect=pending):
            operation = gateway.action(dict(b=0, s=0, e=0, w=0, h=20), .05, time.monotonic() + .05)
            self.assertTrue(entered.wait(1))
            time.sleep(.06)
            release.set()
            result = finish(gateway, operation)
        self.assertEqual((result['phase'], result['reason']), ('cancelled', 'lease_expired'))
        self.assertEqual(transport.targets, [])


class WorkerProtocolTests(unittest.TestCase):
    def test_worker_accepts_only_complete_validated_target_commands(self):
        targets = dict(b=10, s=20, e=30, w=40, h=50)
        requests = [
            {'id': 1, 'action': 'write_targets', 'targets': targets, 'speed': 25, 'acceleration': 12},
            {'id': 2, 'action': 'write_targets', 'targets': {'b': 1}, 'speed': 25, 'acceleration': 12},
            {'id': 3, 'action': 'send', 'T': 122},
        ]
        incoming = io.BytesIO(b''.join((json.dumps(row) + '\n').encode() for row in requests))
        outgoing = io.BytesIO()
        fake = mock.Mock()
        fake.write_targets.side_effect = lambda target, speed, acceleration: arm_worker.motion_targets(target, speed, acceleration)
        with mock.patch.object(arm_worker, 'SerialSession', return_value=fake):
            arm_worker.serve('/dev/testR5', incoming, outgoing)
        replies = [json.loads(line) for line in outgoing.getvalue().splitlines()]
        self.assertEqual([item['ok'] for item in replies], [True, False, False])
        fake.write_targets.assert_any_call(targets, 25, 12)

    def test_ssh_gateway_serializes_a_full_target_request(self):
        processes = []
        def responder(request):
            if request['action'] == 'read_state':
                return {'id': request['id'], 'ok': True, 'state': STATE}
            return {'id': request['id'], 'ok': True}
        def create(*args, **kwargs):
            process = FakeProcess(responder)
            processes.append(process)
            return process
        gateway = ArmGateway('/dev/testR5', host='robot')
        try:
            with mock.patch('src.arm_gateway.subprocess.Popen', side_effect=create):
                gateway.read_state()
                targets = dict(b=10, s=20, e=30, w=40, h=50)
                gateway.write_targets(targets, 25)
            self.assertEqual(processes[0].requests[-1]['targets'], targets)
            self.assertEqual(processes[0].requests[-1]['action'], 'write_targets')
        finally:
            gateway.close()
            for process in processes:
                process.terminate()
                process.wait(1)
                process.stdout.close()


if __name__ == '__main__':
    unittest.main()
