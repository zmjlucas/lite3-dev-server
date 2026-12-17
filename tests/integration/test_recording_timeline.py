"""Read a real indexed MCAP file and review velocity evidence."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lite3.sdk import Recording, review_steps
from tests.fixtures.recordings import depth_recording


class RecordingTimelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_indexed_timeline_preserves_missing_depth_and_bookmarks_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder, stamp, endpoint = await depth_recording(Path(directory))
            self.assertGreater(recorder.estimated_bytes_per_minute, 0)
            self.assertEqual(await recorder.size_bytes(), recorder.path.stat().st_size)
            with patch('lite3.sdk._client.build_opener') as transport:
                source = await Recording.open(Path(recorder.path))
                sample = await source.at(stamp)
                self.assertEqual(sample.frames['depth'].source_id, 'camera-id')
                self.assertEqual(sample.frames['depth'].depth.data, b'\x10\x00')
                self.assertEqual(sample.frames['depth'].device_timestamp_ms, 101.)
                self.assertEqual(sample.provenance, 'observations')
                end = await source.at(source.end_ns)
                self.assertIn('depth', end.gaps)
                self.assertNotIn('depth', end.frames)
                self.assertIsNotNone(end.status)
                self.assertEqual(source.bookmarks[0]['label'], 'Check depth')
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
