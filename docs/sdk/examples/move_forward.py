import asyncio

from lite3.sdk import ExecutionError, Robot, VerificationError


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        state = await robot.status()
        feedback = state.dog.feedback
        if state.estop or state.lease_active or not (feedback.fresh and feedback.standing):
            print("Check the controller, emergency stop and dog posture.")
            return
        answer = await asyncio.to_thread(input, "Move forward at 0.1 m/s for 0.5 s? [yes/no] ")
        if answer.strip().lower() != "yes":
            return
        async with robot.control() as control:
            try:
                result = await control.dog.move_forward(speed=0.1, duration=0.5)
            except (ExecutionError, VerificationError) as error:
                print(error.result)
                raise
            print(result.phase, result.action_id, result.reason_code)


if __name__ == "__main__":
    asyncio.run(main())
