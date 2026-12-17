"""Continuous capture uses one independent polling loop per source."""
from pathlib import Path
import threading
import time
from typing import Any, List, Tuple

from .channels import Channels
from .events import fresh_frame, status


class Continuous:
    def __init__(self, engine: Any, path: Path, cameras: Tuple[str, ...], fps: float, timeout: float) -> None:
        self.channels = Channels(path)
        self.engine = engine
        self.period = 1 / fps
        self.timeout = timeout
        self.stop = threading.Event()
        self.errors: List[str] = []
        self.workers = [threading.Thread(target=self.poll, args=(kind,), daemon=True,
                                         name='lite3-record-' + kind) for kind in ('status',) + cameras]

    def start(self) -> None:
        for worker in self.workers:
            worker.start()

    def poll(self, kind: str) -> None:
        previous = None
        try:
            while not self.stop.is_set():
                start = time.monotonic()
                if kind == 'status':
                    sample = status(self.engine)
                    self.channels.write('/lite3/status', sample['timestamp_ns'], sample, 'lite3.Status')
                else:
                    try:
                        frame = fresh_frame(self.engine, kind, self.timeout)
                    except Exception as error:
                        self.channels.write('/lite3/' + kind + '/meta', time.time_ns(),
                                            dict(error=str(error)), 'lite3.Frame')
                        previous = None
                    else:
                        identity = (frame.source_id, frame.sequence, frame.published_monotonic)
                        if previous != identity:
                            self.channels.frame(kind, frame, frame.received_ns or time.time_ns())
                            previous = identity
                self.stop.wait(max(0., start + self.period - time.monotonic()))
        except Exception as error:
            self.errors.append('{} - {}'.format(kind, error))

    def close(self) -> None:
        self.stop.set()
        for worker in self.workers:
            worker.join()
        self.channels.close()
