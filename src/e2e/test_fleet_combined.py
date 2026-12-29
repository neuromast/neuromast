"""Deploy the mixed program over MCP to two scripted serial ports and a Linux host."""

import os
import pty
import shutil
import sys
import tty
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from typing import Any

import pytest

from neuromast import Client, Options, Refusal
from neuromast.fleet import Fleet, Site, boards, initialize
from neuromast.fleet.schema import Obj, decode
from tests.fleet.test_boards import MACHINE, TARGET

from .test_fleet_usb import DHT, device

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "fleet"


def pins(source: str, platform: str) -> str:
    identity = "0000000000000000" if platform == "rp2" else "111111111111"
    machine = MACHINE.replace(TARGET, identity).replace(
        "[300,900,20]", "[28000,27000,31000,23000,27800]"
    )
    return source.replace(boards.IDENTITY, machine + f"family = {platform!r}\n", 1)


async def exercise(home: Path, name: str) -> None:
    program = decode((EXAMPLES / f"{name}-program.json").read_bytes())
    readings = decode((EXAMPLES / "bench-readings.json").read_bytes())
    command = [
        sys.executable,
        "-m",
        "neuromast.cli",
        "fleet",
        "--home",
        str(home),
        "serve",
        "--operate",
    ]
    async with Client(Options(server=command, timeout_s=600)) as client:

        async def call(tool: str, **args: Any) -> Obj:
            result = await client.call("nm_fleet_" + tool, args)
            assert not isinstance(result, Refusal), result
            return dict(result)

        rev = (await call("plan", program=program))["revision"]
        report = await call("preflight", revision=rev)
        assert report["next"] == "owner_review", report
        replay = await call("replay", revision=rev, readings=readings)
        assert replay["facts"]["advice"]["value"] == "inspect_pot"
        with Fleet(home) as owner:
            assert set(owner.review(rev, owner=True)["board_programs"]) == {"pot", "room"}
            owner.authorize(rev, approve=True)
        result = await call("deploy", revision=rev)
        assert result["outcome"] == "ok", result
        for key in ("humidity", "temperature", "raw", "dry_index", "advice"):
            assert result["facts"][key]["value"] == replay["facts"][key]["value"]
        assert result["facts"]["memory"]["value"] > 0
        if name == "jetson":
            assert [c["passed"] for c in result["checks"]] == [True, True]
            assert result["facts"]["summary"]["value"] == "inspect"
        assert not (await call("stop"))["running"]


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["bench", "jetson"])
async def test_combined_program(name: str, tmp_path: Path, request: pytest.FixtureRequest) -> None:
    pytest.importorskip("mpremote")
    if sys.platform != "linux" or not shutil.which("micropython"):
        pytest.skip("use Linux with the MicroPython Unix port on PATH")
    site = decode((EXAMPLES / f"{name}-site.json").read_bytes())
    host = site["devices"]["edge"]
    host["kind"] = "linux"
    if name == "jetson":
        port = request.config.getoption("--fleet-ollama-port")
        if port is None:
            pytest.skip("provide --fleet-ollama-port for the local model test")
        host["ollama_port"] = port
        assert host["models"]["local"]["allow_pull"] is False
    stop = Event()
    (tmp_path / "dht.py").write_text(DHT)
    tasks: list[Future[None]] = []
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
        try:
            for key in ("pot", "room"):
                config = site["devices"][key]
                master, slave = pty.openpty()
                stack.callback(os.close, master)
                stack.callback(os.close, slave)
                tty.setraw(slave)
                config["port"] = os.ttyname(slave)
                tasks.append(
                    pool.submit(device, master, tmp_path, config["kind"], False, stop, pins)
                )
            home = tmp_path / "fleet"
            initialize(home, Site.model_validate(site))
            await exercise(home, name)
            assert (tmp_path / "measurements").read_text() == "1"
        finally:
            stop.set()
            for task in tasks:
                task.result(timeout=10)
