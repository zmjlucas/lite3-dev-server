import asyncio

from lite3.sdk import Recording, Robot


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        async with robot.record("inspection", mode="continuous", cameras=("wide_angle",),
                                observations=True, fps=5) as recorder:
            print("Estimated bytes per minute", recorder.estimated_bytes_per_minute)
            await asyncio.sleep(1)
            await recorder.bookmark("Check the image")
            await asyncio.sleep(1)
    print(recorder.path, await recorder.size_bytes())
    source = await Recording.open(recorder.path)
    marker = source.bookmarks[0]
    sample = await source.at(marker["timestamp_ns"])
    print(marker["label"], sample.provenance)
    print("Frames", list(sample.frames), "Gaps", sample.gaps)


if __name__ == "__main__":
    asyncio.run(main())
