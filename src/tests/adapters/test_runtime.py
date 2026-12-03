"""Exercise launch, admissions and recovery independently of the scripted transcript."""

import base64
import os
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from neuromast.adapters.config import FIXTURES, Config, Obj, decode, encode
from neuromast.adapters.instrument import Instrument, Journal, NativeRecord, NativeStart
from neuromast.adapters.simulators import PRINTER, SPECTRO, TRAY, SimController, installation
from neuromast.adapters.stdio import MASK, RX, Refusal, lines
from neuromast.contract.messages import Error, Result
from neuromast.gateway.driver_host import Launch, StdioSession, launch_plan, start


@pytest.fixture
def instrument(tmp_path: Path) -> Iterator[tuple[Instrument, SimController]]:
    native = SimController(SPECTRO)
    native.serial = 940
    journal = Journal(tmp_path / "store")
    node = Instrument(installation(SPECTRO), native, journal, clock=lambda: native.now)
    yield node, native
    journal.db.close()


def params(node: Instrument, cmd: str, args: Obj, ref: str = "acquire") -> Obj:
    adm = node.dispatch("challenge", {"ref": ref, "cmd": cmd, "ttl_ms": 99999})
    assert adm
    return {
        "ref": ref,
        "cmd": cmd,
        "rev": node.rev,
        "args": args,
        "adm": {"end": adm["end"], "nonce": adm["nonce"]},
    }


def refusal(node: Instrument, request: Obj, reason: str) -> Obj:
    with pytest.raises(Refusal) as exc:
        node.dispatch("write", request)
    assert exc.value.data["reason"] == reason
    return exc.value.data


def test_restart_resolves_start_outside_command_table(
    instrument: tuple[Instrument, SimController],
    tmp_path: Path,
) -> None:
    node, native = instrument
    start = params(node, "first", {"op": "start", "program": "tile"})
    assert node.dispatch("write", start)
    assert native.serial == 941
    dup = node.dispatch("write", start)
    assert dup and dup["dup"] and native.serial == 941
    refusal(node, {**start, "args": {"op": "start", "program": "other"}}, "command_conflict")
    # Simulate eviction and a fresh process with the same, still running native instrument.
    with node.journal.db:
        node.journal.db.execute("DELETE FROM commands")
    reopened = Journal(tmp_path / "store")
    try:
        new = Instrument(installation(SPECTRO), native, reopened, clock=lambda: native.now)
        assert new.read({"cmd": "first"}) == {"cmd": "first", "state": "unknown"}
        refused = params(new, "wrong", {"op": "cancel", "of": "absent"})
        refusal(new, refused, "prereq")
        result = new.dispatch("write", params(new, "end", {"op": "cancel", "of": "first"}))
        assert result and result["native"] == {"run": "R-0941"}
    finally:
        reopened.db.close()


def test_lost_reply_and_fence(instrument: tuple[Instrument, SimController], tmp_path: Path) -> None:
    node, native = instrument
    native.serial = 930
    lost = params(node, "lost", {"op": "start", "program": "tile"})
    assert node.dispatch("write", lost) is None
    assert node.dispatch("write", lost) is None
    with closing(Journal(tmp_path / "store").db) as db:
        assert db.execute("SELECT cmd FROM fences").fetchone()[0] == "lost"
    dry = {"ref": "acquire", "cmd": "next", "args": lost["args"], "rev": node.rev, "dry": True}
    assert refusal(node, dry, "fenced")["retry"] == "after_reconcile"
    # Qualified cancel still works, and an idle native status alone cannot release the fence.
    node.dispatch("write", params(node, "safe", {"op": "cancel", "job": native.job}))
    assert native.state == "idle"
    node.samples(["run_state"])
    refusal(node, {**dry, "rev": node.rev}, "fenced")
    node.release_fence("acquire")
    assert node.dispatch("write", {**dry, "rev": node.rev}) == {"cmd": "next", "dry": True}
    assert node.read({"cmd": "lost"}) == {
        "cmd": "lost",
        "state": "unknown",
        "native": {"found_by": "none"},
    }


def test_admission_scope_and_wrap(instrument: tuple[Instrument, SimController]) -> None:
    node, native = instrument
    native.now = MASK - 100
    req = params(node, "a", {"op": "start", "program": "tile"})
    assert req["adm"]["end"] == 2899
    refusal(node, {**req, "cmd": "b"}, "expired")
    refusal(node, {**req, "rev": node.rev + 1}, "stale_revision")
    replacement = params(node, "b", req["args"])
    refusal(node, req, "expired")
    native.now += 3000
    refusal(node, replacement, "expired")
    fresh = params(node, "c", req["args"])
    node.dispatch("hello", {"v": "nm05", "thing": node.install.config.thing, "rx": RX})
    refusal(node, fresh, "expired")
    assert node.rev == 0 and native.serial == 940


def test_qualified_run_state_and_native_error(instrument: tuple[Instrument, SimController]) -> None:
    node, native = instrument
    dry: Obj = {
        "ref": "acquire",
        "cmd": "test",
        "rev": node.rev,
        "dry": True,
        "args": {"op": "cancel", "job": "nowhere"},
    }
    refusal(node, dry, "prereq")
    native.now = 510000
    refusal(node, params(node, "late", {"op": "start", "program": "p"}), "expired")
    assert native.state == "idle" and node.rev == 0
    assert not node.journal.fenced("acquire")
    native.now = 520000
    node.dispatch("write", params(node, "good", {"op": "start", "program": "p"}))
    refusal(node, {**dry, "rev": 1, "args": {"op": "start", "program": "p"}}, "busy")
    node.dispatch("stop", {"scope": "all", "cmd": "stop"})
    refusal(node, dry, "stop_latched")


def test_qualification_binds_digest_firmware_interface_and_launcher() -> None:
    install = installation(PRINTER)
    interface = SimController(PRINTER).interface
    record = install.qualification("print", "pause", interface)
    assert record
    assert install.qualification("print", "pause", "other") is None
    assert install.qualification("print", "start", interface) is None
    install.simulated = False
    assert install.qualification("print", "pause", interface) is None
    install.simulated = True
    install.site["fw"] = "sha256:" + "0" * 64
    assert install.qualification("print", "pause", interface) is None
    install.site["fw"] = record["fw"]
    record["does"] += " edited"
    assert install.qualification("print", "pause", interface) is None


def test_secret_fd_and_launch_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = decode((FIXTURES / f"{PRINTER}.config.json").read_bytes())
    reader, writer = os.pipe()
    with os.fdopen(writer, "wb") as f:
        f.write(b"private-fd-value")
    monkeypatch.setenv("access_code", "wrong-source")
    cfg = tmp_path / "config.json"
    data["config"]["access_code"] = {"secret_fd": reader}
    cfg.write_bytes(encode(data))
    types = {"address": "string", "access_code": "secret"}
    with pytest.raises(ValueError):
        Config.load(cfg, types, output=False)
    loaded = Config.load(cfg, types, output=True)
    assert loaded.secrets["access_code"] == b"private-fd-value"
    assert "private-fd-value" not in repr(loaded)
    with pytest.raises(OSError):
        os.fstat(reader)
    for invalid in ("plaintext", {"secret_fd": 2}, {"secret_fd": reader, "value": "oops"}):
        data["config"]["access_code"] = invalid
        cfg.write_bytes(encode(data))
        with pytest.raises(ValueError):
            Config.load(cfg, types, output=True)


def test_stdio_errors_and_fragment_discard(tmp_path: Path) -> None:
    node = Instrument(installation(PRINTER), SimController(PRINTER), Journal(":memory:"))

    def code(raw: bytes) -> int:
        return decode(node.exchange(raw + b"\n")[0])["error"]["code"]

    assert code(b'{"id":1,"id":2}') == -32700
    assert code(b'{"jsonrpc":"2.0","id":1,"method":"pair","params":{}}') == -32601
    assert code(b'{"jsonrpc":"2.0","id":1,"method":"hello","params":{}}') == -32602
    assert code(b'{"jsonrpc":"2.0","id":1,"method":"health","params":{}}') == -32000
    log = tmp_path / "stream"
    log.write_bytes(b"x" * (RX + 1) + b"\n{}\nunterminated")
    with log.open("rb") as stream:
        assert list(lines(stream.fileno(), lambda: None)) == [b"{}\n"]
    node.journal.db.close()


@pytest.mark.parametrize(
    ("name", "restart"), [(PRINTER, False), (TRAY, False), (SPECTRO, False), (SPECTRO, True)]
)
def test_simulator_launcher(tmp_path: Path, name: str, restart: bool) -> None:
    plan = simulator_plan(name)
    launcher = "driver_host" if name == TRAY else "authority"
    all_rows = map(decode, (FIXTURES.parent / "stdio-instrument.jsonl").read_bytes().splitlines())
    rows = [row for row in all_rows if row["fixture"] == name]
    chunks = (
        ([r for r in rows if r["n"] < 69], [r for r in rows if r["n"] >= 69])
        if restart
        else (rows,)
    )
    for chunk in chunks:
        with closing(start(plan, tmp_path, launcher)) as port:
            requests = "".join(r["line"] for r in chunk if r["dir"] == ">").encode()
            # Slower boards (a loaded Jetson) have exceeded 10 s here once; 30 s is a runner budget.
            stdout, _ = port.process.communicate(requests, timeout=30)
            assert port.process.returncode == 0
            assert stdout == "".join(r["line"] for r in chunk if r["dir"] == "<").encode()


def simulator_plan(name: str) -> Launch:
    driver = decode((FIXTURES / f"{name}.driver.json").read_bytes())
    driver["entry"] = [sys.executable, "-m", f"neuromast.adapters.{name.replace('-', '_')}"]
    install = installation(name)
    if name == SPECTRO:
        values, secrets = {"port": "sim"}, {}
    else:
        config = decode((FIXTURES / f"{name}.config.json").read_bytes())
        values = config["config"]
        secrets = {"access_code": b"scripted-test-secret"} if name == PRINTER else {}
        for key in secrets:
            del values[key]
    return launch_plan(
        driver,
        install.config.thing,
        values,
        secrets,
        install.config.ops,
        bool(install.actions),
        None,
    )


def test_stop_latch_survives_a_fresh_launcher_config(tmp_path: Path) -> None:
    plan = simulator_plan(SPECTRO)
    with closing(start(plan, tmp_path, "authority")) as port:
        session = StdioSession(port)
        boot = session.hello(plan.thing)["boot"]
        config = port.config
        assert config is not None
        stopped = session.call("stop", {"scope": "all", "cmd": "stop"})
        assert isinstance(stopped, Result) and stopped.result["latched"] is True

    with closing(start(plan, tmp_path, "authority")) as port:
        assert port.config != config and not config.exists()
        restarted = StdioSession(port)
        new_boot = restarted.hello(plan.thing)["boot"]
        health = restarted.call("health", {})
        domain = installation(SPECTRO).actions["acquire"]["nm:stop"]
        assert isinstance(health, Result) and health.result["latched"] == [domain]
        assert new_boot != boot
        denied = restarted.call("challenge", {"ref": "acquire", "cmd": "start", "ttl_ms": 2000})
        assert isinstance(denied, Error) and denied.refusal
        assert denied.refusal.reason == "stop_latched"


@pytest.mark.parametrize("ambiguous", [False, True])
def test_console_settlement_is_separate_from_release(
    instrument: tuple[Instrument, SimController],
    ambiguous: bool,
) -> None:
    node, native = instrument
    node.wall_ms = lambda: 100
    native.serial = 930
    node.dispatch("write", params(node, "lost", {"op": "start", "program": "tile"}))
    result = NativeRecord("completed", {"run": "R-0931"}, "R-0931", {"ref": "native:R-0931"})
    entry = NativeStart(100, "tile", result)
    if ambiguous:
        other = NativeStart(100, "tile", NativeRecord("completed", {"run": "panel"}, "panel"))
        assert not node.settle_start("lost", [entry, other])
        assert not node.settle_start("lost", [entry])
        assert "result" not in node.read({"cmd": "lost"})
    else:
        assert node.settle_start("lost", [entry])
        assert node.read({"cmd": "lost"})["result"] == result.result
        assert node.journal.job("lost", "acquire") == "R-0931"
    assert node.journal.fenced("acquire")


def test_result_parts_survive_process_restart(tmp_path: Path) -> None:
    path = tmp_path / "store"
    first = Journal(path)
    node = Instrument(installation(SPECTRO), SimController(SPECTRO), first, wall_ms=lambda: 100)
    payload = bytes(range(256)) * 8
    handle = node.result_handle(payload, "application/octet-stream", 300)["handle"]
    first.db.close()
    second = Journal(path)
    try:
        later = Instrument(
            installation(SPECTRO), SimController(SPECTRO), second, wall_ms=lambda: 399
        )
        chunks = [later.read({"handle": handle, "part": n}) for n in (0, 1)]
        assert all(c["of"] == 2 for c in chunks)
        assert b"".join(base64.b64decode(c["b64"]) for c in chunks) == payload
        with pytest.raises(Refusal, match="out_of_range"):
            later.read({"handle": handle, "part": 2})
        later.wall_ms = lambda: 400
        with pytest.raises(Refusal, match="expired"):
            later.read({"handle": handle, "part": 0})
    finally:
        second.db.close()
