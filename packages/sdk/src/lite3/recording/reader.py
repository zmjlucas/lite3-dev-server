"""Local, read-only access to teaching, event and continuous recordings."""
from base64 import b64decode
import json
from pathlib import Path
from typing import Any, List, Union
from zipfile import ZipFile, is_zipfile

from lite3.sdk.managed._async_utils import run_blocking
from .events import Record
from .review import Review, review_steps
from .timeline import TimelineSample


class Recording:
    """Keep the event index in memory. Read paired image bytes only on demand."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: List[Record] = []
        self.events: List[Record]
        summary = None
        if is_zipfile(path):
            with ZipFile(path) as archive:
                manifest = json.loads(archive.read('records.json'))
                if manifest.get('version') != 1:
                    raise ValueError('Unsupported teaching archive version')
                self._records = manifest['records']
                self.events = [json.loads(line) for line in archive.read('events.jsonl').splitlines()]
        else:
            with path.open('rb') as file:
                continuous = file.read(8) == b'\x89MCAP0\r\n'
                file.seek(0)
                if continuous:
                    from mcap.reader import make_reader
                    reader = make_reader(file)
                    summary = reader.get_summary()
                    self.events = [json.loads(message.data) for _, _, message in reader.iter_messages(
                        topics=['/lite3/event', '/lite3/bookmark'])]
                else:
                    self.events = [json.loads(line) for line in file]
        if (not self.events or self.events[0].get('type') != 'start'
                or self.events[0].get('version') != 1):
            raise ValueError('Unsupported recording format or version')
        self.metadata = self.events[0]
        self.provenance = self.metadata['provenance']
        self.mode = self.metadata['mode']
        self.start_ns = self.metadata['timestamp_ns']
        self.end_ns = self.events[-1]['timestamp_ns']
        if summary and summary.statistics:
            self.start_ns = summary.statistics.message_start_time
            self.end_ns = summary.statistics.message_end_time
        self.steps = [event for event in self.events if event['type'] == 'step']
        if self.steps and self.provenance == 'observations':
            self.provenance = 'observations and local commands'
        self.bookmarks = [event for event in self.events if event['type'] == 'bookmark']
        self.step_times_ns = [step['timestamp_ns'] for step in self.steps]
        for sample in self._records:
            if 'first_index' in sample:
                for index in range(sample['first_index'] - 1, sample['index']):
                    self.step_times_ns[index] = sample['captured_ns']

    @classmethod
    async def open(cls, path: Union[str, Path]) -> 'Recording':
        return await run_blocking(cls, Path(path))

    def review(self, indices: List[int], *, relative: bool = False) -> Review:
        return review_steps(self.steps, indices, relative=relative)

    async def at(self, timestamp_ns: int) -> TimelineSample:
        return await run_blocking(self._sample, timestamp_ns)

    def _sample(self, timestamp_ns: int) -> TimelineSample:
        sample = TimelineSample(timestamp_ns, self.provenance)
        sample.event = next((item for item in reversed(self.steps) if item['timestamp_ns'] <= timestamp_ns), None)
        if self.mode == 'continuous':
            from mcap.reader import make_reader
            with self.path.open('rb') as file:
                reader = make_reader(file)

                def latest(topic: str) -> Any:
                    found = next(reader.iter_messages(topics=[topic], ending_at=timestamp_ns, reverse=True), None)
                    return found[2] if found else None

                state = latest('/lite3/status')
                sample.telemetry(json.loads(state.data) if state else {})
                for kind in self.metadata['cameras']:
                    prefix = '/lite3/' + kind
                    entry = latest(prefix + '/meta')
                    if not entry:
                        sample.gaps[kind] = 'No recorded frame at this time'
                        continue
                    info = json.loads(entry.data)
                    if 'error' in info:
                        sample.gaps[kind] = info['error']
                        continue
                    channels = reader.iter_messages(topics=[prefix + '/jpeg', prefix + '/z16'],
                                                    starting_at=entry.log_time, ending_at=entry.log_time)
                    images = {channel.topic: b64decode(json.loads(message.data)['data'], validate=True)
                              for _, channel, message in channels if message.sequence == entry.sequence}
                    if prefix + '/jpeg' in images:
                        sample.frame(kind, info, images[prefix + '/jpeg'], images.get(prefix + '/z16'), entry.log_time)
                    else:
                        sample.gaps[kind] = 'No JPEG matched the recorded frame'
        elif self.mode == 'teaching':
            record = next((item for item in reversed(self._records) if item['captured_ns'] <= timestamp_ns), {})
            observation = next((item for item in reversed(self.events) if item['type'] == 'observation'
                                and record.get('captured_ns', 0) < item['timestamp_ns'] <= timestamp_ns), None)
            sample.gaps.update(record.get('gaps', {}))
            if observation:
                for field in ('status', 'arm_feedback', 'dog_feedback'):
                    sample.gaps.pop(field, None)
            sample.telemetry(observation or record)
            with ZipFile(self.path) as archive:
                for kind, info in record.get('frames', {}).items():
                    raw = archive.read(info['raw']) if 'raw' in info else None
                    sample.frame(kind, info, archive.read(info['image']), raw, info['received_ns'])
            for kind in self.metadata['cameras']:
                if kind not in sample.frames:
                    sample.gaps.setdefault(kind, 'No recorded frame at this time')
        else:
            state = next((item for item in reversed(self.events) if item['type'] == 'observation'
                          and item['timestamp_ns'] <= timestamp_ns), {})
            if sample.event and sample.event['timestamp_ns'] >= state.get('timestamp_ns', 0):
                result = sample.event.get('result') or {}
                snapshot = result if 'lease_active' in result else result.get('status')
                if snapshot:
                    state = dict(timestamp_ns=sample.event['timestamp_ns'], status=snapshot)
            sample.telemetry(state)
        return sample
