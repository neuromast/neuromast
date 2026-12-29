"""One approved cycle may start, check and stop an owner-pinned Ollama runtime.

A fleet worker never adopts an existing process. A separate guard owns the
whole process group and tears it down even when the worker is killed. No PID is
saved in an inventory, the event journal or any file used to control a process.
"""

import hashlib
import http.client
import os
import select
import shutil
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import Self

from .models import Ollama
from .schema import Host, ManagedOllama, Model, Obj

_REMEDIES = {
    "managed_linux_required": "use Linux with procfs or an external Ollama service",
    "managed_binary_unavailable": "check the owner-installed executable and its permissions",
    "managed_binary_changed": "verify the installed binary and review its digest again",
    "managed_cache_unavailable": "provide a writable model directory controlled by this account",
    "managed_cache_invalid": "check the local model cache and its permissions",
    "managed_pin_changed": "compare the cached model manifest with the registered digest",
    "managed_disk_low": "free space on the model volume or review the minimum free space",
    "managed_port_busy": "choose an unused loopback port and review the new plan",
    "managed_start_failed": "check the local Ollama build, libraries and host compatibility",
    "managed_start_timeout": "check startup locally or review the startup timeout",
    "managed_listener_unverified": "check procfs access and the dedicated loopback listener",
    "managed_runtime_lost": "check available memory and the runtime installation",
    "managed_request_timeout": "check runtime capacity, weight size and GPU availability",
    "managed_api_unavailable": "check the local API and the installed model",
    "managed_cancelled": "check whether this revision is still active and approved",
    "managed_stop_unconfirmed": "inspect the local runtime before another deployment",
}


class ManagedError(ValueError):
    """A public reason code and operator guidance independent of process output."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.next = _REMEDIES[reason]


@contextmanager
def _executable(spec: ManagedOllama) -> Generator[int]:
    """Hash and execute one file description. A path replacement cannot redirect exec."""
    if sys.platform != "linux" or not Path("/proc/self/fd").is_dir():
        raise ManagedError("managed_linux_required")
    try:
        fd = os.open(spec.executable, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError as error:
        raise ManagedError("managed_binary_unavailable") from error
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or not info.st_mode & 0o111
            or info.st_mode & 0o6022
            or info.st_uid not in (0, os.geteuid())
            or not 0 < info.st_size <= 512 * 1024**2
            or not os.access(f"/proc/self/fd/{fd}", os.X_OK)
        ):
            raise ManagedError("managed_binary_unavailable")
        os.set_blocking(fd, True)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        if "sha256:" + sha != spec.digest:
            raise ManagedError("managed_binary_changed")
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


def _storage(spec: ManagedOllama) -> int:
    try:
        info = Path(spec.models_dir).lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or not os.access(spec.models_dir, os.R_OK | os.W_OK | os.X_OK)
        ):
            raise ManagedError("managed_cache_unavailable")
        available = shutil.disk_usage(spec.models_dir).free // (1024**2)
    except OSError as error:
        raise ManagedError("managed_cache_unavailable") from error
    if available < spec.min_free_mib:
        raise ManagedError("managed_disk_low")
    return available


def _free_port(port: int) -> None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            # TIME_WAIT from our previous cycle is fine. An existing listener is not.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    except OSError as error:
        raise ManagedError("managed_port_busy") from error


def check_host(host: Host) -> int:
    """Check readiness without running an executable or contacting a service."""
    spec = host.managed_ollama
    assert spec
    with _executable(spec):
        _free_port(host.ollama_port)
        return _storage(spec)


def cached(spec: ManagedOllama, model: Model) -> bool:
    """Check the local manifest in the v2 or legacy library. The daemon rechecks at use."""
    name, _, tag = model.tag.partition(":")
    root = Path(spec.models_dir)
    for library in ("manifests-v2/ollama.com/library", "manifests/registry.ollama.ai/library"):
        path = root / library / name / tag
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            raise ManagedError("managed_cache_invalid") from error
        try:
            target = path.resolve(strict=True)
            if not target.is_relative_to(root.resolve()) or not target.is_file():
                raise ManagedError("managed_cache_invalid")
            with target.open("rb") as stream:
                manifest = stream.read(131073)
        except (OSError, RuntimeError) as error:
            raise ManagedError("managed_cache_invalid") from error
        if len(manifest) > 131072 or hashlib.sha256(manifest).hexdigest() != model.sha256:
            raise ManagedError("managed_pin_changed")
        return True
    return False


def _owns_listener(pid: int, port: int) -> bool:
    """Require our child to own the unique listening socket on this loopback port."""
    process = Path("/proc") / str(pid)
    address = f"{int.from_bytes(socket.inet_aton('127.0.0.1'), sys.byteorder):08X}:{port:04X}"
    try:
        with (process / "net/tcp").open() as entries:
            rows = (line.split() for line in entries)
            matches = [r[9] for r in rows if len(r) > 9 and r[1] == address and r[3] == "0A"]
        if len(matches) != 1:
            return False
        target = f"socket:[{matches[0]}]"
        for descriptor in (process / "fd").iterdir():
            with suppress(FileNotFoundError):
                if os.readlink(descriptor) == target:
                    return True
    except OSError as error:
        raise ManagedError("managed_listener_unverified") from error
    return False


class _Lease(Ollama):
    def __init__(self, host: Host, current: Callable[[], bool]):
        super().__init__(host.ollama_port)
        assert host.managed_ollama
        self.spec = host.managed_ollama
        self._current = current
        self._guard: subprocess.Popen[bytes] | None = None
        self._pid = 0
        self._startup: float | None = None
        self._stages: list[str] = []
        self._responses: dict[str, int] = {}
        self._worker = ThreadPoolExecutor(max_workers=1)
        self.report: Obj = {
            "runtime": "ollama",
            "digest": self.spec.digest,
            "stages": self._stages,
            "responses": self._responses,
        }

    def _record(self, error: ManagedError) -> None:
        self.report.update(reason=str(error), next=error.next)

    def _check(self) -> None:
        if not self._current():
            raise ManagedError("managed_cancelled")
        if self._startup is not None and time.monotonic() >= self._startup:
            raise ManagedError("managed_start_timeout")
        if self._guard is not None and self._guard.poll() is not None:
            raise ManagedError(
                "managed_start_failed" if self._startup is not None else "managed_runtime_lost"
            )

    def start(self) -> None:
        try:
            self._check()
            with _executable(self.spec) as fd:
                self._stages.append("binary_verified")
                self.report["free_mib"] = _storage(self.spec)
                self._stages.append("storage_checked")
                _free_port(self.port)
                self._check()
                self._startup = time.monotonic() + self.spec.startup_timeout_s
                self._spawn(fd)
            self.tags()
            self._startup = None
            self._stages.append("ready")
        except ManagedError as error:
            self._record(error)
            raise
        except (OSError, ValueError) as error:
            failure = ManagedError("managed_start_failed")
            self._record(failure)
            raise failure from error

    def _spawn(self, fd: int) -> None:
        helper = Path(__file__).with_name("_ollama_guard.py")
        self._guard = subprocess.Popen(
            [sys.executable, "-I", "-S", str(helper), str(fd), self.spec.executable],
            pass_fds=(fd,),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={
                "PATH": os.defpath,
                "LANG": "C.UTF-8",
                "OLLAMA_HOST": f"127.0.0.1:{self.port}",
                "OLLAMA_MODELS": self.spec.models_dir,
                "OLLAMA_NO_CLOUD": "1",
                "OLLAMA_NOPRUNE": "1",
                "OLLAMA_NUM_PARALLEL": "1",
                "OLLAMA_MAX_LOADED_MODELS": "1",
            },
        )
        sender = self._guard.stdout
        assert sender
        while not select.select([sender], [], [], 0.1)[0]:
            self._check()
        self._pid = int(sender.readline(32))
        self._stages.append("started")
        while True:
            self._check()
            if _owns_listener(self._pid, self.port):
                return
            time.sleep(0.05)

    def _connection(self, timeout: int) -> http.client.HTTPConnection:
        # Check listener ownership after connect and before sending even a model tag.
        connection = super()._connection(timeout)
        try:
            connection.connect()
            if not _owns_listener(self._pid, self.port):
                raise ManagedError("managed_listener_unverified")
        except BaseException:
            connection.close()
            raise
        return connection

    def _api(self, path: str, body: Obj | None = None, timeout: int = 10) -> Obj:
        # Only the caller thread may read the SQLite permission snapshot. Keep it
        # responsive during a long pull or inference. Closing the guard interrupts I/O.
        try:
            self._check()
            deadline = time.monotonic() + timeout
            future = self._worker.submit(super()._api, path, body, timeout)
            while not future.done():
                wait([future], timeout=0.1)
                self._check()
                if time.monotonic() >= deadline:
                    raise ManagedError("managed_request_timeout")
            reply = future.result()
            self._responses[path] = self._responses.get(path, 0) + 1
            return reply
        except ManagedError as error:
            self._record(error)
            self.close()
            raise
        except (OSError, ValueError):
            self._record(ManagedError("managed_api_unavailable"))
            raise

    def close(self) -> None:
        guard = self._guard
        try:
            if guard is not None:
                assert guard.stdin and guard.stdout
                guard.stdin.close()
                guard.stdout.close()
                code = guard.wait(timeout=6)
                if self._pid and code not in (0, 2):
                    raise OSError("unconfirmed runtime shutdown")
                if self._pid:
                    self._stages.append("stopped")
                self._guard = None
        except (OSError, subprocess.TimeoutExpired) as error:
            failure = ManagedError("managed_stop_unconfirmed")
            self._record(failure)
            raise failure from error
        finally:
            self._worker.shutdown(wait=False, cancel_futures=True)


class Runtimes:
    """Reuse one verified managed runtime per port within a single approved cycle."""

    def __init__(self, current: Callable[[], bool]):
        self._current = current
        self._leases: dict[int, _Lease] = {}
        self._stack = ExitStack()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self._stack.close()

    def client(self, host: Host) -> Ollama:
        if host.managed_ollama is None:
            return Ollama(host.ollama_port, current=self._current)
        port = host.ollama_port
        if port not in self._leases:
            lease = _Lease(host, self._current)
            self._leases[port] = lease
            self._stack.callback(lease.close)
            lease.start()
        lease = self._leases[port]
        if "ready" not in lease.report["stages"] or "stopped" in lease.report["stages"]:
            raise ManagedError(lease.report.get("reason", "managed_runtime_lost"))
        return lease

    def report(self) -> list[Obj]:
        return [lease.report for lease in self._leases.values()]
