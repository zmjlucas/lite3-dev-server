import asyncio
from getpass import getpass

from lite3.sdk import Maintenance, Profile, ssh_setup


async def main() -> None:
    host = Profile(host="192.168.1.103")
    password = await asyncio.to_thread(getpass, "SSH password for ysc > ")
    setup = await ssh_setup(host, password=password, deployment=True)
    while not setup.verified:
        if setup.missing_tools:
            print("Install", *setup.missing_tools)
            return
        print(setup.host, setup.fingerprint)
        answer = await asyncio.to_thread(input, "Verified with the operator? [yes/no] ")
        if answer.strip().lower() != "yes":
            return
        setup = await ssh_setup(host, password=password, approved=setup, deployment=True)
    service = Maintenance(host, password=password)
    inventory = await service.inspect()
    print(inventory.output)


if __name__ == "__main__":
    asyncio.run(main())
