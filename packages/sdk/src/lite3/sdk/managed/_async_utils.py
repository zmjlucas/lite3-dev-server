"""Async helpers shared by managed action and observation lifetimes."""
import asyncio
from typing import Any, Callable, Optional, ParamSpec, TypeVar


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


_P = ParamSpec('_P')
_R = TypeVar('_R')


async def run_blocking(operation: Callable[_P, _R], *args: _P.args, **kwargs: _P.kwargs) -> _R:
    """Let the worker release its resources before propagating cancellation."""
    pending = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError as cancelled:
        await drain(pending)
        if not pending.cancelled() and (error := pending.exception()) is not None:
            raise cancelled from error
        raise
