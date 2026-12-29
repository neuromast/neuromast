"""Exercise host adapters, an HTTP model fixture and an actual local gateway."""

import json
import sys
from collections.abc import Generator
from http.client import HTTPResponse
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from typing import Any
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import anyio
import pytest
from anyio.streams.buffered import BufferedByteReceiveStream

from neuromast import Client, Options
from neuromast.contract.canonical import digest
from neuromast.fleet import Fleet, Program, Site, initialize
from neuromast.fleet.models import Ollama
from neuromast.fleet.process import exchange
from neuromast.fleet.schema import Model, Obj, decode
from neuromast.wiring import read_token

from .test_runtime import demo

TAG = "tiny:1"
PIN = "a" * 64


class Backend:
    def __init__(self) -> None:
        self.tag: str | None = None
        self.cloud = False
        self.drift = False
        self.generated = "Inspect the pot."
        self.gpu_bytes: int | None = 0
        self.calls: list[tuple[str, Obj]] = []
        self.overrides: dict[str, Obj] = {}
        self.port = 0

    def answer(self, path: str, body: Obj) -> Obj:
        self.calls.append((path, body))
        if path in self.overrides:
            return self.overrides[path]
        if path == "/api/tags":
            return {"models": [{"name": TAG, "digest": self.tag}] if self.tag else []}
        if path == "/api/pull":
            self.tag = PIN
            return {"status": "success"}
        if path == "/api/show":
            return {"model_info": {"parameters": 1}, "remote_host": "cloud" if self.cloud else ""}
        if path == "/api/ps":
            return {"models": [{"name": TAG, "digest": self.tag, "size_vram": self.gpu_bytes}]}
        if path == "/api/generate":
            if self.drift:
                self.tag = "b" * 64
            return {"model": TAG, "done": True, "response": self.generated}
        raise AssertionError(path)


@pytest.fixture
def backend() -> Generator[Backend]:
    stub = Backend()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            body = (
                decode(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command == "POST"
                else {}
            )
            data = json.dumps(stub.answer(self.path, body)).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_POST = do_GET

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        stub.port = server.server_port
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield stub
        finally:
            server.shutdown()
            thread.join(timeout=3)


def model_plan(
    tmp_path: Path, stub: Backend, *, checked: bool = False, require_gpu: bool = False
) -> Program:
    site = demo("site")
    model = {"tag": TAG, "sha256": PIN, "allow_pull": True, "max_tokens": 40}
    site["devices"]["edge"].update(
        ollama_port=stub.port,
        models={"tiny": model | {"require_gpu": require_gpu}},
    )
    initialize(tmp_path, Site.model_validate(site))
    raw = demo("program")
    raw["steps"]["summary"] = {
        "op": "generate",
        "device": "edge",
        "model": "tiny",
        "inputs": ["advice", "warmth"],
        "instruction": "Summarize.",
    }
    if checked:
        raw["steps"]["summary"].update(
            choices=["inspect", "wait"],
            checks=[{"inputs": {"advice": "inspect_pot", "warmth": 26}, "expected": "inspect"}],
        )
    return Program.model_validate(raw)


@pytest.mark.parametrize("stage", ["pull", "check", "generate"])
def test_cancel_during_lookup_prevents_new_model_requests(tmp_path: Path, stage: str) -> None:
    stub = Backend()
    stub.port = 11434
    program = model_plan(tmp_path, stub, checked=stage == "check")
    if stage != "pull":
        stub.tag = PIN

    with (
        Fleet(tmp_path) as fleet,
        Fleet(tmp_path) as owner,
        patch("http.client.HTTPConnection") as http,
    ):
        rev = fleet.plan(program)["revision"]
        owner.authorize(rev, approve=True)
        connection = http.return_value
        response = connection.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.length = 0

        def reply(limit: int) -> bytes:
            request = connection.request.call_args
            path, body = request.args[1], request.kwargs["body"]
            data = stub.answer(path, decode(body) if body else {})
            if stage == "pull" and len(stub.calls) == 1:
                owner.stop()
            elif stage != "pull" and len(stub.calls) == 4:
                # The second /show is the final model check before sending inputs.
                owner.authorize(rev, approve=False)
            return json.dumps(data).encode()[:limit]

        response.read.side_effect = reply
        assert fleet.deploy(rev)["outcome"] == "cancelled"
        expected = ["/api/tags"] if stage == "pull" else ["/api/tags", "/api/show"] * 2
        assert [path for path, _ in stub.calls] == expected
        assert not fleet.status()["running"]


def test_pull_verify_and_local_inference(backend: Backend, tmp_path: Path) -> None:
    program = model_plan(tmp_path, backend)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        assert not backend.calls
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        assert not backend.calls
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert result["outcome"] == "ok"
        summary = result["facts"]["summary"]
        assert summary["value"] == "Inspect the pot."
        assert summary["model"] == "sha256:" + PIN
        assert summary["simulated"] and summary["use"] == "advisory"
        assert [path for path, _ in backend.calls].count("/api/pull") == 1
        (prompt,) = [b for p, b in backend.calls if p == "/api/generate"]
        assert "inspect_pot" in prompt["prompt"] and "27800" not in prompt["prompt"]
        assert prompt["options"]["num_predict"] == 40
        assert fleet.deploy(rev)["outcome"] == "already_active"
        assert [path for path, _ in backend.calls].count("/api/generate") == 1


@pytest.mark.parametrize("failure", ["wrong_digest", "drift", "remote", "invalid_show"])
def test_unsafe_or_changed_model_never_commits(
    backend: Backend, tmp_path: Path, failure: str
) -> None:
    program = model_plan(tmp_path, backend)
    backend.tag = "b" * 64 if failure == "wrong_digest" else PIN
    backend.drift = failure == "drift"
    backend.cloud = failure == "remote"
    if failure == "invalid_show":
        backend.overrides["/api/show"] = {"model_info": True}
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["outcome"] == "failed"
        assert fleet.status()["active"] is None
    paths = [path for path, _ in backend.calls]
    assert "/api/pull" not in paths
    assert ("/api/generate" in paths) == backend.drift


def test_no_download_without_opt_in(backend: Backend) -> None:
    with pytest.raises(ValueError, match="missing"):
        Ollama(backend.port).verify(Model(tag=TAG, sha256=PIN), deploy=True)
    assert backend.calls == [("/api/tags", {})]


@pytest.mark.parametrize(
    "reply",
    [
        None,
        b'{"models":[',
        b'{"models":[{}]}',
        b'{"models":[{"name":"different:1","digest":"broken"}]}',
        json.dumps({"models": [{"name": TAG, "digest": PIN}] * 2}).encode(),
    ],
    ids=["offline", "truncated", "invalid_entry", "invalid_digest", "duplicate_tag"],
)
def test_unusable_inventory_never_triggers_a_pull(tmp_path: Path, reply: bytes | None) -> None:
    stub = Backend()
    stub.port = 11434
    program = model_plan(tmp_path, stub)
    with Fleet(tmp_path) as fleet, patch("http.client.HTTPConnection") as http:
        connection = http.return_value
        if reply is None:
            connection.request.side_effect = ConnectionRefusedError
        else:
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.length = 0
            response.read.return_value = reply
        rev = fleet.plan(program)["revision"]
        fleet.authorize(rev, approve=True)
        report = fleet.preflight(rev)
        assert report["next"] == "resolve_checks"
        assert not report["checks"][0]["ok"]
        result = fleet.deploy(rev)
        assert result["outcome"] == "failed" and "Ollama" in result["reason"]
        assert not fleet.status()["running"]
        assert [c.args[1] for c in connection.request.call_args_list] == ["/api/tags"] * 2


def test_short_http_body_is_rejected_even_when_json_is_valid() -> None:
    socket = Mock()
    socket.makefile.return_value = BytesIO(
        b'HTTP/1.1 200 OK\r\nContent-Length: 200\r\n\r\n{"models":[]}'
    )
    response = HTTPResponse(socket)
    response.begin()
    with patch("http.client.HTTPConnection") as http:
        http.return_value.getresponse.return_value = response
        with pytest.raises(ValueError, match="incomplete"):
            Ollama(11434).tags()
        assert response.closed and socket.makefile.return_value.closed


@pytest.mark.parametrize(
    "change",
    [{"done": False}, {"done_reason": "length"}, {"done_reason": "error"}, {"model": "other:1"}],
)
def test_incomplete_generation_stays_unknown(tmp_path: Path, backend: Backend, change: Obj) -> None:
    program = model_plan(tmp_path, backend)
    backend.tag = PIN
    backend.overrides["/api/generate"] = {
        "model": TAG,
        "done": True,
        "response": "Partial",
    } | change
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert result["outcome"] == "failed"
        fact = result["facts"]["summary"]
        assert fact["state"] == "unknown" and fact["value"] is None
        assert result["facts"]["warmth"]["state"] == "fresh"
        assert not fleet.status()["running"]


def test_model_preflight_reports_missing_and_changed_pins_without_pulling(
    backend: Backend, tmp_path: Path
) -> None:
    program = model_plan(tmp_path, backend)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        check = fleet.preflight(rev)
        assert check["next"] == "owner_review"
        assert check["checks"][0]["detail"] == "download on approved deployment"
        backend.tag = "b" * 64
        assert fleet.preflight(rev)["next"] == "resolve_checks"
        backend.tag = PIN
        fleet.authorize(rev, approve=True)
        assert fleet.preflight(rev)["next"] == "deploy"
        assert backend.calls == [("/api/tags", {})] * 3
        assert not fleet.status()["running"]


def test_combined_preflight_never_opens_boards_or_runs_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: Backend
) -> None:
    from neuromast.fleet import boards

    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("preflight must not open the serial port")

    monkeypatch.setattr(boards, "mpremote", forbidden)
    monkeypatch.setattr(boards, "open_serial", forbidden)
    monkeypatch.setattr(boards, "host_info", lambda: {"jetson": False})
    templates = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    site = decode((templates / "jetson-site.json").read_bytes())
    site["devices"]["edge"]["ollama_port"] = backend.port
    initialize(tmp_path, Site.model_validate(site))
    program = Program.model_validate_json((templates / "jetson-program.json").read_bytes())
    with Fleet(tmp_path) as fleet:
        revision = fleet.plan(program)["revision"]
        report = fleet.preflight(revision)
        assert report["next"] == "resolve_checks"
        blocked = {(c["device"], c["dependency"]) for c in report["checks"] if not c["ok"]}
        assert {
            ("pot", "serial"),
            ("room", "serial"),
            ("edge", "jetson"),
            ("edge", "model.local"),
        } <= blocked
        assert "/dev/" not in str(report)
        assert backend.calls == [("/api/tags", {})]
        assert not fleet.status()["running"]


def test_real_subprocess_adapter_is_pinned(tmp_path: Path) -> None:
    worker = tmp_path / "sample"
    worker.write_text(f"""#!{sys.executable}
import json,sys
body=json.load(sys.stdin)
assert body["version"]==1
print(json.dumps({{"value":body["inputs"]["warmth"]+2}}))
""")
    worker.chmod(0o700)
    site = demo("site")
    site["devices"]["extra"] = {
        "kind": "adapter",
        "executable": str(worker),
        "inputs": 1,
        "output": "number",
        "fact_kind": "computed",
        "digest": digest(worker.read_bytes()),
    }
    home = tmp_path / "fleet"
    initialize(home, Site.model_validate(site))
    raw = demo("program")
    raw["steps"]["adjusted"] = {"op": "invoke", "device": "extra", "inputs": ["warmth"]}
    with Fleet(home) as fleet:
        rev = fleet.plan(Program.model_validate(raw))["revision"]
        assert fleet.preflight(rev)["next"] == "owner_review"
        fleet.authorize(rev, approve=True)
        assert fleet.deploy(rev)["facts"]["adjusted"]["value"] == 28
        worker.write_text("changed")
        assert fleet.preflight(rev)["next"] == "resolve_checks"
        fleet.db.execute("UPDATE slot SET last_io=0")
        fleet.db.commit()
        assert fleet.run(rev)["facts"]["adjusted"]["state"] == "unknown"


def test_bounded_worker() -> None:
    with pytest.raises(ValueError, match="large"):
        exchange([sys.executable, "-c", "print('x'*200000)"], b"", timeout=3)
    with pytest.raises(TimeoutError):
        exchange([sys.executable, "-c", "import time;time.sleep(10)"], b"", timeout=1)


@pytest.mark.anyio
async def test_existing_gateway_feeds_an_agent_program(tmp_path: Path) -> None:
    home = tmp_path / "sim"
    command = [
        sys.executable,
        "-m",
        "neuromast.cli",
        "serve",
        "--sim",
        "--home",
        str(home),
        "--http",
        "127.0.0.1:0",
    ]
    async with await anyio.open_process(command) as process:
        try:
            assert process.stderr
            lines = BufferedByteReceiveStream(process.stderr)
            line = b""
            with anyio.fail_after(30):
                while b"Streamable HTTP on " not in line:
                    line = await lines.receive_until(b"\n", 4096)
            url = line.decode().rpartition(" ")[2]
            token = home / "read.token"
            async with Client(Options(url=url, token=read_token(token))) as client:
                source = next(
                    f["producer"] for f in await client.observe() if f["fact"] == "soil_raw"
                )
            inventory = demo("site")
            inventory["devices"]["pot"] = {
                "kind": "gateway",
                "token_file": str(token),
                "port": urlsplit(url).port,
                "producers": {"soil": source},
            }
            fleet_home = tmp_path / "fleet"
            initialize(fleet_home, Site.model_validate(inventory))

            def deploy() -> Obj:
                with Fleet(fleet_home) as fleet:
                    assert "token_file" not in str(fleet.site().inventory())
                    rev = fleet.plan(Program.model_validate(demo("program")))["revision"]
                    report = fleet.preflight(rev)
                    assert report["next"] == "owner_review"
                    assert str(token) not in str(report)
                    fleet.authorize(rev, approve=True)
                    return fleet.deploy(rev)

            result = await anyio.to_thread.run_sync(deploy)
            assert result["outcome"] == "ok", result
            assert result["facts"]["raw"]["producer"] == source
            assert result["facts"]["raw"]["simulated"] is True
        finally:
            process.terminate()
            with anyio.fail_after(15):
                await process.wait()


@pytest.mark.parametrize(
    ("response", "ok"),
    [
        ('{"label":"inspect"}', True),
        ('{"label":"wait"}', False),
        ('{"label":"other"}', False),
        ('{"label":"inspect","extra":true}', False),
        ("invalid", False),
    ],
)
def test_known_answers_gate_deployment(
    tmp_path: Path, backend: Backend, response: str, ok: bool
) -> None:
    program = model_plan(tmp_path, backend, checked=True)
    backend.generated = response
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert (result["outcome"] == "ok") == ok
        assert bool(fleet.status()["active"]) == ok
        if ok:
            assert result["checks"][0]["passed"]
            assert result["facts"]["summary"]["value"] == "inspect"
        elif response == '{"label":"wait"}':
            assert not result["checks"][0]["passed"]
            assert result["checks"][0]["actual"] == "wait"
        else:
            assert "unavailable" in result["reason"]


def test_live_host_channel(tmp_path: Path) -> None:
    site = Site.model_validate({"version": 1, "devices": {"local": {"kind": "linux"}}})
    initialize(tmp_path, site)
    code = Program.model_validate(
        {
            "version": 1,
            "name": "load",
            "interval_s": 10,
            "steps": {"value": {"op": "read", "device": "local", "channel": "load_1m"}},
        }
    )
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(code)["revision"]
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        fleet.authorize(rev, approve=True)
        reading = fleet.deploy(rev)["facts"]["value"]
        assert reading["value"] >= 0
        assert not reading["simulated"]


@pytest.mark.parametrize("gpu_bytes", [None, 0, -1, True, 1024])
def test_required_gpu_reporting(backend: Backend, tmp_path: Path, gpu_bytes: int | None) -> None:
    code = model_plan(tmp_path, backend, require_gpu=True)
    backend.gpu_bytes = gpu_bytes
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(code)["revision"]
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        if gpu_bytes == 1024:
            assert result["facts"]["summary"]["gpu_bytes"] == gpu_bytes
            assert result["outcome"] == "ok"
        else:
            assert result["outcome"] == "failed"
            assert result["facts"]["summary"]["reason"] == "gpu_allocation_unconfirmed"
            assert fleet.status()["active"] is None


@pytest.mark.parametrize(("required", "checked"), [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("unavailable", [False, True], ids=["conflicting_rows", "unavailable"])
def test_unconfirmed_gpu_is_never_reported_as_allocated(
    backend: Backend, tmp_path: Path, required: bool, checked: bool, unavailable: bool
) -> None:
    code = model_plan(tmp_path, backend, require_gpu=required, checked=checked)
    backend.tag = PIN
    backend.generated = '{"label":"inspect"}'
    backend.overrides["/api/ps"] = (
        {"error": "unavailable"}
        if unavailable
        else {"models": [{"name": TAG, "digest": PIN, "size_vram": n} for n in (1024, 0)]}
    )
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(code)["revision"]
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert fleet.status()["running"] is not required
        if not required:
            assert result["outcome"] == "ok"
            assert result["facts"]["summary"]["gpu_bytes"] is None
        elif checked:
            assert "gpu_allocation_unconfirmed" in result["reason"]
        else:
            assert result["facts"]["summary"]["reason"] == "gpu_allocation_unconfirmed"


def test_example_onewire_adapter_uses_only_registered_probe(tmp_path: Path) -> None:
    import subprocess

    examples = Path(__file__).resolve().parents[2] / "examples" / "fleet"
    sensor = "28-12345678abcd"
    path = tmp_path / sensor
    path.mkdir()
    (path / "temperature").write_text("26005\n")
    source = (examples / "onewire.py").read_text()
    worker = tmp_path / "onewire.py"
    worker.write_text(
        source.replace("#!/usr/bin/env python3", f"#!{sys.executable}")
        .replace("28-REPLACE", sensor)
        .replace("/sys/bus/w1/devices", str(tmp_path))
    )
    worker.chmod(0o700)
    site = Site.model_validate_json(subprocess.check_output([worker, "--registration"], timeout=10))
    program = Program.model_validate_json((examples / "onewire-program.json").read_bytes())
    initialize(tmp_path, site)
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(program)["revision"]
        assert fleet.preflight(rev)["next"] == "owner_review"
        fleet.authorize(rev, approve=True)
        result = fleet.deploy(rev)
        assert result["facts"]["celsius"]["value"] == 26.005
        assert result["facts"]["celsius"]["kind"] == "measured"
        assert result["facts"]["celsius"]["unit"] == "Cel"
        assert result["facts"]["warm"]["value"] is True
        (path / "temperature").write_text("")
        fleet.db.execute("UPDATE slot SET last_io=0")
        fleet.db.commit()
        bad = fleet.run(rev)
        assert bad["outcome"] == "degraded"
        assert bad["facts"]["celsius"]["value"] is None
        assert bad["facts"]["warm"]["state"] == "unknown"


@pytest.mark.parametrize(
    ("kind", "inputs"),
    [("computed", []), ("inferred", []), ("measured", ["warmth"])],
)
def test_replay_cannot_inject_a_worker_result(tmp_path: Path, kind: str, inputs: list[str]) -> None:
    from neuromast.fleet.schema import Replay

    site = demo("site")
    site["devices"]["extra"] = {
        "kind": "adapter",
        "executable": "/missing-sensor",
        "digest": "sha256:" + PIN,
        "inputs": len(inputs),
        "output": "number",
        "fact_kind": kind,
    }
    initialize(tmp_path, Site.model_validate(site))
    raw = demo("program")
    raw["steps"]["extra"] = {"op": "invoke", "device": "extra", "inputs": inputs}
    with Fleet(tmp_path) as fleet:
        rev = fleet.plan(Program.model_validate(raw))["revision"]
        readings: Obj = {"raw": 28000, "warmth": 24}
        with pytest.raises(ValueError, match="provide exactly"):
            fleet.replay(Replay(revision=rev, readings={**readings, "extra": 7}))
        result = fleet.replay(Replay(revision=rev, readings=readings))
        fact = result["facts"]["extra"]
        assert fact["state"] == "unknown" and fact["reason"] == "not_run_in_replay"
        assert fact["kind"] == kind and fact["simulated"] and fact["value"] is None
