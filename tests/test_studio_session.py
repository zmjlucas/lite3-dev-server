"""Exercise Studio using the SDK and the actual control engine at its transport boundary."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import math
import threading
import unittest
from unittest.mock import patch
from apps.desktop.backend.session import Session
from lite3.sdk import Deg, ManagedClient
from lite3.sequence import Sequence
from lite3.server.arm.worker import FeedbackUnavailable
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

    def test_tolerance_recovery_keeps_control_and_sends_only_new_joints(self):
        studio = self.studio
        studio.handle('take_control', {'strict': True})
        write = self.transport.write_targets

        def miss(*args):
            write(*args)
            self.transport.position['s'] = -87.54

        with patch.object(self.transport, 'write_targets', side_effect=miss):
            failed = studio.handle('execute', dict(method='arm.move_to', args={'shoulder': -80}))
        state = studio.state()
        self.assertTrue(state['controlling'])
        item = state['armHistory'][0]
        self.assertEqual(item['id'], failed.action_id)
        self.assertEqual(item['phase'], 'failed')
        self.assertEqual(item['code'], 'target_outside_tolerance')
        self.assertEqual(item['target']['shoulder'], -80)
        self.assertEqual(item['measured']['shoulder'], -87.54)
        self.assertEqual(item['tolerance'], 5)
        request = dict(method='arm.move_to', args={'hand': 15, 'tolerance': 8})
        for _ in range(2):
            self.assertEqual(studio.handle('execute', request), {'confirmation': item})
        self.assertEqual(len(self.transport.targets), 1)
        result = studio.handle('execute', dict(request, confirmed=item['id']))
        self.assertEqual(result.phase, 'completed')
        self.assertEqual(result.operation.target_position_deg.shoulder, -87.54)
        body = self.endpoint.bodies('arm/action')[-1]
        self.assertEqual(body['targets'], {'h': 15})
        self.assertEqual(body['tolerance'], 8)
        self.assertEqual(studio.handle('execute', request).phase, 'completed')
        self.assertEqual(len(self.transport.targets), 2)
        self.assertEqual(studio.state()['armHistory'][2], item)
        self.assertEqual(len(self.endpoint.bodies('control/acquire')), 1)

    def test_retake_control_and_check_a_new_owners_result(self):
        studio = self.studio
        studio.handle('take_control', {'strict': False})
        with patch.object(self.transport, 'read_state', return_value=self.transport.read_state()):
            failed = studio.handle('execute', dict(method='arm.move_to', args={'hand': 15}))
        studio.handle('release', {})
        next_move = dict(method='arm.move_to', args={'base': 10})
        with self.assertRaisesRegex(RuntimeError, 'Take control'):
            studio.handle('execute', next_move)
        studio.handle('take_control', {})
        self.assertEqual(studio.handle('execute', next_move)['confirmation']['id'], failed.action_id)
        studio.handle('release', {})
        with ManagedClient(self.url, startup_hook=None, owner='other', poll_interval=.005) as other:
            with other.control(strict=False) as control:
                with patch.object(self.transport, 'read_state', return_value=self.transport.read_state()):
                    external = control.arm.move_to(elbow=Deg(32))
        studio.handle('take_control', {})
        review = studio.handle('execute', dict(next_move, confirmed=failed.action_id))
        self.assertEqual(review['confirmation']['id'], external.action_id)
        self.assertEqual(len(self.transport.targets), 2)
        sent = studio.handle('execute', dict(next_move, confirmed=external.action_id))
        self.assertEqual(sent.phase, 'completed')
        self.assertEqual(len(self.transport.targets), 3)

    def test_jog_can_get_its_own_reading_and_a_failed_jog_needs_review(self):
        studio = self.studio
        studio.handle('take_control', {})
        self.assertIsNone(studio.status['arm']['cached_feedback'])
        proposal = studio.handle('preview', {'text': 'jog h+60'})
        self.assertIsNone(proposal.blocked)
        self.assertEqual(proposal.args, {'hand': 60})
        missed = studio.handle('execute', dict(method=proposal.method, args=proposal.args))
        self.assertEqual(missed.phase, 'failed')
        self.assertFalse(self.transport.targets)
        request = dict(method='arm.jog', args={'hand': 1, 'speed': 90, 'acceleration': 900})
        review = studio.handle('execute', request)
        self.assertEqual(review['confirmation']['id'], missed.action_id)
        done = studio.handle('execute', dict(request, confirmed=missed.action_id))
        self.assertEqual(done.phase, 'completed')
        self.assertEqual(done.operation.target_position_deg.hand, 1)
        self.assertEqual(self.endpoint.bodies('arm/state'), [])
        studio.status['arm']['cached_feedback'] = dict(fresh=True, position_deg={'elbow': 80.})
        preview = studio.handle('preview', {'text': 'jog e+15'})
        self.assertTrue(preview.blocked)
        self.assertEqual(preview.target, {'elbow': 95.})

    def test_imported_or_new_arm_steps_get_reviewed_defaults_in_their_own_units(self):
        studio = self.studio
        defaults = dict(tolerance=7, timeout=11, speed=18, jogSpeed=3, acceleration=27, interpolation='quintic')
        data = {'version': 1, 'steps': [
            {'method': 'arm.move_to', 'args': {'hand': {'value': 14, 'unit': 'deg'},
                                               'tolerance': {'value': 1, 'unit': 'deg'}, 'timeout': 2}},
            {'method': 'arm.jog', 'args': {'elbow': {'value': 2, 'unit': 'deg'}}},
            {'method': 'wait', 'args': {'seconds': 1}}]}
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'moves.json'
            path.write_text(json.dumps(data))
            with patch('apps.desktop.backend.files.RECENT', path.with_name('recent.json')):
                doc = studio.handle('files', dict(op='open', path=str(path), arm_defaults=defaults))
                self.assertTrue(studio.modified)
                self.assertEqual(json.loads(path.read_text()), data)
                move, jog, wait = doc['steps']
                self.assertEqual(move['args']['tolerance']['value'], 1)
                self.assertEqual(move['args']['timeout'], 2)
                self.assertEqual(move['args']['speed']['value'], 18)
                self.assertEqual(move['args']['interpolation'], 'quintic')
                self.assertEqual(jog['args']['speed']['value'], 3)
                self.assertEqual(jog['args']['tolerance']['value'], 7)
                self.assertEqual(wait, data['steps'][2])
                doc['poses']['home'] = {'elbow': {'unit': 'rad', 'value': 0}}
                doc['steps'].append({'method': 'arm.move_to', 'pose': 'home', 'args': {}})
                changed = dict(defaults, speed=90, interpolation='default')
                studio.handle('files', dict(op='edit', data=doc, arm_defaults=changed))
                studio.handle('files', dict(op='save'))
                exported = studio.handle('files', dict(op='preview', target=self.url))
                namespace = {'__name__': 'test'}
                exec(compile(exported, 'sequence.py', 'exec'), namespace)
                sequence = namespace['build']()
                self.assertEqual(sequence.to_dict(), Sequence.load(path).to_dict())
                self.assertEqual(sequence.steps[0].args['speed'], Deg(18))
                self.assertAlmostEqual(sequence.steps[-1].args['speed'].value, math.pi / 2)
                self.assertEqual(sequence.steps[-1].args['timeout'], 11)

    def test_unverified_command_requires_review_and_estop_revokes_control(self):
        studio = self.studio
        studio.handle('take_control', {'strict': False})
        with patch.object(self.transport, 'read_state', side_effect=FeedbackUnavailable()):
            result = studio.handle('execute', dict(method='arm.move_to', args={
                'base': 10, 'shoulder': 20, 'elbow': 30, 'wrist': 40, 'hand': 6, 'timeout': .01}))
        self.assertEqual(result.phase, 'commanded_unverified')
        request = dict(method='arm.move_to', args={'hand': 12})
        review = studio.handle('execute', request)
        self.assertEqual(review['confirmation']['phase'], 'commanded_unverified')
        studio.handle('estop', {})
        with self.assertRaisesRegex(RuntimeError, 'Take control'):
            studio.handle('execute', dict(request, confirmed=result.action_id))
        self.assertTrue(studio.status['estop'])
        self.assertEqual(len(self.transport.targets), 1)

    def test_pending_strict_failure_can_be_checked_then_confirmed(self):
        studio = self.studio
        studio.handle('take_control', {})
        self.transport.read_entered.clear()
        self.transport.read_release = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                running = pool.submit(studio.handle, 'execute', dict(method='arm.jog', args={'hand': 60}))
                self.assertTrue(self.transport.read_entered.wait(.5))
                studio.handle('cancel_wait', {})
                self.assertEqual(running.result(timeout=.5)['phase'], 'pending')
                self.assertTrue(studio.state()['pendingArm'])
            finally:
                self.transport.read_release.set()
        result = studio.handle('pending_result', {})
        self.assertEqual(result.phase, 'failed')
        self.assertFalse(studio.state()['pendingArm'])
        request = dict(method='arm.move_to', args={'hand': 11})
        self.assertEqual(studio.handle('execute', request)['confirmation']['id'], result.action_id)
        self.assertEqual(studio.handle('execute', dict(request, confirmed=result.action_id)).phase, 'completed')

    def test_sync_refreshes_the_cache_and_preserves_the_failed_result(self):
        studio = self.studio
        studio.handle('take_control', {})
        with patch.object(self.transport, 'read_state', return_value=self.transport.read_state()):
            result = studio.handle('execute', dict(method='arm.move_to', args={'hand': 10}))
        studio.handle('release', {})
        with self.assertRaisesRegex(ValueError, 'fresh measured position'):
            studio.handle('sync', {})
        status = self.transport.status()
        sample = dict(position_deg=self.transport.position, moving=False, sample_monotonic=1.,
                      source='local_serial', age_s=.1, fresh=True, observed=True)
        with patch.object(self.transport, 'status', return_value=dict(status, cached_feedback=sample)):
            studio.handle('sample', {})
            self.assertEqual(studio.handle('sync', {})['hand'], 10)
        self.assertEqual(studio.arm_history[0]['measured']['hand'], 0)
        self.assertEqual(studio.arm_history[0]['id'], result.action_id)
        self.assertEqual(len(self.transport.targets), 1)
