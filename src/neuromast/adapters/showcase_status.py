"""Read-only plant showcase adapters for scripted vendor replies."""

import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

from .config import Config, Obj, digest, read_only
from .p1s import FIELDS, MqttClient, read_status_report, status_readings
from .stdio import Node, Refusal

SHELLY_STATUS_PATH = "/rpc/Switch.GetStatus?id=0"
SHELLY_FAULTS = {"overtemp", "overpower", "overvoltage", "undervoltage"}


def _property(kind: str, unit: str = "") -> Obj:
    return {
        "type": kind,
        "readOnly": True,
        "nm:type": "measure" if unit else "state",
        "nm:kind": "measured",
        "nm:fresh": {"period_s": 5, "max_age_s": 15},  # scripted replay settings
        **({"unit": unit} if unit else {}),
    }


class _StatusReplay(Node):
    def __init__(
        self,
        thing: str,
        title: str,
        model: str,
        properties: Obj,
        clock: Callable[[], int],
    ) -> None:
        install = read_only(
            Config(thing, "driver_host", {}, {}, {}),
            {"title": title, "version": {"model": model}, "properties": properties},
            digest(Path(__file__).read_bytes()),
        )
        install.simulated = True
        super().__init__(install, clock=clock)
        self.faults: list[str] = []

    def status(self) -> tuple[list[Obj], list[str]]:
        raise NotImplementedError

    def samples(self, refs: list[str]) -> Obj:
        if any(ref not in self.install.installed["properties"] for ref in refs):
            raise Refusal("unsupported", "refs")
        why = "no_response"
        try:
            pack, self.faults = self.status()
        except TimeoutError as exc:
            self.faults = ["report_timeout"]
            # No new sample was observed. Let WorldState age the previous reading in place.
            raise Refusal("unavailable", "report", retry="later") from exc
        except OSError:
            pack, self.faults = [], ["disconnected"]
        except ValueError:
            pack, self.faults = [], ["invalid_report"]
            why = "fault"
        by_ref = {reading["n"]: reading for reading in pack}
        sample: Obj = {"pack": [by_ref[ref] for ref in refs if ref in by_ref]}
        if missing := [{"n": ref, "why": why} for ref in refs if ref not in by_ref]:
            sample["unknown"] = missing
        return sample

    def health(self) -> Obj:
        return super().health() | {"faults": list(self.faults)}


class ShellyStatusReplay(_StatusReplay):
    def __init__(self, thing: str, get: Callable[[str], Obj], clock: Callable[[], int]) -> None:
        super().__init__(
            thing,
            "Shelly Plus Plug UK status replay",
            "shelly-plus-plug-uk-replay@0.1.0",
            {"output": _property("boolean"), "apower": _property("number", "W")},
            clock,
        )
        self._get = get

    def status(self) -> tuple[list[Obj], list[str]]:
        report = self._get(SHELLY_STATUS_PATH)
        if type(report.get("id")) is not int or report["id"] != 0:
            raise ValueError("unexpected Shelly switch id")
        output: object = report.get("output")
        watts: object = report.get("apower")
        pack: list[Obj] = []
        if type(output) is bool:
            pack.append({"n": "output", "vb": output})
        if (
            isinstance(watts, int | float)
            and not isinstance(watts, bool)
            and -sys.float_info.max <= watts <= sys.float_info.max
        ):
            pack.append({"n": "apower", "u": "W", "v": watts})
        errors: object = report.get("errors", [])
        if not isinstance(errors, list):
            raise ValueError("expected a Shelly error list")
        faults = sorted(
            {
                err if isinstance(err, str) and err in SHELLY_FAULTS else "switch_fault"
                for err in cast(list[object], errors)
            }
        )
        return pack, faults


class P1SStatusReplay(_StatusReplay):
    def __init__(self, thing: str, client: MqttClient, clock: Callable[[], int]) -> None:
        super().__init__(
            thing,
            "Bambu P1S status replay",
            "bambu-p1s-replay@0.1.0",
            {
                ref: _property("number" if unit else "string", unit)
                for ref, (_, unit) in FIELDS.items()
            },
            clock,
        )
        self._client = client

    def status(self) -> tuple[list[Obj], list[str]]:
        report = read_status_report(self._client)
        faults = ["job_failed"] if report.get("gcode_state") == "FAILED" else []
        return status_readings(report), faults
