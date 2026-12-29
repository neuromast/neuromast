"""Read selected facts from a second installation. No remote control operations."""

import shutil
from typing import Literal

from pydantic import Field

from neuromast.private_file import private_opener

from . import process
from .schema import Name, Obj, Peer, Revision, Scalar, Spec, decode


class SharedFact(Spec):
    kind: Literal["measured", "computed", "inferred"]
    state: Literal["fresh", "unknown"]
    observed: str = Field(min_length=1, max_length=40)
    valid_until: str = Field(min_length=1, max_length=40)
    simulated: bool
    value: Scalar | None
    unit: str | None = Field(default=None, max_length=64)


class Snapshot(Spec):
    version: Literal[1]
    revision: Revision
    facts: dict[Name, SharedFact] = Field(min_length=1, max_length=32)


def export(status: Obj, revision: str, steps: list[str]) -> Obj:
    """The owner chooses the exact program and exported steps in a fixed SSH command."""
    if not status["running"] or not status.get("enabled") or status["active"] != revision:
        raise ValueError("the approved source revision must be active and running")
    facts = status.get("last", {}).get("facts", {})
    if not steps or len(set(steps)) != len(steps) or any(name not in facts for name in steps):
        raise ValueError("choose distinct steps from the active program")
    # Deliberately omit the program, other readings, history, bindings and driver details.
    selected = {
        name: {key: facts[name][key] for key in SharedFact.model_fields if key in facts[name]}
        for name in steps
    }
    # A local model can emit more text than the peer scalar contract permits.
    # Do not truncate advice, send a partial value or drop unrelated readings.
    for fact in selected.values():
        value = fact.get("value")
        if isinstance(value, str) and not 1 <= len(value) <= 512:
            fact.update(state="unknown", value=None)
    return Snapshot.model_validate(
        {"version": 1, "revision": revision, "facts": selected}
    ).model_dump()


def ssh_client(peer: Peer) -> str:
    executable = shutil.which("ssh", path="/usr/bin:/bin")
    if not executable:
        raise ValueError("install the OpenSSH client")
    with open(peer.ssh_config, "rb", opener=private_opener):
        pass
    return executable


def fetch(peer: Peer) -> Obj:
    # The alias, SSH configuration and host keys are provisioned locally. Use a fixed
    # request and an independently restricted key on the source host.
    argv = [
        ssh_client(peer),
        "-F",
        peer.ssh_config,
        "-T",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=5",
        "-oForwardAgent=no",
        "-oForwardX11=no",
        "-oPermitLocalCommand=no",
        "-oClearAllForwardings=yes",
        "-oControlPath=none",
        peer.ssh_alias,
        "neuromast-snapshot",
    ]
    data = Snapshot.model_validate(decode(process.exchange(argv, b"", timeout=30)))
    if data.revision != peer.revision:
        raise ValueError("peer revision changed")
    return {name: fact.model_dump() for name, fact in data.facts.items()}
