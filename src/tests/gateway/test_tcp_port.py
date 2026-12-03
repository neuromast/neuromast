"""Simulated device traffic on TCP loopback sockets."""

import socket
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from time import monotonic

import pytest

from neuromast.contract.frame import encode_frame, parse_frame
from neuromast.contract.messages import Request, Result, decode
from neuromast.gateway.driver_host import RX, SerialSession
from neuromast.gateway.tcp_port import TcpEndpoint
from tests.gateway.rig import READER, Rig
from tests.support import LINK, THING


@contextmanager
def loopback(run: Callable[[socket.socket], None]) -> Generator[TcpEndpoint]:
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        peer = worker.submit(run, listener)
        try:
            yield TcpEndpoint.parse(f"localhost:{listener.getsockname()[1]}")
        finally:
            peer.result(timeout=5)


def test_tcp_split_slow_joined_lines_and_eof() -> None:
    partial, finish = Event(), Event()

    def peer(listener: socket.socket) -> None:
        stream, _ = listener.accept()
        with stream:
            stream.sendall(b"split")
            partial.set()
            assert finish.wait(5)
            stream.sendall(b" line\njoined line\npartial at EOF")

    with loopback(peer) as endpoint, closing(endpoint.open()) as port:
        assert partial.wait(5)
        with pytest.raises(TimeoutError, match="finish a line"):
            port.readline(monotonic() + 0.02)
        finish.set()
        assert port.readline(monotonic() + 2) == b"split line\n"
        assert port.readline(monotonic() + 2) == b"joined line\n"
        with pytest.raises(ConnectionError, match="closed the stream"):
            port.readline(monotonic() + 2)


def test_tcp_rejects_an_oversized_line() -> None:
    def peer(listener: socket.socket) -> None:
        stream, _ = listener.accept()
        with stream:
            stream.sendall(b"x" * RX)

    with (
        loopback(peer) as endpoint,
        closing(endpoint.open()) as port,
        pytest.raises(ConnectionError, match="receive limit"),
    ):
        port.readline(monotonic() + 2)


@pytest.mark.parametrize("address", ["192.0.2.1:5000", "0.0.0.0:5000", "[::]:5000", "[::2]:5000"])
def test_tcp_non_loopback_requires_explicit_override(address: str) -> None:
    with pytest.raises(ValueError, match="allow-non-loopback-tcp"):
        TcpEndpoint.parse(address)
    assert not TcpEndpoint.parse(address, allow_non_loopback=True).ip.is_loopback


@pytest.mark.parametrize("address", ["host.test:5000", "127.0.0.1:0", "::1:5000", "localhost"])
def test_tcp_requires_an_explicit_well_formed_endpoint(address: str) -> None:
    with pytest.raises(ValueError):
        TcpEndpoint.parse(address)
    assert TcpEndpoint.parse("[::1]:5000").ip.is_loopback


def test_tcp_session_drops_a_bad_tag(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    counters: list[int] = []

    def peer(listener: socket.socket) -> None:
        stream, _ = listener.accept()
        with stream, stream.makefile("rb") as source:
            while line := source.readline():
                rig.port.write(line)
                reply = rig.port.read()
                message = decode(parse_frame(line).body)
                assert isinstance(message, Request)
                if message.method == "health":
                    frame = parse_frame(reply)
                    fake = encode_frame(bytes(32), frame.counter + 99, frame.body)
                    counters.append(frame.counter)
                    stream.sendall(fake if len(counters) == 1 else fake + reply)
                else:
                    stream.sendall(reply)

    with loopback(peer) as endpoint, closing(endpoint.open()) as port:
        session = SerialSession(port, THING, LINK, reopen=port.reopen)
        session.hello()
        assert session.call("health", {}) is None
        assert session.received == 0
        assert isinstance(session.call("health", {}), Result)
        assert session.received == counters[-1] < 99


def test_tcp_reconnect_settles_the_lost_command_without_resending(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    exchanges: list[list[tuple[int, Request]]] = [[], []]

    def peer(listener: socket.socket) -> None:
        for index, requests in enumerate(exchanges):
            stream, _ = listener.accept()
            with stream, stream.makefile("rb") as source:
                while line := source.readline():
                    frame = parse_frame(line)
                    message = decode(frame.body)
                    assert isinstance(message, Request)
                    requests.append((frame.counter, message))
                    rig.port.write(line)
                    reply = rig.port.read()
                    if index == 0 and message.method == "write":
                        break  # the simulated node consumed the write, then the stream closed
                    stream.sendall(reply)

    with loopback(peer) as endpoint, closing(endpoint.open()) as port:
        session = SerialSession(port, THING, LINK, reopen=port.reopen)
        session.hello()
        link = rig.drivers.attach(rig.link.description, session, simulated=True)
        rig.session, rig.link = session, link
        rig.gateway.tick()
        first_keys = session.keys
        assert first_keys is not None and session.sent > 1
        assert rig.pulse("tcp-drop")["state"] == "unknown"
        assert rig.link.lost
        rig.advance(500)
        rig.gateway.tick()
        assert session.keys != first_keys and session.boot == rig.port.node.boot
        assert not rig.link.lost
        result = rig.gateway.observe(READER, {"mode": "command", "cmd": "tcp-drop"})
        command = result["command"]
        assert isinstance(command, dict) and command["state"] == "completed"
        assert rig.pulse("tcp-drop")["dup"] is True

    for requests in exchanges:
        assert [(counter, message.method) for counter, message in requests[:2]] == [
            (0, "hello"),
            (1, "health"),
        ]
    assert [
        message.method
        for requests in exchanges
        for _, message in requests
        if message.method == "write"
    ] == ["write"]
    assert any(
        message.method == "read" and message.params == {"cmd": "tcp-drop"}
        for _, message in exchanges[1]
    )
