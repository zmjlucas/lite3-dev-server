import asyncio

from lite3.sdk import Robot


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        state = await robot.status()
        print("Control mode", state.mode)
        print("Controller", state.owner)
        print("Emergency stop", state.estop)
        dog = await robot.dog.status()
        print("Posture", dog.feedback.posture)
        print("Fresh feedback", dog.feedback.fresh)


if __name__ == "__main__":
    asyncio.run(main())
