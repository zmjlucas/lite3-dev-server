"""Use the public maintenance API even when the robot has no HTTP service."""

import asyncio
from dataclasses import asdict

from lite3.sdk import Maintenance


async def maintain(profile, action, password, progress):
    loop = asyncio.get_running_loop()
    service = Maintenance(
        profile,
        password=password,
        interactive=False,
        progress=lambda step: loop.call_soon_threadsafe(progress, step.message),
    )
    if action == 'inspect':
        current = asdict(await service.inspect())
        selected = await service.payload()
        current['build_id'] = selected.build_id
        current['data']['payload'] = selected._asdict()
        return current
    if action not in ('install', 'upgrade', 'status', 'logs', 'doctor', 'restart', 'rollback'):
        raise ValueError('Unknown maintenance operation.')
    return asdict(await getattr(service, action)())
