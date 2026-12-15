"""Framed stdout for Studio. EOF terminates the client and its renewals."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, is_dataclass
from pathlib import Path
import json
import sys
import threading
import time

from .session import Session


def encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError('Unsupported value: ' + type(value).__name__)


def main():
    output = sys.stdout.buffer
    sys.stdout = sys.stderr
    lock = threading.Lock()
    sequence = 0

    def emit(binary=None, **msg):
        nonlocal sequence
        with lock:
            sequence += 1
            msg.update(source='worker', event_id=sequence, timestamp_ns=time.time_ns())
            if binary is not None:
                msg['bytes'] = len(binary)
            data = json.dumps(msg, default=encode, allow_nan=False, separators=(',', ':')).encode() + b'\n'
            output.write(data)
            if binary:
                output.write(binary)
            output.flush()

    session = Session(emit)

    def request(message):
        identity, method = message['request_id'], message['method']
        try:
            result = session.handle(method, message['params'])
            emit(request_id=identity, data=result)
        except Exception as error:
            emit(request_id=identity, error=str(error))
        finally:
            if method not in ('state', 'subscribe', 'unsubscribe', 'preview'):
                session.update()

    threading.Thread(target=session.monitor, daemon=True).start()
    with ThreadPoolExecutor(max_workers=8) as workers:
        try:
            for line in sys.stdin.buffer:
                msg = json.loads(line)
                if msg['method'] == 'shutdown':
                    try:
                        session.shutdown()
                    except Exception as error:
                        emit(request_id=msg['request_id'], error=str(error))
                    else:
                        emit(request_id=msg['request_id'], data=True)
                    return
                workers.submit(request, msg)
        finally:
            if not session.closed.is_set():
                session.shutdown()


if __name__ == '__main__':
    main()
