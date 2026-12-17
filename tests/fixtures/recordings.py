"""Create SDK recordings for archive and Studio playback tests."""
import asyncio
from pathlib import Path
import threading
import time
from unittest.mock import patch

import pytest
from mcap.reader import make_reader

from lite3.sdk import CameraFrame, Deg, DepthFrame, Robot, VerificationError
from lite3.server.arm.motion import ArmMotionGateway
from lite3.server.control.service import ControlService
from tests.fixtures.arm import FakeTransport
from tests.fixtures.http_connection import ControlEndpoint


async def teaching_archive(directory: Path):
    def frame(kind, **kwargs):
        if kind == 'arm':
            raise RuntimeError('Wrist camera unavailable')
        depth = DepthFrame(b'\xe8\x03', 1, 1, .001) if kind == 'depth' else None
        return CameraFrame(b'jpeg', kind, 'source-' + kind, depth, 9, .001, .5, time.monotonic(),
                           1234., time.time_ns())

    transport = FakeTransport()
    gateway = ArmMotionGateway('/dev/testR5', transport=transport)
    service = ControlService(dog_enabled=False, arm_gateway=gateway)
    endpoint = ControlEndpoint(service, gateway)
    try:
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch('lite3.sdk.managed._managed.Engine.get_camera_frame', side_effect=frame):
            async with Robot('http://127.0.0.1:8080', poll_interval=.001) as robot:
                async with robot.record('pick', directory=directory, observations=True) as recording:
                    await recording.bookmark('Before taking control')
                    async with robot.control() as owner:
                        with patch.object(transport, 'write_targets'), pytest.raises(VerificationError):
                            await owner.arm.move_to(elbow=Deg(45), tolerance=Deg(1))
                        await owner.arm.jog(elbow=Deg(1), speed=Deg(180), acceleration=Deg(100000))
                        assert '"step"' in recording.events_path.read_text()
                        await recording.bookmark('Check the elbow')
                return await recording.export_archive(directory / 'renamed.zip'), endpoint
    finally:
        service.close()


async def depth_recording(directory: Path):
    first = threading.Event()
    missing = threading.Event()

    def frame(kind, **kwargs):
        if first.is_set():
            missing.set()
            raise RuntimeError('Depth source disconnected')
        first.set()
        return CameraFrame(b'jpeg', kind, 'camera-id', DepthFrame(b'\x10\x00', 1, 1, .001),
                           1, .01, .5, 100., 101., time.time_ns())

    service = ControlService(dog_enabled=False)
    endpoint = ControlEndpoint(service)
    try:
        with patch('lite3.sdk._client.build_opener', return_value=endpoint), \
                patch('lite3.sdk.managed._managed.Engine.get_camera_frame', side_effect=frame):
            async with Robot('http://127.0.0.1:8080') as robot:
                async with robot.record('capture', mode='continuous', directory=directory,
                                        cameras=('depth',), fps=30, observations=True) as recorder:
                    assert await asyncio.to_thread(first.wait, 1)
                    await recorder.bookmark('Check depth')
                    assert await asyncio.to_thread(missing.wait, 1)
        with recorder.path.open('rb') as file:
            mcap = make_reader(file, validate_crcs=True)
            assert mcap.get_summary().chunk_indexes
            samples = {schema.name: message.log_time for schema, _, message in mcap.iter_messages()}
            assert 'foxglove.CompressedImage' in samples
        return recorder, samples['foxglove.RawImage'], endpoint
    finally:
        service.close()
