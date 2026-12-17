"""Record one client's submitted operations or passive observations."""
import asyncio
import math
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any, BinaryIO, Callable, Iterable, List, Optional, Tuple, Union

from lite3.sdk import ExecutionSettings, SequenceResult
from lite3.sdk.managed._async_utils import run_blocking
from . import archive
from .continuous import Continuous
from .events import CAMERAS, Record, data, encode, status


_EXTENSIONS = {'events': '.jsonl', 'teaching': '.zip', 'continuous': '.mcap'}


class Recorder:
    """Use as a context manager. Media failures leave gaps in the saved evidence."""

    def __init__(self, robot: Any, name: str, mode: str = 'teaching', *,
                 cameras: Iterable[str] = CAMERAS, fps: float = 15.,
                 directory: Optional[Union[str, Path]] = None, observations: bool = False,
                 timeout: float = .5) -> None:
        if mode not in _EXTENSIONS:
            raise ValueError('Choose events, teaching or continuous recording')
        if type(fps) not in (int, float) or not math.isfinite(fps) or not 0 < fps <= 120:
            raise ValueError('Choose a frame rate above zero and at most 120')
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError('Choose a camera timeout above zero and at most 60 seconds')
        self.cameras = tuple(cameras)
        if set(self.cameras) - set(CAMERAS) or len(set(self.cameras)) != len(self.cameras):
            raise ValueError('Select each camera kind at most once')
        base = Path(directory or '.') / name
        suffix = _EXTENSIONS[mode]
        self.path = base if base.suffix == suffix else base.with_name(base.name + suffix)
        self.mode = mode
        self.fps = fps
        self.timeout = timeout
        self.observations = observations
        self.metadata: Record = dict(version=1, mode=mode, cameras=self.cameras, fps=fps,
                                     provenance='observations' if observations else 'commands',
                                     clock='client Unix time in nanoseconds', synchronized=False)
        self._robot = robot
        self._log: BinaryIO
        self._guard = threading.Condition()
        self._pending = 0
        self._call = 0
        self._index = 0
        self._records: List[Record] = []
        self._continuous: Optional[Continuous] = None
        self._observer: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.errors: List[str] = []

    @property
    def estimated_bytes_per_minute(self) -> int:
        """Estimate at 640 by 480 with 64 KiB per JPEG, before compression."""
        if self.mode != 'continuous':
            return 0
        frame = len(self.cameras) * 65536 + (640 * 480 * 2 if 'depth' in self.cameras else 0)
        return int((frame * 4 / 3 + 4096) * self.fps * 60)

    async def size_bytes(self) -> int:
        return await run_blocking(self._size_bytes)

    def _size_bytes(self) -> int:
        if self.path.exists():
            return self.path.stat().st_size
        return sum(file.stat().st_size for file in self._root.rglob('*') if file.is_file())

    def _start(self) -> 'Recorder':
        if self._robot._recorder is not None:
            raise RuntimeError('This client is already recording')
        self.path.parent.mkdir(exist_ok=True, parents=True)
        if self.path.exists():
            raise FileExistsError(str(self.path))
        self._work = tempfile.TemporaryDirectory(prefix='.lite3-', dir=str(self.path.parent))
        self._root = Path(self._work.name)
        self.events_path = self.path if self.mode == 'events' else self._root / 'events.jsonl'
        self._log = self.events_path.open('xb')
        if self.mode == 'continuous':
            self._continuous = Continuous(self._robot._engine, self.path, self.cameras, self.fps, self.timeout)
        self.event('start', **self.metadata)
        self._robot._recorder = self
        if self._continuous:
            self._continuous.start()
        elif self.observations:
            self._observer = threading.Thread(target=self._observe, name='lite3-observations', daemon=True)
            self._observer.start()
        return self

    def _observe(self) -> None:
        while not self._stop.is_set():
            self.event('observation', **status(self._robot._engine))
            self._stop.wait(1 / self.fps)

    def event(self, kind: str, **values: Any) -> Record:
        with self._guard:
            item = dict(data(values), type=kind)
            item.setdefault('timestamp_ns', time.time_ns())
            if kind == 'cancel_wait':
                item['call_id'] = self._call
            self._log.write(encode(item) + b'\n')
            self._log.flush()
            if self._continuous:
                topic = '/lite3/bookmark' if kind == 'bookmark' else '/lite3/event'
                self._continuous.channels.write(topic, item['timestamp_ns'], item)
            return item

    async def bookmark(self, label: str) -> Record:
        return await run_blocking(self._bookmark, label)

    def _bookmark(self, label: str) -> Record:
        if not isinstance(label, str) or not label.strip():
            raise ValueError('Enter a bookmark label')
        if self.observations and self.mode == 'teaching':
            self._records.append(archive.snapshot(self._robot._engine, self._root, len(self._records) + 1,
                                                  self.cameras, self.timeout, bookmark=True))
        return self.event('bookmark', label=label)

    def capture(self, steps: List[Tuple[str, Record]], settings: ExecutionSettings,
                send: Callable[[], Any]) -> Any:
        with self._guard:
            self._call += 1
            start = self.event('request', call_id=self._call, settings=settings, origin='local_sdk',
                               steps=[dict(method=name, args=args) for name, args in steps])
            self._pending += 1
        outcome = None
        error = None
        try:
            outcome = send()
            return outcome
        except BaseException as failure:
            outcome = getattr(failure, 'result', None)
            error = str(failure)
            raise
        finally:
            try:
                trace = outcome.trace if isinstance(outcome, SequenceResult) else (outcome,)
                for offset, request in enumerate(start['steps']):
                    self._index += 1
                    self.event('step', **request, index=self._index, call_id=start['call_id'], origin='local_sdk',
                               started_ns=start['timestamp_ns'], settings=start['settings'],
                               result=trace[offset] if offset < len(trace) else None, error=error,
                               group=str(start['call_id']) if len(steps) > 1 else None)
                if self.mode == 'teaching' and steps[0][0] not in ('dog.velocity', 'dog.prepare_drive'):
                    sample = archive.snapshot(self._robot._engine, self._root, self._index, self.cameras, self.timeout)
                    sample['first_index'] = self._index - len(steps) + 1
                    self._records.append(sample)
            except Exception as failure:
                # Evidence collection must preserve the submitted command's actual result.
                self.errors.append(str(failure))
            finally:
                with self._guard:
                    self._pending -= 1
                    self._guard.notify_all()

    async def export_archive(self, path: Union[str, Path]) -> Path:
        return await run_blocking(self._export, path)

    def _export(self, path: Union[str, Path]) -> Path:
        destination = Path(path)
        if self.mode != 'teaching':
            raise ValueError('Select teaching mode for a ZIP archive')
        if destination == self.path and not self._log.closed:
            raise ValueError('Closing the recorder saves the active archive. Choose a different path for a copy.')
        if self.path.exists():
            if destination != self.path:
                with self.path.open('rb') as source, destination.open('xb') as target:
                    shutil.copyfileobj(source, target)
            return destination
        return archive.export(destination, self._root, self.metadata, self._records)

    def _finish(self, *exc: Any) -> None:
        self._robot._recorder = None
        self._stop.set()
        if self._observer:
            self._observer.join()
        with self._guard:
            self._guard.wait_for(lambda: self._pending == 0)
        try:
            self.event('end', errors=self.errors)
        finally:
            self._log.close()
            if self._continuous:
                self._continuous.close()
                self.errors.extend(self._continuous.errors)
        if self.mode == 'teaching':
            self._export(self.path)
        self._work.cleanup()
        if self.errors and exc[0] is None:
            raise RuntimeError('Recording incomplete. ' + ' '.join(self.errors))

    async def __aenter__(self) -> 'Recorder':
        try:
            return await run_blocking(self._start)
        except asyncio.CancelledError as error:
            if self._robot._recorder is self:
                await self.__aexit__(type(error), error, error.__traceback__)
            raise

    async def __aexit__(self, *exc: Any) -> None:
        if self._robot._recorder is self:
            await run_blocking(self._finish, *exc)
