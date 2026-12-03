"""Exercise the edge samples through the gateway and a Neuromast MCP session."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

import anyio
from mcp import Client

from neuromast.adapters.config import FIXTURES, Obj, decode, digest, encode
from neuromast.gateway.admission import AuthorityClient, InProcess
from neuromast.gateway.authority import Service
from neuromast.gateway.driver_host import DriverHost, StdioPort, StdioSession
from neuromast.gateway.gateway import Gateway
from neuromast.gateway.journal import Journal
from neuromast.gateway.records import record_digest
from neuromast.gateway.times import parse_iso, system_clock
from neuromast.mcp.server import build_server
from neuromast.wiring import Local, Opened
from neuromast.workers.edge.worker import RESULT, build_worker

PRINCIPAL = "agent:edge-sample"
SCRIPTED_AT = "2026-11-26T18:10:00Z"


def gateway(folder: Path, stack: ExitStack, subjects: list[str]) -> Gateway:
    grant = decode((FIXTURES / "records" / "grant-reader.json").read_bytes())
    grant |= {
        "id": "grant:edge-sample",
        "principal": PRINCIPAL,
        "purpose": "Read the edge sample",
        "subjects": subjects,
        "expires": "2099-01-01T00:00:00Z",
    }
    grant["attention"]["routes"] = [grant["route"]]
    service = stack.enter_context(closing(Service(folder / "authority.db", system_clock)))
    service.put_grant(grant | {"digest": record_digest(grant)})
    journal = stack.enter_context(closing(Journal(":memory:", os.urandom(32), system_clock)))
    return Gateway(
        journal,
        DriverHost(system_clock),
        AuthorityClient(InProcess(service)),
        system_clock,
        site="edge sample",
    )


def seed(core: Gateway) -> None:
    """Give the sample gateway a scripted history and an owner-origin note."""
    thing = {
        "id": "urn:nm:thing:ed9e000000000000",
        "nm:site": {"attest": "none", "installation": "basil"},
        "properties": {
            ref: {"nm:kind": "measured", "enum": choices}
            for ref, choices in {
                "soil_state": ["dry", "moist"],
                "lamp_state": ["on", "off"],
            }.items()
        },
    }
    core.state.ingest(
        thing,
        {
            "boot": "scripted",
            "seq": 1,
            "pack": [{"n": "soil_state", "vs": "dry"}, {"n": "lamp_state", "vs": "off"}],
        },
        parse_iso(SCRIPTED_AT),
        True,
    )
    core.journal.append(
        "note",
        {
            "route": "route:second-host",
            "note": {
                "id": "occ:scripted-watering",
                "subject": "basil",
                "kind": "synthetic",
                "origin": "owner",
                "at": "2026-11-26T18:20:00Z",
                "facts": [
                    {
                        "subject": "basil",
                        "fact": "watering",
                        "state": "fresh",
                        "value": "watered the basil after checking dry soil",
                        "world_text": True,
                    }
                ],
            },
        },
        key="occ:scripted-watering",
    )


def export_corpus(core: Gateway, path: Path) -> None:
    """Use only the facts and notes the observe grant can see, with their source references."""
    snapshot: Obj = dict(core.observe(PRINCIPAL, {"mode": "snapshot", "subject": "basil"}))
    log: Obj = dict(core.observe(PRINCIPAL, {"mode": "log", "cursor": "j0", "kinds": ["note"]}))
    records: list[Obj] = []
    for fact in snapshot["facts"]:
        if fact["value"] is None:
            continue
        topic = fact["fact"].replace("_", " ")
        records.append(
            {
                "id": f"fact:{fact['subject']}/{fact['fact']}#{fact['journal_rev']}",
                "kind": "fact",
                "text": f"{fact['subject']} {topic}: {fact['value']} at {fact['observed']}",
            }
        )
    for entry in log["entries"]:
        note = entry["note"]
        text = "; ".join(f"{fact['fact']}: {fact['value']}" for fact in note.get("facts", []))
        if text:
            records.append({"id": note["id"], "kind": "note", "text": f"{text} at {note['at']}"})
    path.write_text(json.dumps({"records": records[-64:]}) + "\n")


def scripted_corpus(folder: Path, path: Path) -> None:
    with ExitStack() as stack:
        core = gateway(folder, stack, ["basil"])
        seed(core)
        export_corpus(core, path)


def start(
    sample: Path, tmp: Path, assets: Path | None, query: str | None, corpus: Path | None
) -> Opened:
    with ExitStack() as stack:
        config = sample / "worker.json"
        scenario = decode((sample / "scenario.json").read_bytes())
        core = gateway(tmp, stack, [scenario["title"], "basil"])
        if sample.name == "local-search" and corpus is None:
            corpus = tmp / "corpus.json"
            seed(core)
            export_corpus(core, corpus)
        prepared = build_worker(config, assets=assets, corpus=corpus, query=query)
        args = [sys.executable, "-m", "neuromast.workers.edge", "--config", str(config)]
        for flag, value in (("--assets", assets), ("--corpus", corpus), ("--query", query)):
            if value is not None:
                args.extend((flag, str(value)))
        process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        port = stack.enter_context(closing(StdioPort(process, reply_s=90 if assets else 5)))
        session = StdioSession(port)
        session.hello(prepared.install.config.thing)
        core.drivers.attach(prepared.install.installed, session, simulated=assets is None)
        core.tick()
        return core, stack.pop_all().close


async def run(
    sample: Path, assets: Path | None, query: str | None = None, corpus: Path | None = None
) -> Obj:
    with tempfile.TemporaryDirectory() as scratch:
        local = Local(lambda: start(sample, Path(scratch), assets, query, corpus), {})
        with closing(local):
            async with Client(build_server(local, PRINCIPAL)) as client:
                description = await client.call_tool("nm_describe", {})
                assert not description.is_error and description.structured_content is not None
                thing = description.structured_content["things"][0]["id"]
                result = await client.call_tool("nm_describe", {"what": "thing", "id": thing})
                assert not result.is_error and result.structured_content is not None, result
                installed = result.structured_content["thing"]
                assert not installed["actions"] and result.structured_content["scopes"] == [
                    "observe"
                ]
                observation = await client.call_tool("nm_observe", {"mode": "snapshot"})
                assert not observation.is_error and observation.structured_content is not None
                facts = observation.structured_content["facts"]
                (fact,) = [row for row in facts if row["fact"] == RESULT]
                assert fact["kind"] == "inferred" and fact["state"] == "fresh", fact
                assert fact["world_text"] is True
                assert fact.get("simulated", False) == (assets is None), fact
                data = decode(fact["value"].encode())
                assert data["model"] == installed["properties"][RESULT]["model_provenance"]
                return {"kind": fact["kind"], "state": fact["state"], **data}


def report(sample: Path, data: Obj, *, scripted: bool) -> str:
    model = data["model"]
    lines = [
        f"{'scripted' if scripted else 'real-run'} | {data['kind']} | {data['state']}",
        f"{model['id']} | {model['licence']} | {model['provenance']}",
    ]
    if sample.name == "detect-objects":
        for label, count in data["counts"].items():
            evidence = count["confidence"]
            confidence = "none" if evidence is None else f"{evidence:.4f}"
            lines.append(f"{label}: {count['count']} (confidence {confidence})")
    elif sample.name == "zero-shot-shelf":
        pixel = {
            item["region"]: item.get("cls", item.get("why"))
            for item in data["pixel_baseline"]["items"]
        }
        for name, pocket in data["regions"].items():
            label = pocket["label"]
            reference = pocket["reference"]
            lines.append(
                f"{name}: pixel {pixel[name]} | zero-shot {label} ({pocket['confidence']:.4f}) | "
                f"reference {reference['label']} (distance {reference['distance']:.6f}, "
                f"threshold {reference['threshold']:.2f})"
            )
    elif sample.name == "read-a-label":
        for name, token in data["tokens"].items():
            evidence = token["confidence"]
            confidence = "none" if evidence is None else f"{evidence:.4f}"
            lines.append(f"{name}: {token['text'] or 'unread'} (confidence {confidence})")
    elif sample.name == "voice-note":
        for segment in data["segments"]:
            lines.append(f"{segment['start_s']:.2f}s-{segment['end_s']:.2f}s: {segment['text']}")
    elif sample.name == "summarise-facts":
        lines.append(data["summary"])
        lines.append("Sources: " + ", ".join(row["ref"] for row in data["source_facts"]))
    elif sample.name == "camera-check":
        lines.append(f"{data['frames']} synthetic frames processed")
        lines.extend(f"{label}: {count}" for label, count in data["label_counts"].items())
    else:
        for match in data["matches"]:
            lines.append(f"{match['kind']} {match['score']:.5f}: {match['text']}")
    return "\n".join(lines) + "\n"


def main(sample: Path) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--query")
    args = parser.parse_args()
    data = anyio.run(run, sample, args.assets, args.query, args.corpus)
    output = report(sample, data, scripted=args.assets is None)
    if args.assets is None:
        if sample.name != "camera-check":
            payload = {key: value for key, value in data.items() if key not in ("kind", "state")}
            evidence = decode((sample / "results.real.json").read_bytes())
            assert digest(encode(payload)) == evidence["output_digest"]
        assert output == (sample / "output.txt").read_text(), output
    print(output, end="")
