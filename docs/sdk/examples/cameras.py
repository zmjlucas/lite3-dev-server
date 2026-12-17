import asyncio
from pathlib import Path

from lite3.sdk import Robot


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        catalog = await robot.camera.sources()
        for source in catalog.sources:
            print(source.id, source.kind, source.available, source.error)
        frame = await robot.camera.frame("depth")
        await asyncio.to_thread(Path("depth.jpg").write_bytes, frame.image)
        if frame.depth:
            depth = frame.depth
            print("Center depth in m", depth.distance_m(depth.width // 2, depth.height // 2))

        count = 0
        async for image in robot.camera.stream("arm", fps=5):
            print(image.source_id, image.sequence, image.age_s)
            count += 1
            if count == 5:
                break


if __name__ == "__main__":
    asyncio.run(main())
