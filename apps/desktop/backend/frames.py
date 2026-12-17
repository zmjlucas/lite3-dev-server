"""A shared latest sample per selected source. The worker never queues display frames."""
import struct
import threading
import time
from pathlib import Path


class Frames:
    def __init__(self, emit):
        self.emit = emit
        self.robot = None
        self.tokens = {}
        self.workers = {}
        self.latest = {}
        self.lock = threading.RLock()

    def subscribe(self, token, kind, source_id=None):
        with self.lock:
            key = source_id or kind
            self.tokens[token] = (key, kind, source_id)
            self.refresh()
            if key in self.latest:
                self.publish(key, self.latest[key])

    def unsubscribe(self, token):
        with self.lock:
            self.tokens.pop(token, None)
            self.refresh()

    def set_robot(self, robot):
        with self.lock:
            for key in list(self.workers):
                self.workers.pop(key).set()
            for key in list(self.latest):
                self.publish(key, None, error='Source changed')
            self.robot = robot
            self.refresh()

    def refresh(self):
        with self.lock:
            active = {k for k, _, _ in self.tokens.values()}
            for key in self.workers.keys() - active:
                self.workers.pop(key).set()
                self.publish(key, None, error='View closed')
            for key, kind, source in self.tokens.values():
                if self.robot and key not in self.workers:
                    stop = self.workers[key] = threading.Event()
                    threading.Thread(target=self.stream, args=(self.robot, stop, key, kind, source),
                                     daemon=True, name='view-' + key).start()

    def stream(self, robot, stop, key, kind, source):
        last = None
        while not stop.is_set():
            start = time.monotonic()
            try:
                frame = robot.camera.frame(None if source else kind, source_id=source, timeout=1.5)
                latency = (time.monotonic() - start) * 1000
                identity = (frame.sequence, frame.published_monotonic)
                with self.lock:
                    if not stop.is_set() and identity != last:
                        self.publish(key, frame, latency)
                    last = identity
            except Exception as error:
                with self.lock:
                    if not stop.is_set():
                        self.publish(key, None, error=str(error))
                stop.wait(.75)
                last = None
            stop.wait(max(0, 1 / 15 - (time.monotonic() - start)))

    def publish(self, key, frame, latency=None, error=None):
        if frame is None:
            self.latest.pop(key, None)
            self.emit(media=key, error=error, binary=b'')
            return
        self.latest[key] = frame
        depth = frame.depth
        payload = struct.pack('<I', len(frame.image)) + frame.image + (depth.data if depth else b'')
        self.emit(media=key, kind=frame.kind, source_id=frame.source_id, sequence=frame.sequence,
                  received_ns=frame.received_ns, age_s=frame.age_s, max_age_s=frame.max_age_s,
                  latency_ms=latency, image_length=len(frame.image), width=depth.width if depth else None,
                  height=depth.height if depth else None, scale=depth.scale if depth else None, binary=payload)

    def snapshot(self, key, path):
        frame = self.latest.get(key)
        if frame is None:
            raise ValueError('No current image')
        Path(path).write_bytes(frame.image)
        return path
