"""Test environment and shared process fixtures."""

from __future__ import annotations

import os
import platform
import signal
import subprocess
import tempfile
import time
from contextlib import suppress

import pytest


def _is_wsl() -> bool:
    release = platform.release().lower()
    version = platform.version().lower()
    return "microsoft" in release or "microsoft" in version


if _is_wsl() and os.path.isdir("/tmp"):
    os.environ["TMPDIR"] = "/tmp"
    os.environ["TEMP"] = "/tmp"
    os.environ["TMP"] = "/tmp"
    tempfile.tempdir = "/tmp"


@pytest.fixture
def launch_group_when_ready():
    """Start real child work before starting the timeout under test."""
    popen = subprocess.Popen

    def wait_for_launch(ready):
        def launch(*args, **kwargs):
            assert kwargs.get("start_new_session"), "The fixture needs its own process group"
            process = popen(*args, **kwargs)
            deadline = time.monotonic() + 5
            try:
                while not ready.is_file():
                    if process.poll() is not None:
                        assert ready.is_file(), "The leader exited before its child started"
                        break
                    assert time.monotonic() < deadline, "The fixture child did not start"
                    time.sleep(0.005)
            except BaseException:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
                raise
            return process

        return launch

    return wait_for_launch


@pytest.fixture(autouse=True)
def restore_signal_handlers():
    # Supervisor.run installs process-wide handlers, including on error paths.
    handlers = {
        signum: signal.getsignal(signum)
        for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGUSR1")
        if (signum := getattr(signal, name, None)) is not None
    }
    yield
    for signum, handler in handlers.items():
        signal.signal(signum, handler)
