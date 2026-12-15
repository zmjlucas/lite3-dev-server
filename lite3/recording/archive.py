"""Standalone teaching archives and per-outcome media."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time
from typing import Any, Iterable, List, Union
from zipfile import ZIP_DEFLATED, ZipFile

from .events import Record, frame_metadata, fresh_frame, status


def snapshot(engine: Any, root: Path, index: int, cameras: Iterable[str], timeout: float,
             *, bookmark: bool = False) -> Record:
    sample = status(engine)
    gaps: Record = {}
    frames: Record = {}
    state = sample.get('status', {})
    if 'error' in sample:
        gaps['status'] = sample['error']
    if not (state.get('arm', {}).get('cached_feedback') or {}).get('fresh'):
        gaps['arm_feedback'] = 'No fresh arm feedback'
    if not state.get('dog', {}).get('feedback', {}).get('fresh'):
        gaps['dog_feedback'] = 'No fresh dog feedback'
    folder = root / ('bookmarks' if bookmark else 'steps') / '{:04}'.format(index)
    folder.mkdir(parents=True, exist_ok=True)
    after = state.get('server_monotonic', 0.)
    with ThreadPoolExecutor(max_workers=3) as pool:
        reads = {kind: pool.submit(fresh_frame, engine, kind, timeout, after) for kind in cameras}
        for kind, read in reads.items():
            try:
                frame = read.result()
                image = folder / (kind + '.jpg')
                image.write_bytes(frame.image)
                metadata = frame_metadata(frame)
                metadata['image'] = image.relative_to(root).as_posix()
                if frame.depth:
                    raw = folder / (kind + '.z16')
                    raw.write_bytes(frame.depth.data)
                    metadata['raw'] = raw.relative_to(root).as_posix()
                elif kind == 'depth':
                    gaps['z16'] = 'No aligned depth sample'
                frames[kind] = metadata
            except Exception as error:
                gaps[kind] = str(error)
    return dict(sample, index=index, frames=frames, gaps=gaps, captured_ns=time.time_ns())


def export(path: Union[str, Path], root: Path, metadata: Record, records: List[Record]) -> Path:
    destination = Path(path)
    manifest = dict(metadata, records=records)
    with ZipFile(destination, 'x', compression=ZIP_DEFLATED) as archive:
        archive.writestr('records.json', json.dumps(manifest, allow_nan=False, indent=2))
        archive.write(root / 'events.jsonl', 'events.jsonl')
        for file in root.glob('*/*/*'):
            archive.write(file, file.relative_to(root).as_posix())
    return destination
