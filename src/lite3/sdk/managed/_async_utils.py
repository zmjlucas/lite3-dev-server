"""Async helpers shared by managed action and observation lifetimes."""
import asyncio
from typing import Any, Optional


async def drain(pending: 'asyncio.Future[Any]') -> Optional[asyncio.CancelledError]:
    """Wait through repeated cancellation and retrieve any worker error."""
    settled: 'asyncio.Future[None]' = asyncio.get_running_loop().create_future()

    def completed(worker: 'asyncio.Future[Any]') -> None:
        if not settled.done():
            settled.set_result(None)

    pending.add_done_callback(completed)
    cancelled = None
    try:
        while not pending.done():
            try:
                await asyncio.shield(settled)
            except asyncio.CancelledError as error:
                cancelled = cancelled or error
    finally:
        pending.remove_done_callback(completed)
    if not pending.cancelled():
        pending.exception()
    return cancelled
