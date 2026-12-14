# Cameras

The SDK can read the arm, wide-angle, and depth camera sources. A camera must be connected and available to the service.

## Read from camera

This example reads one frame from the arm camera and saves the JPEG image. It keeps the shared camera selection and skips the [default startup hook](startup-hook.md).

```python
import asyncio
from pathlib import Path
from lite3.sdk import AsyncManagedClient, CameraClientError, CameraFrameUnavailable

async def main():
    async with AsyncManagedClient("http://192.168.1.103:8080", startup_hook=None) as robot:
        try:
            frame = await robot.get_camera_frame("arm")
            Path("arm.jpg").write_bytes(frame.image)
            print("Saved arm.jpg from", frame.source_id)
        except CameraFrameUnavailable as error:
            print("Camera:", error.health.status, error.health.error)
        except CameraClientError as error:
            print("Camera error:", error)

asyncio.run(main())
```

Use `"wide_angle"` for the wide-angle camera or `"depth"` for the depth camera. The depth source uses the RealSense backend. A depth frame can also contain `frame.depth`, with distance samples and a scale in meters per sample unit. A zero sample has no distance measurement.

To see the available source IDs, call `await robot.camera_sources()` inside the client context. If more than one source has the same kind, select a source ID and call `await robot.get_camera_frame(source_id=source_id)`.

!!! note "Frame timing"
    Two reads can return the same latest frame. Frames from different cameras are captured independently and are not time-synchronized.

## Camera HTTP requests

Camera protocol `2` uses one request to start or reuse a capture session and read a frame. Both `CameraClient.get_frame()` and `get_camera_frame()` on a managed client use `POST /frame/read`. A named read leaves the shared camera selection unchanged.

For a direct HTTP request, set `Content-Type` to `application/json`. Supply a timeout in seconds and exactly one of `kind` or `source_id`. The timeout must be greater than zero and at most 60 seconds. This example selects the arm camera.

```json
{"kind": "arm", "timeout": 10}
```

Use `GET /sources` to find a source ID. The frame response contains a JPEG image and, when available, the paired depth data. The SDK separates them into `frame.image` and `frame.depth`.

!!! note "Shared viewer"
    `GET /frame`, `GET /snapshot.jpg` and `GET /stream.mjpg` use the shared selection. `POST /source` changes that selection for all shared viewers. Choosing a named camera in the [browser console](browser-console.md#camera) affects only that page.

## Camera faults

Read the camera health when a frame is unavailable:

```python
from lite3.sdk import CameraClient

camera = CameraClient("http://192.168.1.103:8080")
health = camera.health()
print(health.status, health.frame_age_s, health.error)
```

| Status or symptom | Action |
| --- | --- |
| `starting` | Wait for the first frame, then try the read again. |
| `stale` | Examine the camera connection and the reported error. |
| `error` or unavailable source | Examine the device connection, permissions, and source error. |
| Camera in use | Close the other program that has the camera, then try again. |

`frame_age_s` is the age of the frame at the server. It does not measure the full network delay. For host diagnostics, see [Connection faults](troubleshooting.md#connection-faults) and the [camera guide](https://github.com/zmjlucas/lite3-dev-server/blob/main/docs/CAMERA_STREAM.md#find-faults).
