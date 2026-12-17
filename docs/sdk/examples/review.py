import asyncio
from pathlib import Path

from lite3.sdk import Recording


async def main() -> None:
    recording = await Recording.open(Path("pick.zip"))
    for index, step in enumerate(recording.steps):
        print(index, step["method"], step["result"])
    if not recording.steps:
        return
    review = recording.review([0])
    if review.warnings:
        print(*review.warnings, sep="\n")
        return
    print(review.sequence.dumps())
    await review.sequence.save("reviewed.json")


if __name__ == "__main__":
    asyncio.run(main())
