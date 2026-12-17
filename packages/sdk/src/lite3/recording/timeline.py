"""Playback samples use a client clock. Device clocks remain separate."""
from dataclasses import dataclass, field
from typing import Dict, Optional

from lite3.sdk import CameraFrame, DepthFrame
from .events import Record


@dataclass
class TimelineSample:
    timestamp_ns: int
    provenance: str
    status: Optional[Record] = None
    event: Optional[Record] = None
    frames: Dict[str, CameraFrame] = field(default_factory=dict)
    gaps: Dict[str, str] = field(default_factory=dict)
    ages_ns: Dict[str, int] = field(default_factory=dict)

    def telemetry(self, state: Record) -> None:
        self.status = state.get('status')
        if self.status is None:
            self.gaps['status'] = state.get('error') or 'No telemetry at this time'
            return
        self.ages_ns['status'] = self.timestamp_ns - state['timestamp_ns']
        if not (self.status['arm'].get('cached_feedback') or {}).get('fresh'):
            self.gaps['arm_feedback'] = 'No fresh arm feedback'
        if not self.status['dog']['feedback']['fresh']:
            self.gaps['dog_feedback'] = 'No fresh dog feedback'

    def frame(self, kind: str, metadata: Record, image: bytes, raw: Optional[bytes], stamp: int) -> None:
        depth = None
        if 'depth' in metadata and raw is not None:
            info = metadata['depth']
            if (info['byte_order'] != 'little' or info['format'] != 'Z16'
                    or len(raw) != 2 * info['width'] * info['height']):
                raise ValueError('Invalid aligned Z16 sample')
            depth = DepthFrame(raw, info['width'], info['height'], info['scale'])
        if kind == 'depth' and depth is None:
            self.gaps['z16'] = 'No aligned depth at this time'
        fields = {key: metadata[key] for key in (
            'kind', 'source_id', 'sequence', 'received_ns', 'age_s', 'max_age_s',
            'published_monotonic', 'device_timestamp_ms')}
        self.frames[kind] = CameraFrame(image=image, depth=depth, **fields)
        self.ages_ns[kind] = self.timestamp_ns - stamp
        if self.ages_ns[kind] / 1e9 + fields['age_s'] >= fields['max_age_s']:
            self.gaps[kind] = 'Recorded frame expired at this cursor'
