# Record and review evidence

Use `async with robot.record(...)` to capture observations or commands from this SDK client. Choose a new file name for each recording. Closing the context finishes the file.

| Mode | File | Use it for |
| --- | --- | --- |
| `events` | `.jsonl` | Local requests, results, bookmarks and cleanup events |
| `teaching` | `.zip` | Command steps and associated snapshots for later review |
| `continuous` | `.mcap` | Indexed video, depth and telemetry for a time range |

## Capture observations

Run `python record.py`. This program records for approximately two seconds, adds a bookmark near the middle and reads that time from `inspection.mcap` after the connection closes. It requests no control lease.

```python
--8<-- "docs/sdk/examples/record.py"
```

`estimated_bytes_per_minute` helps you check the available storage. `await recorder.size_bytes()` reads the current size. Inspect `sample.frames`, `sample.gaps` and `sample.ages_ns` together. A gap can indicate a missing frame, missing depth or stale feedback. Playback uses client timestamps in nanoseconds. Device timestamps can use different clocks.

## Save command evidence

To capture an approved operation, open `async with robot.record("pick", mode="teaching", observations=True) as recorder` around its [control session](control.md). Add a marker with `await recorder.bookmark("Before the jog")`. Closing the session before the recorder includes the cleanup result. The recorder writes `pick.zip`. Use `await recorder.export_archive("pick-copy.zip")` for another copy.

!!! note "Check the source of a step"
    Observations can include the effects of another controller. A recording identifies commands submitted by this SDK client. A failed command and an unverified command can both have recorded steps.

## Convert selected steps

Use a copy of `pick.zip`. Run `python review.py` to print the recorded requests and outcomes. The example selects the first step and writes `reviewed.json` only when the review returns no warnings.

```python
--8<-- "docs/sdk/examples/review.py"
```

Select zero-based indices in increasing order. The default review uses resolved absolute arm targets. Set `relative=True` to keep relative jogs and check for dependencies on omitted steps. A held drive input needs every update and its release. Review warnings about missing feedback or overlapping inputs before you [run the new sequence](sequences.md).
