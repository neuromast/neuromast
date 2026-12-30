"""One bounded page per consumer. Persist the cursor and delivery together before output."""

import fcntl
import hashlib
import json
import os
import stat
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from uuid import uuid4

from pydantic import Field, model_validator

from neuromast.fleet.schema import Revision, Spec, decode

Id = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Cursor = Annotated[str, Field(pattern=r"^j[0-9]{1,20}$")]
Note = Literal["wake", "blind", "approval_needed", "summary"]
Health = Literal["idle", "healthy", "stopped", "blocked", "degraded", "unconfirmed"]


class Signal(Spec):
    """Only information needed to notice a transition. No sensors, text or prompts."""

    health: Health
    watching: bool
    active: Revision | None
    condition: Literal["unknown", "true", "false"] | None


class FleetWake(Spec):
    id: Id
    kind: Literal["fleet"] = "fleet"
    current: Signal


class NotesWake(Spec):
    id: Id
    kind: Literal["notes"] = "notes"
    kinds: list[Note] = Field(max_length=25)
    gap: bool
    more: bool


Wake = FleetWake | NotesWake


class Turn(Spec):
    """Latest attempt in this inbox. Only a runner may report completion."""

    id: Id
    runner_sha256: Digest
    started_ms: int = Field(ge=0)
    outcome: Literal["unconfirmed", "completed", "owner_confirmed", "abandoned"]
    finished_ms: int | None = Field(default=None, ge=0)


class Checkpoint(Spec):
    version: Literal[1, 2] = 1
    source: Digest
    cursor: Cursor | None = None
    signal: Signal | None = None
    pending: Wake | None = None
    turn: Turn | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.version == 1 and self.turn is not None:
            raise ValueError("wrong checkpoint version")
        if self.turn:
            uncertain = self.turn.outcome == "unconfirmed"
            same_id = self.pending is not None and self.pending.id == self.turn.id
            if uncertain != same_id or uncertain != (self.turn.finished_ms is None):
                raise ValueError("inconsistent turn and delivery")
        if (self.cursor is None) == (self.signal is None):
            raise ValueError("expected one source")
        if isinstance(self.pending, NotesWake) and self.cursor is None:
            raise ValueError("wrong note source")
        if isinstance(self.pending, FleetWake) and self.pending.current != self.signal:
            raise ValueError("wrong fleet source")
        return self


def identity(*parts: str | None) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class Inbox:
    def __init__(self, fd: int):
        self.fd = fd
        self._turns = False
        self.saved: Checkpoint | None = None
        try:
            with open("state.json", "rb", opener=self._open) as stream:
                raw = stream.read(8193)
            if len(raw) > 8192:
                raise ValueError("oversize")
            self.saved = Checkpoint.model_validate(decode(raw))
        except FileNotFoundError:
            pass
        except ValueError:
            raise ValueError(
                "invalid wake checkpoint, preserve it and inspect the source"
            ) from None

    def _open(self, name: str, flags: int) -> int:
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        info = os.fstat(fd)
        if not info.st_nlink:
            # A receipt reader can race a checkpoint replacement. Reopen once.
            os.close(fd)
            fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
            info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            os.close(fd)
            raise PermissionError("check the owner and permissions of state.json")
        return fd

    @property
    def pending(self) -> Wake | None:
        return self.saved.pending if self.saved else None

    @property
    def turn(self) -> Turn | None:
        return self.saved.turn if self.saved else None

    def require_settled(self) -> None:
        if self.turn and self.turn.outcome == "unconfirmed":
            raise ValueError("unconfirmed turn, check agent receipt and resolve locally")

    def for_turns(self) -> None:
        """A queued delivery may already have reached an external consumer."""
        self.require_settled()
        if self.saved and self.saved.version == 1 and self.pending:
            raise ValueError("pending queue delivery, reconcile with the original receiver first")
        self._turns = True

    def require_queue(self) -> None:
        if self._turns or (self.saved and self.saved.version == 2):
            raise ValueError("this inbox belongs to agent run, check agent receipt")

    def bind(self, source: str) -> None:
        if self.saved and self.saved.source != source:
            raise ValueError("this inbox belongs to a different source or filter, use another")

    def save(self, state: Checkpoint) -> None:
        """Advance a source without discarding its latest attempt."""
        self.require_settled()
        if self._turns:
            state = state.model_copy(update={"version": 2, "turn": self.turn})
        else:
            self.require_queue()
        self._store(state)

    def _store(self, state: Checkpoint) -> None:
        self.bind(state.source)
        if state == self.saved:
            return
        name = ".next-" + uuid4().hex
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, 0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                # Keep ordinary wait/ack checkpoints readable by earlier clients.
                stream.write(
                    state.model_dump_json(exclude=None if state.version == 2 else {"turn"})
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, "state.json", src_dir_fd=self.fd, dst_dir_fd=self.fd)
            os.fsync(self.fd)
            self.saved = state
        finally:
            with suppress(FileNotFoundError):
                os.unlink(name, dir_fd=self.fd)

    def ack(self, delivery: str) -> dict[str, str]:
        if not self.saved or not self.pending or self.pending.id != delivery:
            raise ValueError("no matching wake, check agent pending before acknowledging")
        self.save(self.saved.model_copy(update={"pending": None}))
        return {"accepted": delivery}

    def begin(self, runner_sha256: str) -> None:
        self.require_settled()
        if not self._turns or not self.saved or not self.pending:
            raise ValueError("no pending wake")
        turn = Turn(
            id=self.pending.id,
            runner_sha256=runner_sha256,
            started_ms=time.time_ns() // 1_000_000,
            outcome="unconfirmed",
        )
        self._store(self.saved.model_copy(update={"version": 2, "turn": turn}))

    def finish(
        self, delivery: str, outcome: Literal["completed", "owner_confirmed", "abandoned"]
    ) -> Turn:
        if (
            not self.saved
            or not self.turn
            or self.turn.outcome != "unconfirmed"
            or self.turn.id != delivery
        ):
            raise ValueError("no matching unconfirmed turn, check agent receipt")
        result = self.turn.model_copy(
            update={"outcome": outcome, "finished_ms": time.time_ns() // 1_000_000}
        )
        # A crash must leave either the unresolved attempt or the receipt and new cursor.
        self._store(self.saved.model_copy(update={"pending": None, "turn": result}))
        return result


@contextmanager
def _directory(directory: Path) -> Generator[int]:
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError("use an owner-only inbox directory with mode 0700")
        yield fd
    finally:
        os.close(fd)


def turn_snapshot(directory: Path) -> tuple[Turn | None, str | None]:
    """Read the last attempt and any unstarted wake ID from the same checkpoint."""
    with _directory(directory) as fd:
        state = Inbox(fd).saved
    if not state or state.version != 2:
        return None, None
    # An unconfirmed attempt retains its own wake until it is settled.
    if state.pending and (not state.turn or state.turn.id != state.pending.id):
        return state.turn, state.pending.id
    return state.turn, None


def latest(directory: Path) -> Turn | None:
    """Read one atomically published checkpoint even while a runner is active."""
    return turn_snapshot(directory)[0]


@contextmanager
def locked(directory: Path) -> Generator[Inbox]:
    """A single process owns a consumer's cursor until dispatch, including any receiver call."""
    if not directory.exists():
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent = os.open(directory.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    with _directory(directory) as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another process owns this inbox") from None
        yield Inbox(fd)


def checked_program(command: list[str]) -> str:
    """The owner controls this file, its interpreter and its containing directories."""
    path, pin = Path(command[0]), command[1]
    if not path.is_absolute() or path.is_symlink() or not os.access(path, os.X_OK):
        raise ValueError("use an absolute executable path without symlinks")
    info = path.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_mode & 0o022
        or info.st_uid not in (0, os.geteuid())
        or info.st_size > 16 * 1024 * 1024
    ):
        raise ValueError("use an owner-controlled program up to 16 MiB")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if pin != actual:
        raise ValueError("program digest mismatch, check the reviewed executable")
    return str(path)


def dispatch(inbox: Inbox, receiver: list[str] | None, delay: int) -> dict[str, Any]:
    """A receiver may queue one wake. Its response is never evidence of an agent run."""
    inbox.require_settled()
    wake = inbox.pending
    if not wake or receiver is None:
        return {"pending": wake.model_dump() if wake else None, "next_poll_ms": delay}
    inbox.require_queue()
    from neuromast.fleet.process import exchange

    path = checked_program(receiver)
    payload = wake.model_dump_json().encode() + b"\n"
    try:
        answer = decode(exchange([path], payload, timeout=15))
        if answer != {"accepted": wake.id}:
            raise ValueError("wrong delivery")
    except (ValueError, OSError):
        raise ValueError("receiver did not confirm this ID, wake remains pending") from None
    return inbox.ack(wake.id)
