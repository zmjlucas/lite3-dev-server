# Cameras

The SDK can read the arm, wide-angle, and depth camera sources. A camera must be connected and available to the service. Replace the example URL with your service address.

## Read from camera

This example reads one frame from the arm camera and saves the JPEG image. It does not change the shared camera selection.

```python
import asyncio
from pathlib import Path
from lite3_dev_server import AsyncManagedClient, CameraClientError, CameraFrameUnavailable

async def main():
    async with AsyncManagedClient("http://127.0.0.1:18080") as robot:
        try:
            frame = await robot.get_camera_frame("arm")
        except CameraFrameUnavailable as error:
            print("Camera:", error.health.status, error.health.error)
            return
        except CameraClientError as error:
            print("Camera error:", error)
            return
        Path("arm.jpg").write_bytes(frame.image)
        print("Saved arm.jpg from", frame.source_id)

asyncio.run(main())
```

Use `"wide_angle"` for the wide-angle camera or `"depth"` for the depth camera. The depth source uses the RealSense backend. A depth frame can also contain `frame.depth`, with distance samples and a scale in meters per sample unit. A zero sample has no distance measurement.

To see the available source IDs, call `await robot.camera_sources()` inside the client context. If more than one source has the same kind, select a source ID and call `await robot.get_camera_frame(source_id=source_id)`.

!!! note "Frame timing"
    Two reads can return the same latest frame. Frames from different cameras are captured independently and are not time-synchronized.

## Camera faults

Read the camera health when a frame is unavailable:

```python
from lite3_dev_server import CameraClient

camera = CameraClient("http://127.0.0.1:18080")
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
