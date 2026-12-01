# Errors, diagnostics, and logging

Control and camera clients report the original failure through `DevClientError`, `CameraClientError`, or a managed action's `reason`. HTTP status and error codes remain available on the corresponding exception. The `lite3-control` command prints its result as JSON on stdout and sends logs to stderr.

When an HTTP connection is refused, times out, loses its network connection, or fails name resolution, the SDK logs a diagnosis to stderr. It suggests checking the service and network route, and includes an SSH tunnel command for USB hotspot setups. The message is queued when the connection fails. Managed calls give pending diagnostics up to 50 ms to appear after cleanup. Concurrent writes to stderr can interleave with a traceback. The diagnosis is a possible explanation based on the exception; the SDK does not inspect the network route or start a tunnel.

The diagnostic's SSH command is an example using `ysc@192.168.1.103` and the jump host `ysc@192.168.2.1`. Replace these with the SSH account and addresses for your setup. Keep the tunnel terminal open. The launcher chooses the route automatically on macOS; `--jump USER@GATEWAY_IP` is available when a jump host is needed. Configure the client to use `http://127.0.0.1:18080` while using that tunnel.

A server rejection, such as a posture or lease conflict, retains the server's reason and does not trigger SSH advice. Response validation and TLS certificate failures also keep their own errors.

## Log output

By default, warning and error logs go to stderr. On interactive terminals, diagnostic warning lines are yellow and their suggested solutions are green; redirected output is plain text. Set `NO_COLOR=1` to disable automatic colors. Suspicious arm angles use the same colors and remain Python `UserWarning` instances, so warning filters and capture continue to apply. Applications that configure their own warning formatter or handler control how those warnings are displayed.

To see HTTP request events while developing:

```python
import logging
from lite3_dev_server import configure_logging

configure_logging(level=logging.DEBUG)  # INFO, WARNING, and ERROR are also supported
```

`configure_logging(level=logging.ERROR)` hides warning-level diagnoses. To explicitly control color, pass `color=True` or `color=False`; the default `color=None` detects the terminal. Request bodies and lease tokens are excluded from SDK request logs.

The SDK uses standard Python loggers under `lite3_dev_server`. If your application already configures logging, its handlers receive SDK logs without adding a second default output. `configure_logging` instead enables the SDK's own stderr handler and sets its level without changing the root logger. Install your own handlers on `logging.getLogger("lite3_dev_server")` if your application needs a different format or destination.

SDK log handlers run on a background worker so a slow or broken handler cannot delay control and cleanup requests. The queues are bounded; if a handler cannot keep up, later messages may be dropped. Warnings have their own queue, separate from debug messages. At normal process exit the SDK briefly waits for pending logs. To wait explicitly, for example before closing a redirected stderr stream, call `flush_logging(timeout=1.0)`. It returns `True` when pending messages have been delivered and `False` on timeout.

A custom logging handler that blocks indefinitely can still prevent Python’s standard logging shutdown from completing. Use bounded I/O in application handlers.
