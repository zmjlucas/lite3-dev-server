"""Read a real indexed MCAP file and review velocity evidence."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from mcap.reader import make_reader

from lite3.recording import Recording, review_steps
from lite3.sdk import CameraFrame, DepthFrame, ManagedClient
from lite3.server.control.service import ControlService
from tests.fixtures.http_connection import ControlEndpoint


class RecordingTimelineTests(unittest.TestCase):
    def test_indexed_timeline_preserves_missing_depth_and_bookmarks_offline(self):
        service = ControlService(dog_enabled=False)
        self.addCleanup(service.close)
        endpoint = ControlEndpoint(service)
        first = threading.Event()
        missing = threading.Event()
        sequence = 0

        def frame(kind, **kwargs):
            nonlocal sequence
            sequence += 1
            if sequence > 1:
                missing.set()
                raise RuntimeError('Depth source disconnected')
            first.set()
            return CameraFrame(b'jpeg', kind, 'camera-id', DepthFrame(b'\x10\x00', 1, 1, .001),
                               sequence, .01, .5, 100., 101., time.time_ns())

        with tempfile.TemporaryDirectory() as directory:
            with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                 ManagedClient('http://127.0.0.1:8080', startup_hook=None) as robot, \
                 patch.object(robot._engine, 'get_camera_frame', side_effect=frame):
                with robot.record('capture', mode='continuous', directory=directory,
                                  cameras=('depth',), fps=30, observations=True) as recorder:
                    self.assertTrue(first.wait(.5))
                    recorder.bookmark('Check depth')
                    self.assertTrue(missing.wait(.5))
                    self.assertGreater(recorder.estimated_bytes_per_minute, 0)
            self.assertEqual(recorder.size_bytes, recorder.path.stat().st_size)
            with recorder.path.open('rb') as file:
                mcap = make_reader(file, validate_crcs=True)
                self.assertTrue(mcap.get_summary().chunk_indexes)
                samples = {schema.name: message.log_time for schema, _, message in mcap.iter_messages()}
                self.assertIn('foxglove.CompressedImage', samples)
                stamp = samples['foxglove.RawImage']
            with patch('lite3.sdk._client.build_opener') as transport:
                source = Recording.open(Path(recorder.path))
                sample = source.at(stamp)
                self.assertEqual(sample.frames['depth'].source_id, 'camera-id')
                self.assertEqual(sample.frames['depth'].depth.data, b'\x10\x00')
                self.assertEqual(sample.frames['depth'].device_timestamp_ms, 101.)
                self.assertEqual(sample.provenance, 'observations')
                end = source.at(source.end_ns)
                self.assertIn('depth', end.gaps)
                self.assertNotIn('depth', end.frames)
                self.assertIsNotNone(end.status)
                self.assertEqual(source.bookmarks[0]['label'], 'Check depth')
                from apps.desktop.backend.session import Session
                emitted = []
                session = Session(lambda **message: emitted.append(message))
                info = session.handle('recording', dict(op='open', path=recorder.path))
                self.assertTrue(session.state()['reviewing'])
                self.assertEqual(info['provenance'], 'observations')
                session.handle('recording', dict(op='seek', seconds=(stamp - source.start_ns) / 1e9))
                self.assertEqual(session.frames.latest['depth'].image, b'jpeg')
                session.handle('subscribe', dict(token='detached', kind='depth'))
                self.assertEqual(emitted[-1]['media'], 'depth')
                session.handle('recording', dict(op='seek', seconds=info['duration']))
                self.assertNotIn('depth', session.frames.latest)
                self.assertIsNotNone(session.state()['status'])
                session.handle('recording', dict(op='close'))
                self.assertFalse(session.state()['reviewing'])
                self.assertIsNone(session.state()['status'])
                transport.assert_not_called()
        self.assertEqual(endpoint.bodies('control/acquire'), [])

    def test_velocity_review_keeps_durations_and_flags_overlaps(self):
        def change(ms, vx=0, vy=0, yaw=0):
            return dict(method='dog.velocity', args=dict(vx=vx, vy=vy, yaw=yaw, ttl=.5),
                        started_ns=ms * 1000000)
        steps = [change(ms, vx=.1) for ms in (0, 400, 800, 1200)]
        steps += [change(1370, yaw=.2), dict(method='dog.end_drive', args={}, started_ns=1600000000)]
        review = review_steps(steps, list(range(len(steps))))
        self.assertEqual(review.warnings, [])
        self.assertEqual([s.method for s in review.sequence.steps], ['dog.move_forward', 'dog.turn_right'])
        self.assertEqual([s.args['duration'] for s in review.sequence.steps], [1.37, .23])
        partial = review_steps(steps, [0, 1, 3, 4, 5])
        self.assertTrue(partial.warnings)
        self.assertFalse(partial.sequence.steps)
        steps[1] = change(400, vx=.1, vy=.1)
        overlap = review_steps(steps, list(range(len(steps))))
        self.assertTrue(overlap.warnings)
        self.assertFalse(overlap.sequence.steps)
        self.assertTrue(review_steps(steps, [0, 1, 2]).warnings)
        self.assertTrue(review_steps(steps, [4]).warnings)
        batch = [dict(method='dog.move_left', args=dict(speed=.1, duration=.25), group='1')] * 3
        segments = review_steps(batch, [0, 2]).sequence.steps
        self.assertNotEqual(segments[0].group, segments[1].group)
