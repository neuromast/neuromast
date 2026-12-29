"""Run a parent-loss test in its own Linux process, reaping every adopted child."""

import ctypes
import os
import signal
import subprocess
import sys
import time


def witnessed(script: str, *args: str, adopted: int, parent_exit: int = 0, stdin: str = "") -> str:
    """Keep subreaper state out of pytest and avoid relying on the container's PID 1."""
    result = subprocess.run(
        [sys.executable, __file__, str(adopted), str(parent_exit), script, *args],
        input=stdin,
        text=True,
        capture_output=True,
        start_new_session=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _collect() -> list[int]:
    statuses: list[int] = []
    deadline = time.monotonic() + 10
    overdue = False
    while True:
        try:
            pid, state = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            assert not overdue, "a test child did not shut down on parent exit"
            return statuses
        if pid:
            statuses.append(os.waitstatus_to_exitcode(state))
        elif time.monotonic() < deadline:
            time.sleep(0.02)
        else:
            # A regression must not leave a simulator running. This witness
            # leads a fresh session containing only its own test processes.
            assert not overdue and os.getsid(0) == os.getpid()
            overdue = True
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            os.killpg(os.getpid(), signal.SIGTERM)
            deadline = time.monotonic() + 5


if __name__ == "__main__":
    # PR_SET_CHILD_SUBREAPER, private to this process.
    assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
    try:
        test = subprocess.run([sys.executable, "-c", *sys.argv[3:]], timeout=40)
    finally:
        exits = _collect()
    assert test.returncode == int(sys.argv[2]), test.returncode
    assert exits == [0] * int(sys.argv[1]), exits
