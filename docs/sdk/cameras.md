# Save a frame and measure depth

Call `await robot.camera.sources()` to list camera IDs and availability. The three camera kinds use the same `frame` and `stream` methods.

| Kind | Returned data |
| --- | --- |
| `"wide_angle"` | A wide-angle JPEG |
| `"arm"` | A wrist camera JPEG |
| `"depth"` | A color JPEG with aligned depth when a measurement is available |

Run `python cameras.py` with the depth and arm sources available. The example saves `depth.jpg` in the working directory and replaces an existing file with that name. It then prints the next five arm frame IDs and ages.

```python
--8<-- "docs/sdk/examples/cameras.py"
```

## Select a source

Use `await robot.camera.frame("wide_angle")` for one wide-angle frame. If your catalog has more than one source of the same kind, select the exact ID with `await robot.camera.frame(source_id=source.id)`. A named read leaves the viewer's selected camera unchanged.

A `CameraFrame` contains the JPEG bytes in `image`. Check `source_id` and `age_s` before you use the image. The `fps` value limits the stream request rate. It cannot increase the capture rate. Exit the async loop when you have enough images.

## Read depth

Check `frame.depth` before you use it. `distance_m(x, y)` takes pixel coordinates from the upper-left corner. Keep `x` below `width` and `y` below `height`. A zero sample gives `None`. For raw processing, `data` contains little-endian 16-bit values and `scale` converts a sample to meters.

!!! note "A missing measurement"
    A missing sample gives no distance estimate. Check adjacent pixels or capture another frame. Keep the JPEG and its paired depth data together when you [record observations](recordings.md).

If the SDK raises `CameraFrameUnavailable`, inspect `error.health` and the source catalog. For a transport or compatibility problem, see [camera faults](troubleshooting.md#camera-faults).
