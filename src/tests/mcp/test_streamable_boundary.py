"""Scripted HTTP boundary requests against the application built by serve_http."""

import json
from typing import Any

import anyio
import pytest
from fake_gateway import LAMP, FakeGateway
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE
from starlette.testclient import TestClient
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from neuromast.mcp import streamable

HEADERS = {
    "authorization": "Bearer token-act",
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2025-11-25",
}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "boundary-test", "version": "0"},
    },
}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}


def build_app(monkeypatch: pytest.MonkeyPatch, host: str) -> ASGIApp:
    gateway = FakeGateway()
    gateway.tokens["token-reader"] = "agent:reader"
    apps: list[ASGIApp] = []

    async def capture(application: ASGIApp, host: str, port: int) -> None:
        apps.append(application)

    monkeypatch.setattr(streamable, "listen", capture)
    anyio.run(streamable.serve_http, gateway, "token-act", host, 8765)
    (app,) = apps
    return app


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> ASGIApp:
    return build_app(monkeypatch, "127.0.0.1")


def initialize(client: TestClient) -> str:
    response = client.post("/mcp", json=INITIALIZE)
    assert response.status_code == 200 and "protocolVersion" in response.text
    session = response.headers["mcp-session-id"]
    acknowledged = client.post(
        "/mcp",
        headers={"mcp-session-id": session},
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert acknowledged.status_code == 202
    return session


@pytest.mark.parametrize(
    "authorization",
    [None, "Bearer", "Basic token-act", "Bearer wrong", "Bearer token-reader"],
    ids=["missing", "missing-value", "wrong-scheme", "wrong-token", "other-principal"],
)
def test_every_request_requires_the_bound_principals_bearer_and_challenges_on_refusal(
    app: ASGIApp, authorization: str | None
) -> None:
    headers = {key: value for key, value in HEADERS.items() if key != "authorization"}
    if authorization is not None:
        headers["authorization"] = authorization
    with TestClient(app, base_url="http://127.0.0.1:8765", headers=headers) as client:
        response = client.post("/mcp", json=INITIALIZE)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="neuromast"'
    assert "Retry with the owner-issued token" in response.text
    assert "mcp-session-id" not in response.headers


def test_the_correct_bearer_can_open_a_session_and_list_tools(app: ASGIApp) -> None:
    with TestClient(app, base_url="http://127.0.0.1:8765", headers=HEADERS) as client:
        session = initialize(client)
        response = client.post("/mcp", headers={"mcp-session-id": session}, json=LIST)
    assert response.status_code == 200
    assert "nm_observe" in response.text


@pytest.mark.parametrize("bind", ["127.0.0.1", "127.0.0.2", "[::1]"])
@pytest.mark.parametrize(
    ("header", "value", "status"),
    [
        ("host", "remote.example:8765", 421),
        ("origin", "http://remote.example:8765", 403),
    ],
)
def test_non_loopback_host_or_origin_is_refused_for_every_supported_bind(
    monkeypatch: pytest.MonkeyPatch, bind: str, header: str, value: str, status: int
) -> None:
    app = build_app(monkeypatch, bind)
    with TestClient(app, base_url=f"http://{bind}:8765", headers=HEADERS) as client:
        response = client.post("/mcp", headers={header: value}, json=INITIALIZE)
        assert response.status_code == status
        assert "mcp-session-id" not in response.headers
        assert initialize(client)


def test_a_non_loopback_bind_is_refused_at_start() -> None:
    with pytest.raises(ValueError, match="serve HTTP on a loopback address"):
        anyio.run(streamable.serve_http, FakeGateway(), "token-act", "0.0.0.0", 0)


@pytest.mark.parametrize("declared_length", [False, True], ids=["chunked", "declared"])
def test_request_size_limit_applies_before_dispatch(app: ASGIApp, declared_length: bool) -> None:
    part = b" " * (DEFAULT_MAX_REQUEST_BODY_SIZE // 2)
    chunks = iter((part, part, b" "))
    reads = 0
    headers = {"content-type": "application/json", "x-scripted-body": "oversize"}
    if declared_length:
        headers["content-length"] = str(DEFAULT_MAX_REQUEST_BODY_SIZE + 1)

    async def split_body(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (b"x-scripted-body", b"oversize") in scope["headers"]:

            async def scripted_receive() -> Message:
                nonlocal reads
                reads += 1
                return {"type": "http.request", "body": next(chunks), "more_body": reads < 3}

            await app(scope, scripted_receive, send)
        else:
            await app(scope, receive, send)

    with TestClient(split_body, base_url="http://127.0.0.1:8765", headers=HEADERS) as client:
        response = client.post("/mcp", headers=headers)
        assert response.status_code == 413
        assert "mcp-session-id" not in response.headers
        assert initialize(client)
    assert reads == (0 if declared_length else 3)


def test_a_second_session_is_independent_and_each_request_still_needs_the_token(
    app: ASGIApp,
) -> None:
    with TestClient(app, base_url="http://127.0.0.1:8765", headers=HEADERS) as client:
        first, second = initialize(client), initialize(client)
        assert first != second
        closed = client.delete("/mcp", headers={"mcp-session-id": first})
        assert closed.status_code == 200
        assert client.post("/mcp", headers={"mcp-session-id": first}, json=LIST).status_code == 404
        headers = {"mcp-session-id": second}
        denied = client.post("/mcp", headers={**headers, "authorization": ""}, json=LIST)
        assert denied.status_code == 401
        assert client.post("/mcp", headers=headers, json=LIST).status_code == 200


def test_a_closed_event_stream_leaves_the_session_available_for_requests(app: ASGIApp) -> None:
    async def disconnect_after_headers(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "GET":
            await app(scope, receive, send)
            return
        started = anyio.Event()
        request = await receive()
        assert request["type"] == "http.request"
        first = True

        async def disconnect() -> Message:
            nonlocal first
            if first:
                first = False
                return request
            await started.wait()
            return {"type": "http.disconnect"}

        async def start_then_disconnect(message: Message) -> None:
            await send(message)
            if message["type"] == "http.response.start":
                started.set()

        with anyio.fail_after(5):
            await app(scope, disconnect, start_then_disconnect)

    with TestClient(
        disconnect_after_headers, base_url="http://127.0.0.1:8765", headers=HEADERS
    ) as client:
        headers = {"mcp-session-id": initialize(client)}
        response = client.get("/mcp", headers=headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert client.post("/mcp", headers=headers, json=LIST).status_code == 200


def build_shared(
    monkeypatch: pytest.MonkeyPatch, tokens: list[str], gateway: FakeGateway | None = None
) -> ASGIApp:
    """One server for several tokens, as `serve --http` with a repeated --token-file."""
    gateway = gateway or FakeGateway()
    gateway.tokens |= {"token-reader": "agent:reader", "token-act-2": "agent:act"}
    apps: list[ASGIApp] = []

    async def capture(application: ASGIApp, host: str, port: int) -> None:
        apps.append(application)

    monkeypatch.setattr(streamable, "listen", capture)
    anyio.run(streamable.serve_http, gateway, tokens, "127.0.0.1", 8765)
    (app,) = apps
    return app


def bearer(token: str) -> dict[str, str]:
    return HEADERS | {"authorization": f"Bearer {token}"}


def tool_names(text: str) -> list[str]:
    """The tool names in one `tools/list` answer sent as a server-sent event."""
    data = next(line for line in text.splitlines() if line.startswith("data: "))
    return [tool["name"] for tool in json.loads(data.removeprefix("data: "))["result"]["tools"]]


def test_one_server_serves_each_token_under_its_own_grant(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = FakeGateway()
    app = build_shared(monkeypatch, ["token-reader", "token-act"], gateway)
    assert "principals agent:reader, agent:act" in capsys.readouterr().err
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers.update(bearer("token-reader"))
        reader = initialize(client)
        read = client.post("/mcp", headers={"mcp-session-id": reader}, json=LIST)
        client.headers.update(bearer("token-act"))
        actor = initialize(client)
        act = client.post("/mcp", headers={"mcp-session-id": actor}, json=LIST)
        assert tool_names(read.text) == ["nm_describe", "nm_observe"]
        assert "nm_request" in tool_names(act.text)
        # A session id is found only under the token that opened it.
        crossed = client.post("/mcp", headers={"mcp-session-id": reader}, json=LIST)
        assert crossed.status_code == 404
        # The acting client leaves; the reader's session is unaffected.
        assert client.delete("/mcp", headers={"mcp-session-id": actor}).status_code == 200
        client.headers.update(bearer("token-reader"))
        again = client.post("/mcp", headers={"mcp-session-id": reader}, json=LIST)
        assert again.status_code == 200 and "nm_request" not in tool_names(again.text)
        # A token the owner did not name for this server is refused, even for a served
        # principal, and so is a named token the gateway no longer knows.
        client.headers.update(bearer("token-act-2"))
        assert client.post("/mcp", json=INITIALIZE).status_code == 401
        gateway.tokens.pop("token-reader")
        client.headers.update(bearer("token-reader"))
        assert client.post("/mcp", headers={"mcp-session-id": reader}, json=LIST).status_code == 401


def test_two_tokens_for_one_principal_share_its_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = build_shared(monkeypatch, ["token-act", "token-act-2"])
    assert "principals agent:act\n" in capsys.readouterr().err
    with TestClient(app, base_url="http://127.0.0.1:8765", headers=bearer("token-act")) as client:
        session = initialize(client)
        client.headers.update(bearer("token-act-2"))
        listed = client.post("/mcp", headers={"mcp-session-id": session}, json=LIST)
        assert listed.status_code == 200
        client.headers.update(bearer("token-reader"))
        assert client.post("/mcp", json=INITIALIZE).status_code == 401


def test_a_token_that_names_no_principal_stops_a_shared_server_before_it_listens() -> None:
    gateway = FakeGateway()
    with pytest.raises(PermissionError, match="token 2 of 2 names no principal"):
        anyio.run(streamable.serve_http, gateway, ["token-act", "not-issued"], "127.0.0.1", 0)
    with pytest.raises(PermissionError, match=r"^the token names no principal"):
        anyio.run(streamable.serve_http, gateway, ["not-issued"], "127.0.0.1", 0)
    with pytest.raises(ValueError, match="at least one token"):
        anyio.run(streamable.serve_http, gateway, list[str](), "127.0.0.1", 0)


def test_a_websocket_scope_gets_no_route(app: ASGIApp) -> None:
    sent: list[Message] = []

    async def receive() -> Message:
        raise AssertionError("nothing is read")

    async def send(message: Message) -> None:
        sent.append(message)

    websocket: Scope = {"type": "websocket", "headers": []}
    anyio.run(app, websocket, receive, send)
    assert sent == []


def answer(text: str) -> dict[str, Any]:
    """The JSON-RPC result in one answer sent as a server-sent event."""
    data = next(line for line in text.splitlines() if line.startswith("data: "))
    return json.loads(data.removeprefix("data: "))["result"]


ACTING_CALLS: list[tuple[str, dict[str, Any]]] = [
    (
        "nm_request",
        {
            "action": "request",
            "target": LAMP,
            "args": {"for_ms": 400},
            "cmd": "read-pulse",
            "expect_boot": "b7",
            "expect_rev": 1,
            "expires_ms": 5000,
        },
    ),
    ("nm_request", {"action": "dry_run", "target": LAMP, "args": {"for_ms": 400}, "cmd": "d1"}),
    ("nm_objective", {"action": "status", "id": "obj:basil"}),
    ("nm_routine", {"action": "list"}),
    ("nm_setup", {"action": "candidates"}),
]


def test_the_read_token_never_lists_or_invokes_the_acting_clients_tools_in_any_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Across sessions and reconnects, the read token
    # sees only its own tools, every acting call is refused for scope before the gateway acts,
    # and the acting client's session cannot be read, driven or closed with the read token.
    gateway = FakeGateway()
    app = build_shared(monkeypatch, ["token-reader", "token-act"], gateway)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.headers.update(bearer("token-act"))
        actor = initialize(client)
        client.headers.update(bearer("token-reader"))
        for attempt in range(3):  # a first session, then two reconnects
            session = {"mcp-session-id": initialize(client)}
            listed = client.post("/mcp", headers=session, json=LIST)
            assert tool_names(listed.text) == ["nm_describe", "nm_observe"]
            for n, (tool, arguments) in enumerate(ACTING_CALLS):
                call = {
                    "jsonrpc": "2.0",
                    "id": 10 + n,
                    "method": "tools/call",
                    "params": {"name": tool, "arguments": arguments},
                }
                result = answer(client.post("/mcp", headers=session, json=call).text)
                assert result["isError"] is True, (attempt, tool)
                assert "structuredContent" in result, result
                refused = result["structuredContent"]["refused"]
                assert (refused["field"], refused["bound"]) == ("scope", ["observe"])
            assert client.delete("/mcp", headers=session).status_code == 200
        assert "request" not in gateway.calls and gateway.effects == []

        # The acting session belongs to the act principal's server; the read token finds
        # nothing under its id, so it cannot list, call, stream or close it.
        borrowed = {"mcp-session-id": actor}
        pulse = {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "nm_request", "arguments": ACTING_CALLS[0][1]},
        }
        assert client.post("/mcp", headers=borrowed, json=LIST).status_code == 404
        assert client.post("/mcp", headers=borrowed, json=pulse).status_code == 404
        assert client.get("/mcp", headers=borrowed).status_code == 404
        assert client.delete("/mcp", headers=borrowed).status_code == 404
        assert gateway.effects == []
        client.headers.update(bearer("token-act"))
        assert "nm_request" in tool_names(client.post("/mcp", headers=borrowed, json=LIST).text)
