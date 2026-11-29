import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import pytest


@contextmanager
def process(module, log_path, *args):
    env = os.environ | {"PYTHONPATH": str(Path("apps/tracker/src").resolve())}
    with log_path.open("w", encoding="utf-8") as log_file:
        child = subprocess.Popen(
            [sys.executable, "-m", module, *args],
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=4)


def wait_until(predicate, *children, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        assert all(child.poll() is None for child in children), (
            "A background process exited"
        )
        if predicate():
            return
        time.sleep(0.1)
    pytest.fail("Background work did not reach the expected state")
