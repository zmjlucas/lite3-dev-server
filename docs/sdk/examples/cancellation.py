import asyncio

from lite3.sdk import Robot, WaitCancelled


async def main() -> None:
    async with Robot("http://192.168.1.103:8080") as robot:
        async with robot.control() as control:
            task = asyncio.create_task(control.wait(1.0))
            await asyncio.sleep(0.2)
            control.cancel_wait()
            try:
                result = await task
                print(result.phase)
            except WaitCancelled:
                outcome = await control.pending_result()
                print("Reconciled", outcome)

            task = asyncio.create_task(control.wait(2.0))
            await asyncio.sleep(0.2)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError as error:
                print("Control active", control.active)
                if error.__cause__:
                    raise


if __name__ == "__main__":
    asyncio.run(main())
