"""Own the Ollama subprocess until the fleet cycle closes its pipe or dies.

Run in an isolated interpreter with the standard library only. The parent passes
a checked executable descriptor and holds the only write end of stdin. This
guard never accepts a command, shutdown PID or signal from a client.
"""

import os
import select
import signal
import subprocess
import sys
import time
from contextlib import suppress
from tempfile import TemporaryDirectory


def _exited(pid: int) -> bool:
    # Keep the group leader unreaped until all group signals have been sent.
    # This prevents PID reuse even when the daemon exits before its runners.
    if sys.platform != "linux":
        raise RuntimeError("managed Ollama requires Linux")
    return os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


def _serve(descriptor: int, executable: str) -> int:
    with TemporaryDirectory(prefix="neuromast-ollama-") as home:
        child = subprocess.Popen(
            [executable, "serve"],
            executable=f"/proc/self/fd/{descriptor}",
            pass_fds=(descriptor,),
            cwd=home,
            env={**os.environ, "HOME": home, "TMPDIR": home},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            umask=0o077,
        )
        try:
            os.write(1, f"{child.pid}\n".encode())
            while not select.select([0], [], [], 0.2)[0]:
                if _exited(child.pid):
                    return 2  # Daemon exited early. The finally block still performs cleanup.
            return 0
        finally:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
            deadline = time.monotonic() + 2
            while not _exited(child.pid) and time.monotonic() < deadline:
                time.sleep(0.02)
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()


if __name__ == "__main__":
    sys.exit(_serve(int(sys.argv[1]), sys.argv[2]))
