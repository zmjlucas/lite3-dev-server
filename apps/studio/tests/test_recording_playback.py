"""Play recordings using the Studio worker without a robot connection."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from apps.studio.worker.session import Session
from lite3.sdk import Recording
from tests.fixtures.recordings import depth_recording, teaching_archive


class StudioPlaybackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    async def test_convert_verified_steps_for_editing(self):
        archive, _ = await teaching_archive(self.folder)
        reader = await Recording.open(archive)
        absolute = reader.review([1])
        session = Session(lambda **message: None)
        self.addAsyncCleanup(session.shutdown)
        review = await session.handle('recording', dict(op='open', path=archive))
        self.assertEqual(review['event']['result']['phase'], 'failed')
        self.assertEqual(session.target['elbow'], 45)
        editable = await session.handle('recording', dict(op='convert', indices=[1]))
        self.assertEqual(editable, absolute.sequence.to_dict())
        self.assertTrue(session.modified)
        self.assertIsNone(session.path)

    async def test_seek_media_and_close_without_a_connection(self):
        recorder, stamp, _ = await depth_recording(self.folder)
        source = await Recording.open(recorder.path)
        with patch('lite3.sdk._client.build_opener') as transport:
            emitted = []
            session = Session(lambda **message: emitted.append(message))
            self.addAsyncCleanup(session.shutdown)
            info = await session.handle('recording', dict(op='open', path=recorder.path))
            self.assertTrue(session.state()['reviewing'])
            self.assertEqual(info['provenance'], 'observations')
            await session.handle('recording', dict(op='seek', seconds=(stamp - source.start_ns) / 1e9))
            self.assertEqual(session.frames.latest['depth'].image, b'jpeg')
            await session.handle('subscribe', dict(token='detached', kind='depth'))
            self.assertEqual(emitted[-1]['media'], 'depth')
            await session.handle('recording', dict(op='seek', seconds=info['duration']))
            self.assertNotIn('depth', session.frames.latest)
            self.assertIsNotNone(session.state()['status'])
            await session.handle('recording', dict(op='close'))
            self.assertFalse(session.state()['reviewing'])
            self.assertIsNone(session.state()['status'])
            transport.assert_not_called()
