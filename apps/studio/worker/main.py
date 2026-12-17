"""One async SDK session per Studio worker. Pipe I/O runs outside the event loop."""

import asyncio
from dataclasses import asdict, is_dataclass
from pathlib import Path
import json
import sys
import time

from .session import Session


def encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError('Unsupported value: ' + type(value).__name__)


async def serve(input_stream, output):
    # The camera pipeline only needs the latest frame for each subscribed source.
    queue = asyncio.Queue()
    frames = {}

    def emit(binary=None, **msg):
        media = msg.get('media')
        if media is None:
            queue.put_nowait(msg)
        else:
            if media not in frames:
                queue.put_nowait(media)
            frames[media] = (msg, binary)

    def write(msg, binary):
        if binary is not None:
            msg['bytes'] = len(binary)
        output.write(json.dumps(msg, default=encode, allow_nan=False, separators=(',', ':')).encode() + b'\n')
        if binary:
            output.write(binary)
        output.flush()

    async def send():
        sequence = 0
        while (item := await queue.get()) is not None:
            msg, binary = frames.pop(item) if isinstance(item, str) else (item, None)
            sequence += 1
            msg.update(source='worker', event_id=sequence, timestamp_ns=time.time_ns())
            await asyncio.to_thread(write, msg, binary)

    session = await asyncio.to_thread(Session, emit)
    writer = asyncio.create_task(send())
    monitor = asyncio.create_task(session.monitor())
    pending = set()

    async def request(message):
        identity, method = message['request_id'], message['method']
        try:
            result = await session.handle(method, message['params'])
            emit(request_id=identity, data=result)
        except Exception as error:
            emit(request_id=identity, error=str(error))
        finally:
            if method not in ('state', 'subscribe', 'unsubscribe', 'preview'):
                session.update()

    shutdown = None
    try:
        while line := await asyncio.to_thread(input_stream.readline):
            message = json.loads(line)
            if message['method'] == 'shutdown':
                shutdown = message['request_id']
                break
            task = asyncio.create_task(request(message))
            pending.add(task)
            task.add_done_callback(pending.discard)
    finally:
        monitor.cancel()
        for task in pending:
            task.cancel()
        await asyncio.gather(monitor, *pending, return_exceptions=True)
        try:
            await session.shutdown()
            if shutdown is not None:
                emit(request_id=shutdown, data=True)
        except Exception as error:
            if shutdown is None:
                raise
            emit(request_id=shutdown, error=str(error))
        finally:
            queue.put_nowait(None)
            await writer


if __name__ == '__main__':
    pipe = sys.stdout.buffer
    sys.stdout = sys.stderr
    asyncio.run(serve(sys.stdin.buffer, pipe))
