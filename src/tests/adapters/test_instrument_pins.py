"""TQ-2: the instrument adapter's own write refusals: the admission and the input schema.

Each write goes through `dispatch` with a fresh challenge, against a fake MQTT printer that
records anything published. Simulated only.
"""

from collections.abc import Iterator

import pytest

from neuromast.adapters.config import Installation, Obj
from neuromast.adapters.instrument import Journal
from neuromast.adapters.p1s import PrinterAdapter
from neuromast.adapters.stdio import Refusal

from .test_p1s import FakeMqtt, commissioned

LIGHT = "chamber_light"


@pytest.fixture
def journal() -> Iterator[Journal]:
    opened = Journal(":memory:")
    yield opened
    opened.db.close()


def admitted(adapter: PrinterAdapter, cmd: str, for_ms: int, **adm: str) -> Obj:
    """A light pulse write carrying the nonce and end of a fresh challenge for `cmd`."""
    given = adapter.dispatch("challenge", {"ref": LIGHT, "cmd": cmd, "ttl_ms": 2000})
    assert given is not None
    proof = {"nonce": given["nonce"], "end": given["end"]} | adm
    return {"ref": LIGHT, "cmd": cmd, "args": {"for_ms": for_ms}, "rev": given["rev"], "adm": proof}


def refusal(adapter: PrinterAdapter, write: Obj) -> Obj:
    with pytest.raises(Refusal) as refused:
        adapter.dispatch("write", write)
    return refused.value.data


def test_a_write_with_a_forged_nonce_is_refused(journal: Journal) -> None:
    fake = FakeMqtt()
    adapter = PrinterAdapter(commissioned(), fake, journal)
    data = refusal(adapter, admitted(adapter, "forged", 200, nonce="0" * 16))
    assert (data["reason"], data["field"]) == ("expired", "adm")
    assert not fake.sent


def test_an_admission_for_another_cmd_admits_nothing(journal: Journal) -> None:
    fake = FakeMqtt()
    adapter = PrinterAdapter(commissioned(), fake, journal)
    write = admitted(adapter, "admitted", 200) | {"cmd": "other"}
    data = refusal(adapter, write)
    assert (data["reason"], data["field"]) == ("expired", "adm")
    assert not fake.sent


def test_args_outside_the_actions_input_schema_are_refused(journal: Journal) -> None:
    fake = FakeMqtt()
    install: Installation = commissioned()
    schema = {"type": "object", "properties": {"for_ms": {"type": "integer", "maximum": 300}}}
    install.actions[LIGHT]["input"] = schema
    adapter = PrinterAdapter(install, fake, journal)
    data = refusal(adapter, admitted(adapter, "loud", 400))  # inside max_on_ms, outside input
    assert (data["reason"], data["field"]) == ("prereq", "args")
    assert not fake.sent
