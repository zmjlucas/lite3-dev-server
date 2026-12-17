"""Exercise the production worker entry point with real IPC and no device connection."""

import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Timer


def test_disconnected_worker_starts_edits_and_closes(tmp_path):
    environment = dict(os.environ, LITE3_PROFILES=str(tmp_path / "profiles.json"))
    process = subprocess.Popen(
        [sys.executable, "-B", "-m", "apps.studio.worker.main"],
        cwd=Path(__file__).resolve().parents[3],
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    deadline = Timer(15, process.kill)
    deadline.start()
    try:

        def request(identity, method, **params):
            process.stdin.write(json.dumps(dict(request_id=identity, method=method, params=params)) + "\n")
            process.stdin.flush()
            for line in process.stdout:
                item = json.loads(line)
                if item.get("request_id") == identity:
                    assert "error" not in item, item
                    return item["data"]
            raise AssertionError("Worker closed without a response")

        state = request(1, "state")
        assert not state["connected"] and not state["controlling"]
        document = dict(version=1, steps=[dict(method="wait", args=dict(seconds=1))])
        request(2, "files", op="edit", data=document)
        changed = request(3, "state")
        assert changed["modified"] and changed["sequence"]["steps"] == document["steps"]
        assert request(4, "shutdown")
        assert process.wait(5) == 0
    finally:
        deadline.cancel()
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdin.close()
        process.stdout.close()
