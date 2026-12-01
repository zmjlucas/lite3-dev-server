"""Async helpers shared by managed action and observation lifetimes."""
import asyncio
from typing import TypeVar


_Result = TypeVar('_Result')


async def drain(pending: 'asyncio.Future[_Result]') -> bool:
    """Wait through repeated cancellation and retrieve any worker error."""
    settled: 'asyncio.Future[None]' = asyncio.get_running_loop().create_future()

    def completed(worker: 'asyncio.Future[_Result]') -> None:
        if not settled.done():
            settled.set_result(None)

    pending.add_done_callback(completed)
    cancelled = False
    try:
        while not pending.done():
            try:
                await asyncio.shield(settled)
            except asyncio.CancelledError:
                cancelled = True
    finally:
        pending.remove_done_callback(completed)
    if not pending.cancelled():
        pending.exception()
    return cancelled
