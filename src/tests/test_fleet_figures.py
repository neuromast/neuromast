"""Check the diagrams against the split-site programs and the actual status response."""

from pathlib import Path
from unittest.mock import patch

import pytest

from neuromast.fleet import (
    Fleet,
    Program,
    Site,
    boards,
    cycle,
    freshness,
    initialize,
    peers,
    runtime,
)
from neuromast.fleet.models import Generation, Ollama
from neuromast.fleet.schema import Generate, Model, Obj, decode
from neuromast.gateway.times import system_clock

from .test_figures import EXAMPLES, SVG, THEMES, root, visible_text


def labels(name: str, role: str, theme: str) -> list[str]:
    nodes = root(name, theme).iter(f"{SVG}text")
    return [t.text or "" for t in nodes if t.get("class") == role]


def example(name: str) -> Obj:
    return decode((EXAMPLES / "fleet" / f"{name}.json").read_bytes())


@pytest.mark.parametrize("theme", THEMES)
def test_overview_describes_the_shipped_two_site_program(theme: str) -> None:
    assert labels("edge-system", "board", theme) == ["Pico", "Pi Zero 2 W", "ESP32", "Jetson"]
    words = visible_text(root("edge-system", theme))
    assert words.count("USB") == 2 and "SSH" in words and "MCP" in words
    station = example("pi-pico-site")["devices"]
    assert station["pi"]["kind"] == "pi_zero_2w" and station["pot"]["kind"] == "pico"
    devices = example("pi-jetson-site")["devices"]
    assert devices["edge"]["kind"] == "jetson" and devices["room"]["kind"] == "esp32"
    assert devices["satellite"]["channels"] == {"dry_index": "dry_index"}
    steps = example("pi-jetson-program")["steps"]
    for name in ("advice", "summary"):
        inputs = " + ".join(steps[name]["inputs"]).replace("_", " ")
        assert inputs in words.lower()
    assert devices["edge"]["models"][steps["summary"]["model"]]["tag"] in words
    assert " or ".join(steps["summary"]["choices"]) in words
    assert labels("edge-deployment", "command", theme) == ["watch", "status", "rollback", "stop"]
    deployment = visible_text(root("edge-deployment", theme))
    assert "All checks pass and results are fresh" in deployment
    assert "A check fails or data is stale or missing" in deployment


def test_temperature_branch_reaches_both_consumers_inside_the_jetson() -> None:
    """A label alone cannot distinguish the two inputs to the classifier."""
    svg = root("edge-system", "light")
    arrows = [
        [tuple(map(int, p.split())) for p in el.attrib["d"][1:].split(" L")]
        for el in svg.findall(f"{SVG}path[@marker-end]")
    ]
    junction = svg.find(f"{SVG}circle[@r='4.5']")
    assert junction is not None
    x, y = int(junction.attrib["cx"]), int(junction.attrib["cy"])
    model = next(a for a in arrows if a[0][0] == x and a[0][1] < y < a[-1][1])
    classifier = next(a for a in arrows if a[0] == (x, y))
    for target, route in (("Local model", model), ("Classifier", classifier)):
        text = next(el for el in svg.iter(f"{SVG}text") if el.text == target)
        tx, ty = float(text.attrib["x"]), float(text.attrib["y"])
        # Both arrowheads should touch the box that contains the target label.
        ax, ay = route[-1]
        assert any(
            int(r.attrib["x"])
            < min(ax, tx)
            <= max(ax, tx)
            < int(r.attrib["x"]) + int(r.attrib["width"])
            and int(r.attrib["y"]) == ay + 2
            and ay + 2 < ty < ay + 2 + int(r.attrib["height"])
            for r in svg.findall(f"{SVG}rect[@x]")
        )


def scripted_model(model: Model, step: Generate, inputs: Obj) -> Generation:
    return Generation("inspect" if inputs["advice"]["value"] == "inspect_pot" else "wait", None)


def test_lost_link_and_recovery_match_every_cell_of_the_freshness_figure(tmp_path: Path) -> None:
    """Use real plans, approvals, deployment and history. Script only hardware and time."""
    source = tmp_path / "pi"
    initialize(source, Site.model_validate(example("pi-pico-site")))
    now = system_clock()
    with (
        patch.object(cycle, "system_clock", side_effect=lambda: now),
        patch.object(runtime, "system_clock", side_effect=lambda: now),
        patch.object(freshness, "elapsed_ms", side_effect=lambda: now),
        patch.object(boards, "host_info", return_value={"pi_zero_2w": True, "jetson": True}),
        patch.object(boards, "sample", return_value=example("pi-pico-readings")) as usb,
        patch.object(cycle, "host_read", return_value=1024),
        patch.object(peers, "fetch") as ssh,
        patch.object(Ollama, "verify"),
        patch.object(Ollama, "generate", side_effect=scripted_model) as generate,
    ):
        with Fleet(source) as station:
            pi = station.plan(Program.model_validate(example("pi-pico-program")))["revision"]
            station.authorize(pi, approve=True)
            assert station.deploy(pi)["outcome"] == "ok"
            ssh.return_value = peers.export(station.status(), pi, ["dry_index"])["facts"]
        host = tmp_path / "jetson"
        site = example("pi-jetson-site")
        site["devices"]["satellite"]["revision"] = pi
        initialize(host, Site.model_validate(site))
        usb.return_value = example("pi-jetson-readings")
        program = example("pi-jetson-program")
        with Fleet(host) as fleet:
            revision = fleet.plan(Program.model_validate(program))["revision"]
            with pytest.raises(PermissionError):
                fleet.deploy(revision)
            generate.assert_not_called()
            fleet.authorize(revision, approve=True)
            assert fleet.deploy(revision)["outcome"] == "ok"
            linked = fleet.status()

            now += 10_000
            ssh.side_effect = OSError("link down")
            usb.return_value["temperature"] += 1
            generate.reset_mock()
            assert fleet.run(revision)["outcome"] == "degraded"
            offline = fleet.status()
            generate.assert_not_called()
            facts = offline["last"]["facts"]
            assert facts["temperature"]["value"] != linked["last"]["facts"]["temperature"]["value"]
            assert facts["summary"]["value"] is None
            assert facts["summary"]["last_valid"]["value"] == "inspect"

            # The same missing input prevents a replacement program from going live.
            now += 10_000
            replacement = fleet.plan(Program.model_validate(program | {"name": "new"}))["revision"]
            fleet.authorize(replacement, approve=True)
            assert fleet.deploy(replacement)["outcome"] == "failed"
            assert fleet.status()["active"] == revision

            now += 10_000
            ssh.side_effect = None
            assert fleet.run(revision)["outcome"] == "ok"
            restored = fleet.status()

    cycles = [linked, offline, restored]
    for theme in THEMES:
        names = labels("edge-freshness", "step", theme)
        assert set(names) == program["steps"].keys()
        assert labels("edge-freshness", "health", theme) == [s["health"] for s in cycles]
        assert labels("edge-freshness", "state", theme) == [
            s["last"]["facts"][key]["state"] for key in names for s in cycles
        ]
