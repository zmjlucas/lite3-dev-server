# Cameras

Use `get_camera_frame()` to read an image without changing the camera that other viewers see. Choose `"arm"` for the arm camera, `"wide_angle"` for the wide-angle camera, or `"depth"` for a RealSense image with depth measurements.

<a id="read-from-camera"></a>

## Save a camera image

Run this program to save the latest arm camera image as `arm.jpg` in the current directory. The program replaces an existing file with that name.

```python
import asyncio
from pathlib import Path
from lite3.sdk import AsyncManagedClient, CameraClientError, CameraFrameUnavailable

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        try:
            frame = await robot.get_camera_frame("arm")
        except CameraFrameUnavailable as error:
            health = error.health
            print(health.source_id, health.status, health.frame_age_s, health.error)
        except CameraClientError as error:
            print("Camera request failed:", error)
        else:
            Path("arm.jpg").write_bytes(frame.image)
            print("Saved arm.jpg from", frame.source_id)

asyncio.run(main())
```

Open `arm.jpg` to check the view. For a wide-angle image, change the call to `await robot.get_camera_frame("wide_angle")` and the file name to `wide.jpg`. In synchronous code, call `robot.get_camera_frame("arm")` on a `ManagedClient` or `camera.get_frame("arm")` on a `CameraClient`.

!!! note "Frame timing"
    The first read can wait for the camera to start. The default timeout is 10 seconds. To allow more time, pass `timeout=20`. The limit must be greater than 0 and at most 60 seconds.

    Two quick reads can return the same image. Each camera captures independently, so images from different cameras can show different times.

## Choose a camera

If two cameras have the same kind, choose one by its source ID. Run this program to list the IDs and check which cameras are available.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        catalog = await robot.camera_sources()
        for source in catalog.sources:
            print(source.id, source.label, source.usb_port, source.available, source.error)

asyncio.run(main())
```

In the [image example](#save-a-camera-image), replace the frame request with `frame = await robot.get_camera_frame(source_id="ID_FROM_THE_LIST")`. Use the ID of an available source in place of `ID_FROM_THE_LIST`. Each call takes either a kind or a source ID.

If the list is empty, open the [browser console](browser-console.md#camera), check the connections and select **Refresh**. For an unavailable entry, read `source.error`.

## Read depth at a pixel

The `"depth"` request requires the RealSense backend. It returns a JPEG image in `frame.image` and aligned depth data in `frame.depth`. This example reads the center pixel.

```python
import asyncio
from lite3.sdk import AsyncManagedClient

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        frame = await robot.get_camera_frame("depth")
        depth = frame.depth
        if depth is None:
            print("This frame has no depth data.")
            return
        x, y = depth.width // 2, depth.height // 2
        distance = depth.distance_m(x, y)
        if distance is None:
            print("No depth measurement at the center.")
        else:
            print("Center depth (m):", distance)

asyncio.run(main())
```

Pixel coordinates start at zero. Keep `x` below `depth.width` and `y` below `depth.height`. A zero sample gives `None`, so check the result before using it in a calculation. For example, a valid reading of `0.8` gives a depth of 80 cm along the camera's optical axis.

## Camera faults

For a failed frame request, use `error.health` from `CameraFrameUnavailable` in the [first example](#save-a-camera-image). `frame_age_s` gives the age of the image at the service. Network delay adds to that age.

| What you see | Next step |
| --- | --- |
| `starting` | Wait for the first frame. Try again or increase the read timeout. |
| `stale` | Check the camera cable and `health.error`. Look for a current image in the console. |
| `error` or an unavailable source | Read `source.error`. Check device permissions and which program has the camera open with [`lite3-launcher doctor`](troubleshooting.md#inspect-the-robot-host). |
| Multiple cameras found | [Choose a source ID](#choose-a-camera) from the current list. |
| Depth data is unavailable | Check the [RealSense configuration](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#read-realsense-directly) and the [service logs](troubleshooting.md#service-status). V4L2 supplies color images only. |

## Shared camera selection

`CameraClient.health()` describes the shared camera. For example, a healthy wide-angle stream can coexist with an unavailable arm camera. Check the source ID when you compare reports.

```python
from lite3.sdk import CameraClient

camera = CameraClient("http://192.168.1.103:8080")
health = camera.health()
print(health.source_id, health.status, health.frame_age_s, health.error)
```

Calling `camera.select_source(source_id)` changes the default snapshot and stream for all shared viewers. To change only your view, select a camera in the [browser console](browser-console.md#camera) or make a named SDK request.

### Camera HTTP requests

To read a specific camera over HTTP, see the [request body for `POST /frame/read`](system-design.md#camera-http-requests). For the depth data format, see the [camera SDK guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#python-camera-sdk).
