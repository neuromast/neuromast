"""The gateway's side of the authority service: a local socket to it, and nothing that can sign.

This module imports no key derivation. The service runs `python -m neuromast.gateway.authority`
as its own process, and under its own account when `user` is given (SP-5).
"""

import contextlib
import json
import os
import selectors
import socket
import subprocess
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from neuromast.interpreter import module as python_module

from ..contract.messages import Error, Notification, Result, decode
from .driver_host import Reply
from .local_socket import NotSent, read_object, require_peer, wait_interrupted, wait_readable
from .records import Grant

Account = Literal["shared_account", "own_account"]


class Transport(Protocol):
    """One request and its answer, as JSON objects."""

    def call(self, message: Mapping[str, object]) -> dict[str, Any]:
        """Send one request to the service and return its answer."""
        ...


class Handler(Protocol):
    """Anything that answers the service's operations, such as `authority.Service`."""

    def handle(self, message: Mapping[str, Any]) -> dict[str, Any]:
        """Answer one request."""
        ...


class InProcess:
    """The service in the gateway's own process: it then shares the gateway's account."""

    def __init__(self, service: Handler) -> None:
        self.service = service

    def call(self, message: Mapping[str, object]) -> dict[str, Any]:
        """Hand the request to the service, through JSON as the socket would."""
        return self.service.handle(json.loads(json.dumps(message)))


class UnixSocket:
    """Connect to a running authority service and verify its account before sending."""

    def __init__(self, path: Path, authority_uid: int) -> None:
        self.path, self.authority_uid = path, authority_uid

    def call(self, message: Mapping[str, object]) -> dict[str, Any]:
        """Send one request without retrying after transmission."""
        op = message.get("op")
        preemptible = (op, message.get("method")) != ("adapter_relay", "stop")
        if preemptible and wait_interrupted():
            raise NotSent("adapter RPC interrupted before sending")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(15)
            connection.connect(str(self.path))
            require_peer(connection, self.authority_uid)
            connection.sendall(json.dumps(message).encode() + b"\n")
            if preemptible:
                # Closing this socket on interruption also releases the authority's
                # adapter wait so its next request can be the stop.
                with selectors.DefaultSelector() as selector:
                    selector.register(connection, selectors.EVENT_READ)
                    if not wait_readable(
                        lambda wait: bool(selector.select(wait)), time.monotonic() + 15
                    ):
                        if wait_interrupted():
                            raise InterruptedError("adapter RPC interrupted")
                        raise TimeoutError("authority adapter RPC timed out")
            with connection.makefile("rb") as stream:
                return read_object(stream)


class ChildProcess(UnixSocket):
    """Start the simulator's shared-account process. Deployed services use UnixSocket."""

    def __init__(
        self,
        db: Path,
        socket_path: Path | None = None,
    ) -> None:
        uid = os.geteuid()
        self._temp = (
            tempfile.TemporaryDirectory(prefix="nm-", dir="/tmp") if socket_path is None else None
        )
        path = (
            socket_path
            if socket_path is not None
            else Path(cast(tempfile.TemporaryDirectory[str], self._temp).name) / "rpc"
        )
        super().__init__(path, uid)
        command = python_module(
            "neuromast.gateway.authority",
            "--db",
            str(db.absolute()),
            "--socket",
            str(path.absolute()),
            "--gateway-uid",
            str(uid),
            "--parent-pipe",
            "temporary" if self._temp is not None else "provided",
        )
        try:
            self.process = subprocess.Popen(
                command,
                # The gateway is the sole writer. Death of the gateway also
                # closes this descriptor when no Python cleanup can run.
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
            )
        except BaseException:
            if self._temp is not None:
                self._temp.cleanup()
            raise
        deadline = time.monotonic() + 10
        try:
            while True:
                try:
                    hello = self.call({"op": "hello"})
                    if hello.get("pid") != self.process.pid or hello.get("uid") != uid:
                        raise ConnectionError("authority socket does not belong to the child")
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    if self.process.poll() is not None or time.monotonic() >= deadline:
                        raise ConnectionError("authority service failed to start") from None
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        self.process.wait(timeout=0.05)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        """End the service and remove its private socket directory."""
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        if self._temp is not None:
            self._temp.cleanup()


class AuthorityClient:
    """What the gateway may ask of the authority service. Approving is not among it."""

    def __init__(self, transport: Transport, gateway_uid: int | None = None) -> None:
        """Compare the service's account with the gateway's (`gateway_uid`, ours by default)."""
        # A test that runs the service in-process passes another uid to stand for the
        # deployment with two accounts; its receipts are marked simulated.
        self.transport = transport
        self.simulated = isinstance(transport, InProcess)
        hello = transport.call({"op": "hello"})
        if isinstance(transport, UnixSocket) and hello["uid"] != transport.authority_uid:
            raise PermissionError("authority hello differs from its socket peer UID")
        mine = os.geteuid() if gateway_uid is None else gateway_uid
        self.account: Account = "shared_account" if hello["uid"] == mine else "own_account"
        self.generation: str | None = None

    def start_gateway(self, things: list[str], interrupted: list[str]) -> tuple[str, set[str]]:
        """Rotate supervision for these installations. The authority chooses the generation."""
        answer = self.transport.call(
            {"op": "gateway_start", "things": things, "interrupted": interrupted}
        )
        if not answer.get("generation"):
            raise ConnectionError("the authority service must support gateway recovery")
        self.generation = str(answer["generation"])
        return self.generation, set(answer["recovering"])

    def recovered(self, generation: str, key: str) -> bool:
        """Report completed readback. This cannot supply supervisory evidence."""
        return (
            self.transport.call(
                {"op": "recovered", "generation": generation, "budget_key": key}
            ).get("ready")
            is True
        )

    def supervised(self, generation: str, principal: str, target: str) -> bool:
        """Ask whether the authority has fresh local confirmation for a recovered output."""
        return (
            self.transport.call(
                {
                    "op": "supervised",
                    "generation": generation,
                    "principal": principal,
                    "target": target,
                }
            ).get("confirmed")
            is True
        )

    def adapter(self, thing: str) -> "AdapterSession":
        """Read or stop an output adapter through its authority-owned session."""
        return AdapterSession(self.transport, thing)

    def adapter_execute(self, request: Mapping[str, object]) -> dict[str, Any]:
        """Ask the authority to admit and dispatch on the pipe it owns."""
        return self.transport.call({**request, "op": "adapter_execute"})

    def reconciliation(self, target: str, cmd: str) -> dict[str, Any]:
        """Read the console's release and settlement for one instrument command."""
        return self.transport.call({"op": "reconciliation", "target": target, "cmd": cmd})

    def grants(self) -> list[Grant]:
        """The owner's grants, as the service holds them."""
        return cast(list[Grant], self.transport.call({"op": "grants"})["grants"])

    def routes(self, webhook_url: str | None = None) -> list[dict[str, Any]]:
        """Return public route records, optionally matching a private webhook URL."""
        message = {"op": "routes"}
        if webhook_url is not None:
            message["webhook_url"] = webhook_url
        return cast(list[dict[str, Any]], self.transport.call(message)["routes"])

    def approvals(self) -> list[dict[str, Any]]:
        """The approvals given at the console."""
        return cast(list[dict[str, Any]], self.transport.call({"op": "approvals"})["approvals"])

    def link_key(self, thing: str) -> bytes:
        """The link key the driver host needs for one paired node; never `S` itself."""
        return bytes.fromhex(self.transport.call({"op": "link_key", "thing": thing})["link"])

    def seen(self, principal: str) -> None:
        """Report an authenticated call from a principal: the liveness a host can assert."""
        self.transport.call({"op": "seen", "principal": principal})

    def ask(
        self,
        kind: str,
        scope: str,
        principal: str,
        target: str,
        record: object,
        *,
        replay: Mapping[str, object] | None = None,
        replay_rev: int | None = None,
        replay_entry: str | None = None,
        evaluation: object = None,
        data: str | None = None,
    ) -> str:
        """Queue a record for the console; only the owner's gesture there approves it."""
        message: dict[str, object] = {
            "op": "ask",
            "kind": kind,
            "scope": scope,
            "principal": principal,
        }
        if evaluation is not None:
            message["evaluation"] = evaluation
        if data is not None:
            message["data"] = data
        if replay is not None:
            message["replay"] = replay
            if replay_rev is not None and replay_entry is not None:
                message["replay_rev"] = replay_rev
                message["replay_entry"] = replay_entry
        answer = self.transport.call(message | {"target": target, "record": record})
        if "pending" not in answer:
            raise ValueError("the authority refused the approval request")
        return str(answer["pending"])

    def rule_replay(self, approval: str) -> dict[str, Any] | None:
        """The inhibited rehearsal reviewed with this specific approval, if any."""
        reply = self.transport.call({"op": "rule_replay", "approval": approval})
        return cast(dict[str, Any] | None, reply.get("review"))

    def routine_start(
        self,
        cmd: str,
        principal: str,
        routine: Mapping[str, Any],
        inputs: Mapping[str, bool | int],
        approvals: Mapping[str, str],
        rule: object,
    ) -> dict[str, Any]:
        """Open the authority's run record before the first step."""
        return self.transport.call(
            {
                "op": "routine_start",
                "cmd": cmd,
                "principal": principal,
                "routine": routine,
                "inputs": inputs,
                "approvals": approvals,
                "rule": rule,
            }
        )

    def routine_status(self, cmd: str) -> dict[str, Any]:
        """Recheck live grant, approvals and the initiating route."""
        return self.transport.call({"op": "routine_status", "cmd": cmd})

    def routine_step(self, cmd: str, index: int) -> dict[str, Any]:
        """Advance a non-write step using the authority's clock and evidence."""
        return self.transport.call({"op": "routine_step", "cmd": cmd, "step": index})

    def routine_ready(self, cmd: str, index: int) -> dict[str, Any]:
        """Check readiness to request admission without starting a write."""
        return self.transport.call({"op": "routine_ready", "cmd": cmd, "step": index})

    def routine_end(self, cmd: str) -> None:
        """Close the intent. The authority keeps its used command identity."""
        self.transport.call({"op": "routine_end", "cmd": cmd})

    def begin(self, request: Mapping[str, object]) -> dict[str, Any]:
        """Ask for a challenge for one command; the service runs its own checks first."""
        return self.transport.call({"generation": self.generation, **request, "op": "begin"})

    def sign(self, cmd: str, result: Mapping[str, object]) -> dict[str, Any]:
        """Hand back the node's challenge result; get `adm` and `auth`, or a refusal."""
        return self.transport.call({"op": "sign", "cmd": cmd, "result": result})

    def settle(self, cmd: str, refused: Mapping[str, object] | None) -> bool:
        """Report a refused write; true only if the node's proof shows nothing was committed."""
        return bool(
            self.transport.call({"op": "settle", "cmd": cmd, "refusal": refused})["readmit"]
        )


def adapter_reply(value: object) -> Reply:
    """Decode a relayed contract reply."""
    if not isinstance(value, str):
        return None
    reply = decode(value.encode())
    return reply if isinstance(reply, Result | Error) else None


class AdapterSession:
    """The gateway's read and stop view of an authority-owned adapter pipe."""

    def __init__(self, transport: Transport, thing: str) -> None:
        self.transport, self.thing = transport, thing
        connected = self._relay("connect", {})
        self.boot, self.tick = str(connected["boot"]), int(connected["tick"])
        self.simulated = bool(connected["simulated"])

    def _relay(self, method: str, params: Mapping[str, object]) -> dict[str, Any]:
        return self.transport.call(
            {
                "op": "adapter_relay",
                "thing": self.thing,
                "method": method,
                "params": params,
            }
        )

    def call(self, method: str, params: Mapping[str, object]) -> Reply:
        """Relay a read, health, describe, stop or dry write."""
        return adapter_reply(self._relay(method, params).get("reply"))

    def notices(self) -> list[Notification]:
        """Read the adapter's queued notifications."""
        messages = [decode(line.encode()) for line in self._relay("notices", {})["notices"]]
        return [m for m in messages if isinstance(m, Notification)]
