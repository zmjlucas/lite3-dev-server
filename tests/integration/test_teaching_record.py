"""Record real SDK results and retain missing evidence across archive moves."""
import asyncio
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from lite3.sdk import ControlBusyError, Deg, Recording, Robot, WaitCancelled
from tests.fixtures.recordings import teaching_archive
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import FakeTransport
from tests.fixtures.http_connection import ControlEndpoint


class TeachingRecordTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    async def test_failed_verification_archives_actual_writes_media_and_dependency(self):
        archive, endpoint = await teaching_archive(self.folder)
        self.assertEqual(len(endpoint.bodies('arm/action')), 1)
        with ZipFile(archive) as saved:
            self.assertEqual(saved.read('steps/0001/depth.z16'), b'\xe8\x03')
            self.assertEqual(saved.read('steps/0001/wide_angle.jpg'), b'jpeg')
        reader = await Recording.open(archive)
        self.assertEqual(reader.bookmarks[-1]['label'], 'Check the elbow')
        self.assertIn('observation', [event['type'] for event in reader.events])
        self.assertEqual(reader.provenance, 'observations and local commands')
        first = reader.steps[0]
        operation = first['result']['operation']
        self.assertEqual(operation['writes'], 1)
        self.assertEqual(operation['target_position_deg']['elbow'], 45)
        self.assertEqual(operation['observed_position_deg']['elbow'], 30)
        self.assertEqual(first['result']['phase'], 'failed')
        sample = await reader.at(reader.end_ns)
        self.assertIn('arm', sample.gaps)
        self.assertEqual(sample.frames['depth'].depth.distance_m(0, 0), 1.)
        self.assertTrue(reader.review([1], relative=True).warnings)
        absolute = reader.review([1])
        self.assertEqual(absolute.sequence.steps[0].method, 'arm.move_to')
        self.assertEqual(absolute.sequence.steps[0].args['elbow'], Deg(31))

    async def test_cancelled_wait_and_settled_outcome_share_one_command(self):
        self.transport = FakeTransport()
        gateway = ArmMotionGateway('/dev/testR5', transport=self.transport)
        service = ControlService(dog_enabled=False, arm_gateway=gateway)
        self.addCleanup(service.close)
        self.endpoint = ControlEndpoint(service, gateway)
        patched = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        patched.start()
        self.addCleanup(patched.stop)
        self.url = 'http://127.0.0.1:8080'

        self.transport.read_release = threading.Event()
        async with Robot(self.url, poll_interval=.001) as robot:
            async with robot.record('pending', mode='events', directory=self.folder) as recorder:
                async with robot.control() as owner:
                    task = asyncio.create_task(owner.arm.move_to(elbow=Deg(45)))
                    try:
                        self.assertTrue(await asyncio.get_running_loop().run_in_executor(
                            None, self.transport.read_entered.wait, .5))
                        owner.cancel_wait()
                        with self.assertRaises(WaitCancelled):
                            await task
                        with self.assertRaises(ControlBusyError):
                            await owner.arm.jog(elbow=Deg(1))
                    finally:
                        self.transport.read_release.set()
                    completed = await owner.pending_result()
            reopened = await Recording.open(recorder.path)
            self.assertIn('cancel_wait', [event['type'] for event in reopened.events])
            self.assertEqual(len(reopened.steps), 1)
            self.assertEqual(reopened.steps[0]['result']['action_id'], completed.action_id)
            self.assertEqual(len(self.endpoint.bodies('arm/action')), 1)
