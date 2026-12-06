"""Real-process regression checks for the translated supervisor lifecycle."""

import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from server_runtime.constants import RuntimeSettings
from server_runtime import proton, supervisor
from server_runtime.supervisor import ServerSupervisor
from server_runtime.translation import ExecutionContext


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Translated images use Linux process groups")


def test_translated_stop_waits_for_graceful_child_after_leader_exit(monkeypatch, tmp_path, launch_group_when_ready):
    ready = tmp_path / "ready"
    child_pid = tmp_path / "child.pid"
    released = tmp_path / "released"
    stopped = tmp_path / "stopped"
    child = tmp_path / "child.py"
    child.write_text(
        "import os, pathlib, signal, sys, time\n"
        "def stop(sig, frame):\n"
        f"    while not pathlib.Path({str(released)!r}).exists():\n"
        "        time.sleep(0.005)\n"
        f"    pathlib.Path({str(stopped)!r}).write_text('saved')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(os.getpid()))\n"
        f"pathlib.Path({str(ready)!r}).touch()\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    owner = ServerSupervisor(RuntimeSettings.from_env({"ASA_TRANSLATOR_MODE": "none"}), logging.getLogger("graceful-test"))
    owner.execution_context = replace(owner.execution_context, translator_mode="fex")
    launch = launch_group_when_ready(ready)
    leader = launch(
        [sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen([sys.executable, sys.argv[1]]); time.sleep(60)", str(child)],
        start_new_session=True,
    )
    try:
        pid = int(child_pid.read_text())
        leader_exited = False

        def wait_for_shutdown_progress(_seconds):
            nonlocal leader_exited
            if not leader_exited:
                leader.wait(timeout=5)
                assert is_running(pid), "The child must still be running after the leader exits"
                leader_exited = True
                return
            # The supervisor must poll again after reaping the leader before
            # the child can complete its graceful shutdown.
            released.touch()
            wait_for_exit(pid)

        monkeypatch.setattr(supervisor, "time", SimpleNamespace(time=time.monotonic, sleep=wait_for_shutdown_progress))
        owner._stop_server_process(leader)
        assert stopped.read_text() == "saved", "Cleanup interrupted the child's graceful shutdown"
        leader.wait(timeout=5)
    finally:
        try:
            os.killpg(leader.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        leader.wait(timeout=5)


def is_running(pid):
    try:
        state = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return False
    return state != "Z"


def wait_for_exit(pid):
    deadline = time.monotonic() + 2
    while is_running(pid):
        assert time.monotonic() < deadline, f"Fixture process {pid} survived cleanup"
        time.sleep(0.005)


def write_stubborn_process_group(launcher, child_pid, *, leader_exits_first=False):
    launcher.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print(\"ready\", flush=True); time.sleep(60)'], stdout=subprocess.PIPE, text=True)\n"
        "assert child.stdout.readline() == 'ready\\n'\n"
        f"ready = pathlib.Path({str(child_pid)!r})\n"
        "pending = ready.with_suffix('.tmp')\n"
        "pending.write_text(str(child.pid))\n"
        "pending.replace(ready)\n"
        + ("" if leader_exits_first else "time.sleep(60)\n"),
        encoding="utf-8",
    )
    launcher.chmod(0o755)


def test_wine_session_request_timeout_does_not_leave_helper_children(monkeypatch, tmp_path, launch_group_when_ready):
    child_pid = tmp_path / "request-child.pid"
    directory = tmp_path / "fixture"
    directory.mkdir()
    write_stubborn_process_group(directory / "proton", child_pid)
    monkeypatch.setattr(proton, "STEAM_COMPAT_DIR", str(tmp_path))
    monkeypatch.setattr(proton, "PROTON_SHUTDOWN_TIMEOUT", 0.05)
    monkeypatch.setattr(proton.subprocess, "Popen", launch_group_when_ready(child_pid))
    context = ExecutionContext(
        architecture="amd64", translator_mode="fex", runner_prefix=("/bin/sh", "-c"),
        wraps_with_shell=True, probe_timeout=20,
    )
    try:
        with pytest.raises(RuntimeError, match=r"Graceful.*timed out after 0\.05s"):
            proton.end_proton_session("fixture", context, dict(os.environ), logging.getLogger("wine-request-timeout"))
        wait_for_exit(int(child_pid.read_text()))
    finally:
        if child_pid.exists():
            pid = int(child_pid.read_text())
            if is_running(pid):
                os.kill(pid, signal.SIGKILL)


@pytest.mark.parametrize("leader_exits_first", [False, True])
def test_translated_cleanup_stops_children_even_after_leader_exit(
    monkeypatch, tmp_path, leader_exits_first, launch_group_when_ready
):
    child_pid = tmp_path / "child.pid"
    leader = tmp_path / "leader.py"
    # The child ignores SIGTERM so cleanup must escalate even if the leader
    # exits first. It inherits the leader's new process group.
    write_stubborn_process_group(leader, child_pid, leader_exits_first=leader_exits_first)
    owner = ServerSupervisor(
        RuntimeSettings.from_env({"ASA_TRANSLATOR_MODE": "none", "ASA_SHUTDOWN_TIMEOUT": "1"}),
        logging.getLogger("process-test"),
    )
    owner.execution_context = replace(owner.execution_context, translator_mode="fex")
    monkeypatch.setattr("server_runtime.supervisor.PID_FILE", str(tmp_path / "server.pid"))
    launch = launch_group_when_ready(child_pid)
    process = launch([sys.executable, str(leader)], start_new_session=True)
    owner.server_process = process
    try:
        pid = int(child_pid.read_text())
        if leader_exits_first:
            process.wait(timeout=5)
        else:
            now = iter((0, 0, 1))
            monkeypatch.setattr(supervisor, "time", SimpleNamespace(time=lambda: next(now), sleep=lambda _: None))
            owner._stop_server_process(process)
            wait_for_exit(pid)
        owner._cleanup_after_run()
        process.wait(timeout=5)
        wait_for_exit(pid)
    finally:
        # Keep a failing regression test from leaking its own fixture processes.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
