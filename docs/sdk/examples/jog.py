import asyncio

from lite3.sdk import Deg, Robot


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        state = await robot.status()
        if state.estop or state.lease_active or not state.arm.motion_enabled:
            print("Check arm availability and control ownership.")
            return
        answer = await asyncio.to_thread(input, "Jog the elbow +2 degrees at 5 deg/s? [yes/no] ")
        if answer.strip().lower() != "yes":
            return
        async with robot.control(tolerance=Deg(1)) as control:
            result = await control.arm.jog(elbow=Deg(2), speed=Deg(5))
            print(result.phase, result.reason_code)
            print(result.operation)


if __name__ == "__main__":
    asyncio.run(main())
