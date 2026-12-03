"""Exercise read-only paths on external device-contract bindings."""

import re
import secrets
from collections import Counter
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from neuromast.contract.canonical import Json
from neuromast.contract.keys import link_key, session_keys
from neuromast.contract.messages import Error, Result
from neuromast.gateway.driver_host import SerialSession
from neuromast.gateway.tcp_port import TcpEndpoint, TcpPort

from .report import Report
from .schema import valid
from .transport import RX, Exchange, SimLinePort, Target, open_target, pair_simulated

_THING = re.compile(r"urn:nm:thing:[0-9a-f]{16}")


def _link_key(path: Path) -> bytes:
    with path.open("rb") as stream:
        key_hex = stream.read(129).strip()
    if not re.fullmatch(rb"[0-9a-f]{64}", key_hex):
        raise ValueError("the link-key file must contain 64 lower-case hex digits")
    return bytes.fromhex(key_hex.decode())


class _TcpChecks:
    def __init__(self, port: TcpPort, thing: str, link: bytes) -> None:
        self.session = SerialSession(port, thing, link, reopen=port.reopen)
        self.hello = self.session.hello()

    def request(
        self, method: str, params: Mapping[str, Json], definition: str
    ) -> Mapping[str, Json]:
        reply = self.session.call(method, params)
        if isinstance(reply, Error):
            reason = reply.refusal.reason if reply.refusal else f"JSON-RPC error {reply.code}"
            raise ValueError(f"{method} refused ({reason})")
        if not isinstance(reply, Result):
            raise TimeoutError(f"TCP target did not reply to {method}")
        if not valid(reply.result, "methods.schema.json", definition):
            raise ValueError(f"{method} result failed schema validation")
        return reply.result


@dataclass(frozen=True)
class ReadRoute:
    target: Target | TcpEndpoint
    thing: str | None
    link_key_file: Path | None
    refs: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.thing is not None and not _THING.fullmatch(self.thing):
            raise ValueError("--thing must be a Neuromast instance id")
        if self.target.binding == "sim" and self.thing is not None:
            raise ValueError("a fresh simulator chooses its own instance id")
        if self.target.binding == "stdio" and not self.thing:
            raise ValueError("a stdio target requires --thing")
        tagged = self.target.binding in ("serial", "tcp")
        if self.link_key_file is not None and not tagged:
            raise ValueError("a link key applies to a serial or TCP target")
        if tagged and self.refs and self.link_key_file is None:
            binding = "TCP" if self.target.binding == "tcp" else "serial"
            raise ValueError(f"{binding} reads require --link-key-file")

    def check(self, report: Report) -> None:
        """Check discovery, then an authenticated session and named reads when configured."""
        group, check = "D", "route/open"
        try:
            target = self.target
            with (
                closing(target.open())
                if isinstance(target, TcpEndpoint)
                else open_target(target) as port
            ):
                serial = self.target.binding != "stdio"
                exchange = Exchange(port, serial)
                request = exchange.request
                thing = self.thing
                link: bytes | None = None
                if isinstance(port, SimLinePort):
                    port.sim.node.open_window()
                    secret = secrets.token_bytes(32)
                    thing = pair_simulated(exchange, secret)
                    link = link_key(secret)
                if serial:
                    check = "route/probe"
                    probe = exchange.request("describe", {}, "describe.probe_result")
                    paired = probe["paired"]
                    if thing is not None and probe.get("thing") != thing:
                        raise ValueError("the probed thing differs from --thing")
                    binding = "TCP" if isinstance(port, TcpPort) else "serial"
                    report.add(
                        check, group, "pass", f"The {binding} discovery response fits its schema."
                    )
                    if link is None and self.link_key_file is None:
                        report.add(
                            "route/session", "A", "skip", f"No {binding} link key was supplied."
                        )
                        report.add(
                            "route/read", "R", "skip", f"A confirmed {binding} session is required."
                        )
                        return
                    check, group = "route/session", "A"
                    if not paired:
                        raise ValueError("the target is unpaired")
                    thing = cast(str, probe["thing"])
                    if self.link_key_file is not None:
                        link = _link_key(self.link_key_file)
                    assert link is not None
                    if isinstance(port, TcpPort):
                        tcp = _TcpChecks(port, thing, link)
                        hello, request = tcp.hello, tcp.request
                    else:
                        ng = secrets.token_hex(16)
                        hello = exchange.request(
                            "hello",
                            {"v": "nm05", "thing": thing, "ng": ng, "rx": RX},
                            "hello.result",
                            link=link,
                        )
                        if hello["ng"] != ng:
                            raise ValueError("hello did not echo the current nonce")
                        keys = session_keys(link, ng, cast(str, hello["nd"]))
                        exchange.outbound, exchange.inbound = keys.g2d, keys.d2g
                else:
                    check, group = "route/session", "A"
                    hello = exchange.request(
                        "hello", {"v": "nm05", "thing": thing, "rx": RX}, "hello.result_stdio"
                    )
                exchange.peer_rx = cast(int, hello["rx"])

                health = request("health", {}, "health.result")
                if health["boot"] != hello["boot"]:
                    raise ValueError("health replied from a different boot")
                report.add(check, group, "pass", "Hello and health agree on the current boot.")
                check, group = "route/describe", "D"
                description = request("describe", {}, "describe.result")
                if description["fw"] != health["fw"]:
                    raise ValueError("describe and health disagree on firmware identity")
                report.add(check, group, "pass", "Describe and health agree on firmware identity.")

                check, group = "route/read", "R"
                if not self.refs:
                    report.add(check, group, "skip", "Supply --read-ref for each input to read.")
                    return
                refs = list(dict.fromkeys(self.refs))
                if not set(refs).issubset(cast(list[str], description["refs"])):
                    raise ValueError("a requested ref was absent from the description")
                result = request("read", {"refs": refs}, "read.result")
                if result["boot"] != health["boot"]:
                    raise ValueError("read replied from a different boot")
                names = Counter(
                    entry["n"]
                    for key in ("pack", "claims", "captures", "unknown")
                    for entry in cast(list[Mapping[str, Json]], result.get(key, []))
                )
                if names != Counter(refs):
                    raise ValueError("read did not account for each requested input exactly once")
                report.add(
                    check, group, "pass", f"Each of {len(refs)} requested refs appears once."
                )
        except (OSError, EOFError, ValueError, RecursionError) as error:
            report.add(check, group, "fail", str(error))
