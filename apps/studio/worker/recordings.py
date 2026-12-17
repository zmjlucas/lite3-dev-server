"""Capture and local playback commands for the shared desktop session."""

from dataclasses import replace
import math
from pathlib import Path

from lite3.sdk import Recording

CAMERAS = ('wide_angle', 'arm', 'depth')


async def _seek(session, seconds):
    source = session.review
    if type(seconds) not in (float, int) or not math.isfinite(seconds):
        raise ValueError('Enter a finite playback time')
    offset = min(max(0, round(seconds * 1e9)), source.end_ns - source.start_ns)
    sample = await source.at(source.start_ns + offset)
    session.cursor = offset / 1e9
    session.review_info.update(gaps=sample.gaps, ages_ns=sample.ages_ns, event=sample.event)
    session.status = sample.status
    arm = (sample.status or {}).get('arm') or {}
    operation = arm.get('hardware_operation') or (sample.event or {}).get('result') or {}
    operation = operation.get('operation') or operation
    session.target = operation.get('target_position_deg') or {}
    for kind in CAMERAS:
        frame = sample.frames.get(kind)
        if frame:
            frame = replace(frame, age_s=frame.age_s + sample.ages_ns[kind] / 1e9)
        session.frames.publish(
            kind, frame, error=None if frame else sample.gaps.get(kind, 'No recorded image')
        )
    return session.cursor


async def recordings(
    session,
    op,
    path=None,
    mode='teaching',
    cameras=CAMERAS,
    fps=15,
    label='',
    seconds=0,
    indices=None,
    relative=False,
):
    if op == 'start':
        if not session.robot or session.review or session.recorder:
            raise ValueError('Connect to a live robot and finish any open recording first')
        target = Path(path)
        observations = not (session.control and session.control.active)
        recorder = session.robot.record(
            target.name,
            mode=mode,
            cameras=cameras,
            fps=fps,
            directory=target.parent,
            observations=observations,
        )
        session.recorder = await recorder.__aenter__()
        session.record_info = dict(
            path=str(recorder.path),
            size=await recorder.size_bytes(),
            rate=recorder.estimated_bytes_per_minute,
            observations=observations,
        )
        return session.record_info
    if op in ('stop', 'bookmark'):
        recorder = session.recorder
        if not recorder:
            raise ValueError('Start a recording first')
        if op == 'bookmark':
            return await recorder.bookmark(label)
        session.recorder = None
        await recorder.__aexit__(None, None, None)
        session.record_info.update(size=await recorder.size_bytes())
        return session.record_info
    if op == 'open':
        if session.robot or session.review or session.recorder:
            raise ValueError('Disconnect and close the previous recording first')
        source = await Recording.open(path)
        steps = [
            dict(
                label=step['method'],
                seconds=(stamp - source.start_ns) / 1e9,
                phase=(step.get('result') or {}).get('phase')
                or ('failed' if step.get('error') else 'recorded'),
            )
            for step, stamp in zip(source.steps, source.step_times_ns)
        ]
        marks = [
            dict(label=mark['label'], seconds=(mark['timestamp_ns'] - source.start_ns) / 1e9)
            for mark in source.bookmarks
        ]
        duration = (source.end_ns - source.start_ns) / 1e9
        session.review_info = dict(
            duration=duration,
            steps=steps,
            bookmarks=marks,
            warnings=[],
            provenance=source.provenance,
            path=str(path),
        )
        session.review = source
        try:
            await _seek(session, steps[0]['seconds'] if steps else min(0.2, duration))
        except Exception:
            session.review = None
            session.review_info = {}
            raise
        return session.review_info
    if not session.review:
        raise ValueError('Open a recording first')
    if op == 'seek':
        return await _seek(session, seconds)
    if op == 'convert':
        if session.modified or not indices:
            raise ValueError('Save any sequence changes and select steps to review')
        conversion = session.review.review(indices, relative=relative)
        session.review_info['warnings'] = conversion.warnings
        for warning in conversion.warnings:
            session.log(warning)
        if not conversion.sequence.steps:
            return False
        session.sequence = conversion.sequence
        session.runner = session.path = None
        session.modified = True
        return session.sequence.to_dict()
    if op == 'close':
        await session.frames.set_robot(None)
        session.review = session.status = session.cursor = None
        session.review_info = {}
        session.target = {}
        return True
    raise ValueError('Unknown recording operation')
