"""Exercise an owner-pinned local service and its process lifetime on loopback."""

import hashlib
import json
import socket
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from neuromast.contract.canonical import digest
from neuromast.fleet import Fleet, Program, Site, initialize
from neuromast.fleet.managed import ManagedError, Runtimes, cached, check_host
from neuromast.fleet.plan import Plan
from neuromast.fleet.preflight import preflight
from neuromast.fleet.schema import Generate, Host, Obj, Replay, decode
from tests.child_witness import witnessed

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="managed mode requires Linux")
TEMPLATES = Path(__file__).resolve().parents[2] / "examples" / "fleet"
PROGRAM = Program.model_validate_json((TEMPLATES / "model-program.json").read_bytes())
MANIFEST = b'{"schemaVersion":2}'
PIN = hashlib.sha256(MANIFEST).hexdigest()

# A deliberately inert stand-in for an owner-installed binary. Only the test
# fixture can read the mode file or record which requests started.
FIXTURE = r"""
import hashlib, json, os, signal, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
assert sys.argv[1:] == ["serve"]
assert os.environ["OLLAMA_NO_CLOUD"] == "1"
assert os.environ["OLLAMA_NOPRUNE"] == "1"
assert "HTTP_PROXY" not in os.environ
assert os.environ["OLLAMA_HOST"].startswith("127.0.0.1:")
cache = Path(os.environ["OLLAMA_MODELS"])
pin = hashlib.sha256(b'{"schemaVersion":2}').hexdigest()
mode = (cache / "mode").read_text()
def log(event):
    with (cache / "events").open("a") as stream:
        print(event, file=stream)
log("started")
if mode == "stuck":
    time.sleep(90)
if mode == "exit":
    sys.exit(1)
if mode == "blocked":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        log(self.path)
        if mode == "blocked" and self.path == "/api/generate":
            time.sleep(90)
        body = {}
        if self.command == "POST":
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tag = "qwen2.5:1.5b"
        if self.path == "/api/tags":
            answer = {"models":[{"name":tag,"digest":pin}]}
            if mode == "oversized":
                answer["padding"] = "x" * 150000
        elif self.path == "/api/show":
            answer = {"model_info":{"count":1}}
        elif self.path == "/api/generate":
            facts = body["prompt"].split("Input facts:")[-1]
            value = "inspect" if "inspect_pot" in facts else "wait"
            answer = {"done":True,"model":tag,"response":json.dumps({"label":value})}
        elif self.path == "/api/ps":
            answer = {"models":[{"name":tag,"digest":pin,"size_vram":0}]}
        else:
            raise AssertionError(self.path)
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    do_POST = do_GET
with HTTPServer(("127.0.0.1",int(os.environ["OLLAMA_HOST"].split(":")[1])),Handler) as server:
    server.serve_forever()
"""


def site(tmp_path: Path, *, port: int | None = None, mode: str = "ok") -> Site:
    if port is None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
    executable = tmp_path / "test-ollama"
    executable.write_text(f"#!{sys.executable}\n" + FIXTURE)
    executable.chmod(0o700)
    cache = tmp_path / "cache"
    cache.mkdir(mode=0o700)
    (cache / "mode").write_text(mode)
    manifest = cache / "manifests/registry.ollama.ai/library/qwen2.5/1.5b"
    manifest.parent.mkdir(parents=True)
    manifest.write_bytes(MANIFEST)
    config = decode((TEMPLATES / "model-site.json").read_bytes())
    device = config["devices"]["edge"]
    device["models"]["local"]["sha256"] = PIN
    device["ollama_port"] = port
    device["managed_ollama"] = {
        "executable": str(executable),
        "digest": digest(executable.read_bytes()),
        "models_dir": str(cache),
        "startup_timeout_s": 1 if mode == "stuck" else 10,
    }
    return Site.model_validate(config)


def edge(inventory: Site) -> Host:
    host = inventory.devices["edge"]
    assert isinstance(host, Host)
    return host


def test_existing_daemon_digests_unchanged_and_managed_ports_exclusive(tmp_path: Path) -> None:
    old = Host(kind="linux")
    assert old.model_dump() == {"kind": "linux", "models": {}, "ollama_port": 11434}
    # The pre-managed release produced this digest. Adding the optional runtime
    # must not force an owner to reapprove an unchanged external-daemon plan.
    original_site = Site.model_validate_json((TEMPLATES / "model-site.json").read_bytes())
    assert Plan.build(original_site, PROGRAM).revision == (
        "sha256:bdb3c35464edbec94eed5a68623872ee6636b1a3fa8ac7a73f76cfe314ff714a"
    )
    inventory = site(tmp_path)
    assert "executable" not in str(inventory.inventory())
    assert "models_dir" not in str(inventory.inventory())
    data = inventory.model_dump()
    original = data["devices"]["edge"]
    data["devices"]["other"] = {k: v for k, v in original.items() if k != "managed_ollama"}
    with pytest.raises(ValidationError, match="dedicated port"):
        Site.model_validate(data)
    for field in ("executable", "models_dir"):
        for bad in ("relative", "/one/../two"):
            with pytest.raises(ValidationError):
                Host.model_validate(
                    original | {"managed_ollama": original["managed_ollama"] | {field: bad}}
                )


def test_preflight_checks_local_manifests_without_launching_or_contacting(
    tmp_path: Path,
) -> None:
    inventory = site(tmp_path)
    host = edge(inventory)
    spec = host.managed_ollama
    assert spec
    model = host.models["local"]
    cache = Path(spec.models_dir)
    v2 = cache / "manifests-v2/ollama.com/library/qwen2.5/1.5b"
    v2.parent.mkdir(parents=True)
    blob = cache / "blobs" / ("sha256-" + PIN)
    blob.parent.mkdir()
    blob.write_bytes(MANIFEST)
    v2.symlink_to(blob)
    plan = Plan.build(inventory, PROGRAM)
    with patch("subprocess.Popen") as spawn, patch("http.client.HTTPConnection") as connect:
        checks = preflight(plan)
        assert all(c["ok"] for c in checks)
        assert checks[0]["free_mib"] >= 0 and str(tmp_path) not in str(checks)
        blob.write_bytes(b"changed")
        assert preflight(plan)[-1]["reason"] == "managed_pin_changed"
        v2.unlink()
        assert cached(spec, model)
        (cache / "manifests/registry.ollama.ai/library/qwen2.5/1.5b").unlink()
        assert not preflight(plan)[-1]["ok"]
        site_data = inventory.model_dump()
        site_data["devices"]["edge"]["models"]["local"]["allow_pull"] = True
        with_pull = Plan.build(Site.model_validate(site_data), PROGRAM)
        assert preflight(with_pull)[-1]["detail"] == "download on approved deployment"
        spawn.assert_not_called()
        connect.assert_not_called()


@pytest.mark.parametrize(
    ("problem", "reason"),
    [
        ("changed", "managed_binary_changed"),
        ("writable", "managed_binary_unavailable"),
        ("cache", "managed_cache_unavailable"),
        ("space", "managed_disk_low"),
    ],
)
def test_runtime_rechecks_the_approved_binary_storage_and_disk_before_launch(
    tmp_path: Path, problem: str, reason: str
) -> None:
    raw = site(tmp_path).model_dump()
    if problem == "changed":
        (tmp_path / "test-ollama").write_text("changed")
    elif problem == "writable":
        (tmp_path / "test-ollama").chmod(0o777)
    elif problem == "cache":
        (tmp_path / "cache").chmod(0o777)
    else:
        raw["devices"]["edge"]["managed_ollama"]["min_free_mib"] = 2**30
    inventory = Site.model_validate(raw)
    assert preflight(Plan.build(inventory, PROGRAM))[0]["reason"] == reason
    with Runtimes(lambda: True) as pool, pytest.raises(ManagedError, match=reason):
        pool.client(edge(inventory))
    assert not (tmp_path / "cache/events").exists()
    assert pool.report()[0]["reason"] == reason
    assert pool.report()[0]["next"]


def test_a_busy_port_is_never_adopted_contacted_or_stopped(tmp_path: Path) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        inventory = site(tmp_path, port=other.getsockname()[1])
        assert preflight(Plan.build(inventory, PROGRAM))[0]["reason"] == "managed_port_busy"
        with Runtimes(lambda: True) as pool, pytest.raises(ManagedError, match="managed_port_busy"):
            pool.client(edge(inventory))
        other.setblocking(False)
        with pytest.raises(BlockingIOError):
            other.accept()
        with socket.create_connection(other.getsockname(), timeout=1), other.accept()[0]:
            pass
        assert not (tmp_path / "cache/events").exists()


@pytest.mark.parametrize("mode", ["exit", "stuck", "oversized"])
def test_unready_runtime_is_closed_and_next_cycle_can_retry(tmp_path: Path, mode: str) -> None:
    host = edge(site(tmp_path, mode=mode))
    with Runtimes(lambda: True) as pool, pytest.raises(ManagedError):
        pool.client(host)
    assert "ready" not in pool.report()[0]["stages"]
    assert pool.report()[0]["stages"][-1] == "stopped"
    assert check_host(host) >= 0
    (tmp_path / "cache/mode").write_text("ok")
    with Runtimes(lambda: True) as next_pool:
        assert next_pool.client(host).tags() == {"qwen2.5:1.5b": PIN}


def test_interrupted_inference_observes_revocation_on_the_calling_thread(tmp_path: Path) -> None:
    host = edge(site(tmp_path, mode="blocked"))
    owner_thread = threading.get_ident()
    events = tmp_path / "cache/events"

    def current() -> bool:
        assert threading.get_ident() == owner_thread
        return not events.exists() or "/api/generate" not in events.read_text()

    step = PROGRAM.steps["summary"]
    assert isinstance(step, Generate)
    started = time.monotonic()
    with Runtimes(current) as pool, pytest.raises(ManagedError, match="managed_cancelled"):
        pool.client(host).generate(host.models["local"], step, {})
    assert time.monotonic() - started < 15  # Fixture blocks for 90 seconds and ignores SIGTERM.
    assert pool.report()[0]["stages"][-1] == "stopped"
    assert check_host(host) >= 0


def test_process_group_released_on_abrupt_fleet_exit(tmp_path: Path) -> None:
    host = edge(site(tmp_path))
    child = """
import os, sys
from neuromast.fleet.managed import Runtimes
from neuromast.fleet.schema import Host
with Runtimes(lambda: True) as pool:
    pool.client(Host.model_validate_json(sys.stdin.read())).tags()
    os._exit(0)
"""
    witnessed(child, adopted=1, stdin=host.model_dump_json())
    assert check_host(host) >= 0


def test_deployed_cycle_uses_only_one_runtime_and_leaves_no_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "ignored")
    home = tmp_path / "fleet"
    inventory = site(tmp_path)
    host = edge(inventory)
    initialize(home, inventory)
    with Fleet(home) as fleet:
        rev = fleet.plan(PROGRAM)["revision"]
        assert fleet.preflight(rev)["next"] == "owner_review"
        readings: Obj = {"warmth": 26, "raw": 27800}
        assert fleet.replay(Replay(revision=rev, readings=readings))["mode"] == "replay"
        with pytest.raises(PermissionError):
            fleet.deploy(rev)
        assert not (tmp_path / "cache/events").exists()
        fleet.authorize(rev, approve=True)
        deployed = fleet.deploy(rev)
        assert deployed["outcome"] == "ok", deployed
        assert deployed["facts"]["summary"]["value"] == "inspect"
        assert str(tmp_path) not in json.dumps(deployed)
        (report,) = deployed["runtimes"]
        assert report["stages"] == [
            "binary_verified",
            "storage_checked",
            "started",
            "ready",
            "stopped",
        ]
        assert report["responses"]["generate"] == 3
        assert check_host(host) >= 0
        calls = (tmp_path / "cache/events").read_text().splitlines()
        assert calls.count("started") == 1
        assert calls.count("/api/generate") == 3
        assert "/api/pull" not in calls
        with socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            other.bind(("127.0.0.1", host.ollama_port))
            other.listen()
            fleet.db.execute("UPDATE slot SET last_io=0")
            fleet.db.commit()
            degraded = fleet.run(rev)
            assert degraded["outcome"] == "degraded"
            assert degraded["facts"]["summary"]["reason"] == "managed_port_busy"
            assert degraded["facts"]["warmth"]["state"] == "fresh"
            assert degraded["runtimes"][0]["responses"] == {}
        fleet.db.execute("UPDATE slot SET last_io=0")
        fleet.db.commit()
        assert fleet.run(rev)["facts"]["summary"]["value"] == "inspect"
        assert check_host(host) >= 0
        assert not fleet.stop()["running"]


def test_jetson_requires_actual_allocation_even_if_preflight_sees_gpu(
    tmp_path: Path,
) -> None:
    raw = site(tmp_path).model_dump()
    raw["devices"]["edge"]["kind"] = "jetson"
    raw["devices"]["edge"]["models"]["local"]["require_gpu"] = True
    inventory = Site.model_validate(raw)
    home = tmp_path / "fleet"
    initialize(home, inventory)
    with (
        Fleet(home) as fleet,
        patch("neuromast.fleet.boards.host_info", return_value={"jetson": True}),
        patch("neuromast.fleet.preflight._accessible", return_value=True),
    ):
        rev = fleet.plan(PROGRAM)["revision"]
        report = fleet.preflight(rev)
        assert "allocation unverified" in report["checks"][0]["platform"]
        fleet.authorize(rev, approve=True)
        event = fleet.deploy(rev)
        assert event["outcome"] == "failed"
        assert "gpu_allocation_unconfirmed" in event["reason"]
        assert event["runtimes"][0]["stages"][-1] == "stopped"
        assert not fleet.status()["running"]
