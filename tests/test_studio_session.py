"""Exercise Studio using the SDK and the actual control engine at its transport boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from apps.desktop.backend.session import Session
from lite3.sdk import ManagedClient
from lite3.sequence import Sequence
from lite3.server.control.service import ControlService
from tests.fixtures.arm import initialized_gateway
from tests.fixtures.http_connection import ControlEndpoint


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.url = 'http://127.0.0.1:8080'
        gateway, self.transport = initialized_gateway()
        self.service = ControlService(dog_enabled=False, arm_gateway=gateway)
        self.service.start()
        self.addCleanup(self.service.close)
        self.endpoint = ControlEndpoint(self.service, gateway)
        hook = patch('lite3.sdk._client.build_opener', return_value=self.endpoint)
        hook.start()
        self.addCleanup(hook.stop)
        self.studio = Session(lambda **message: None)
        self.addCleanup(self.studio.shutdown)
        self.studio.robot = ManagedClient(self.url, startup_hook=None, poll_interval=.005).__enter__()

    def test_failed_refresh_after_acquisition_releases_ownership(self):
        with patch.object(self.studio.robot, 'status', side_effect=RuntimeError('Lost status')):
            with self.assertRaisesRegex(RuntimeError, 'Lost status'):
                self.studio.handle('take_control', {})
        self.assertFalse(self.service.status()['lease_active'])
        self.assertFalse(self.studio.state()['controlling'])

    def test_quitting_viewer_preserves_program_owner(self):
        with ManagedClient(self.url, startup_hook=None, owner='script', poll_interval=.005) as program:
            with program.control() as owner:
                self.assertEqual(self.studio.robot.status().owner, 'script')
                self.studio.shutdown()
                self.assertTrue(owner.active)
                self.assertEqual(self.endpoint.bodies('control/release'), [])
                self.assertEqual(owner.arm.status().motion_enabled, True)
                self.assertEqual(owner.wait(.01).phase, 'completed')
            self.assertEqual(len(self.endpoint.bodies('control/release')), 1)

    def test_open_and_export_are_passive(self):
        data = self.studio.handle('files', dict(op='edit', data={
            'version': 1, 'steps': [{'method': 'dog.stand_up', 'args': {}}]}))
        self.assertEqual(data['steps'][0]['method'], 'dog.stand_up')
        compile(self.studio.handle('files', dict(op='preview', target=self.url)), 'sequence.py', 'exec')
        self.assertEqual(self.endpoint.bodies('control/acquire'), [])

    def test_save_preserves_the_checkpoint_and_trace(self):
        studio = self.studio
        studio.handle('take_control', {})
        studio.sequence.wait(.001)
        studio.sequence.checkpoint('Review')
        studio.sequence.wait(.001)
        checkpoint = studio.handle('files', dict(op='run'))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'sequence.json'
            with patch('apps.desktop.backend.files.RECENT', path.with_name('recent.json')):
                studio.handle('files', dict(op='save', path=str(path)))
                studio.handle('files', dict(op='save'))
        self.assertEqual(studio.state()['evidence'], checkpoint)
        studio.handle('files', dict(op='confirm'))
        self.assertEqual(studio.handle('files', dict(op='run')).phase, 'completed')

    def test_sequence_constraints_apply_only_to_that_runner(self):
        with self.studio.robot.control() as control:
            first = Sequence(constraints={'stand_up': {'elbow': 1}, 'max_speed': .05})
            first.wait(.001)
            first.dog.move_forward(speed=.1)
            runner = first.runner(control)
            self.assertEqual(runner.step().phase, 'paused')
            second = Sequence(constraints={'stand_up': {'elbow': 2}})
            second.wait(.001)
            self.assertEqual(second.execute(control).phase, 'completed')
            self.assertIn('Exceeded speed', runner.run().reason)
            self.assertEqual(control.settings.constraints, {})
