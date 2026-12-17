"""Share one live frame task per camera source across Studio panels."""

import asyncio
from pathlib import Path
import struct
import time


class Frames:
    def __init__(self, emit):
        self.emit = emit
        self.robot = None
        self.tokens = {}
        self.workers = {}
        self.latest = {}

    def subscribe(self, token, kind, source_id=None):
        key = source_id or kind
        self.tokens[token] = (key, kind, source_id)
        self.refresh()
        if key in self.latest:
            self.publish(key, self.latest[key])

    def unsubscribe(self, token):
        self.tokens.pop(token, None)
        self.refresh()

    async def set_robot(self, robot):
        workers = list(self.workers.values())
        self.workers.clear()
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        for key in list(self.latest):
            self.publish(key, None, error='Source changed')
        self.robot = robot
        self.refresh()

    def refresh(self):
        active = {k for k, _, _ in self.tokens.values()}
        for key in self.workers.keys() - active:
            self.workers.pop(key).cancel()
            self.publish(key, None, error='View closed')
        for key, kind, source in self.tokens.values():
            if self.robot and key not in self.workers:
                self.workers[key] = asyncio.create_task(self.stream(self.robot, key, kind, source))

    async def stream(self, robot, key, kind, source):
        last = None
        while True:
            start = time.monotonic()
            try:
                frame = await robot.camera.frame(None if source else kind, source_id=source, timeout=1.5)
                latency = (time.monotonic() - start) * 1000
                identity = (frame.sequence, frame.published_monotonic)
                if identity != last:
                    self.publish(key, frame, latency)
                last = identity
            except Exception as error:
                self.publish(key, None, error=str(error))
                await asyncio.sleep(0.75)
                last = None
            await asyncio.sleep(max(0, 1 / 15 - (time.monotonic() - start)))

    def publish(self, key, frame, latency=None, error=None):
        if frame is None:
            self.latest.pop(key, None)
            self.emit(media=key, error=error, binary=b'')
            return
        self.latest[key] = frame
        depth = frame.depth
        payload = struct.pack('<I', len(frame.image)) + frame.image + (depth.data if depth else b'')
        self.emit(
            media=key,
            kind=frame.kind,
            source_id=frame.source_id,
            sequence=frame.sequence,
            received_ns=frame.received_ns,
            age_s=frame.age_s,
            max_age_s=frame.max_age_s,
            latency_ms=latency,
            image_length=len(frame.image),
            width=depth.width if depth else None,
            height=depth.height if depth else None,
            scale=depth.scale if depth else None,
            binary=payload,
        )

    async def snapshot(self, key, path):
        frame = self.latest.get(key)
        if frame is None:
            raise ValueError('No current image')
        await asyncio.to_thread(Path(path).write_bytes, frame.image)
        return path
