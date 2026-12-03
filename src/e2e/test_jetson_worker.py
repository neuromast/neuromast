"""Opt-in check of the Jetson camera worker's live readings over stdio."""

import json
import sys
from pathlib import Path
from typing import cast

from neuromast.adapters.config import Config
from neuromast.conformance.transport import RX, Exchange, Target, open_target


def test_jetson_camera_worker(jetson_config: Path, tmp_path: Path) -> None:
    config = Config.load(
        jetson_config,
        {"camera": "string", "frames": "string", "calibration": "string"},
        output=False,
    )
    camera = Path(config.values["camera"]).resolve()
    assert camera.is_relative_to(Path("/dev")) and camera.is_char_device(), (
        "Set camera to the live video device in the owner-provided worker config"
    )
    # Keep the calibration at its original location and make recorded fallback empty.
    values = config.values | {
        "camera": str(camera),
        "calibration": str((jetson_config.parent / config.values["calibration"]).absolute()),
        "frames": "no-recorded-frames",
    }
    live_config = tmp_path / "camera.json"
    live_config.write_text(
        json.dumps({"thing": config.thing, "launched_by": config.launched_by, "config": values})
    )
    command = (sys.executable, "-m", "neuromast.workers.camera", "--config", str(live_config))
    with open_target(Target("stdio", command=command)) as port:
        exchange = Exchange(port, serial=False)
        hello = exchange.request(
            "hello", {"v": "nm05", "thing": config.thing, "rx": RX}, "hello.result_stdio"
        )
        peer_rx = hello["rx"]
        assert isinstance(peer_rx, int)
        exchange.peer_rx = peer_rx
        described = exchange.request("describe", {}, "describe.result")
        assert sorted(cast(list[str], described["refs"])) == ["lens", "tray", "tray_frame"]
        result = exchange.request("read", {"refs": ["lens", "tray"]}, "read.result")

    assert result["boot"] == hello["boot"]
    assert result["pack"] == [{"n": "lens", "vs": "clear"}], "No clear live camera reading"
    claims = result.get("claims")
    assert isinstance(claims, list) and len(claims) == 1, "No live tray claim"
    (claim,) = claims
    assert isinstance(claim, dict) and claim["n"] == "tray"
    items = claim["items"]
    assert isinstance(items, list) and items
    for item in items:
        assert isinstance(item, dict) and item.get("cls") in ("empty", "occupied")
