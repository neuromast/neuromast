"""Review and approve the exact routine digest on a simulated console."""

from pathlib import Path
from tempfile import TemporaryDirectory

from tests.gateway.rig import AGENT, record
from tests.gateway.test_artifacts import owner_console
from tests.gateway.test_routines import routine_rig


def review(home: Path) -> None:
    rig = routine_rig(home)
    try:
        proposal = record("routine-propose-call.json")
        made = rig.gateway.routine(AGENT, proposal)
        rig.gateway.tick()
        replay = rig.gateway.routine(AGENT, {"action": "test", "id": made["id"]})
        assert replay["replay"]["passed"] and replay["replay"]["outputs_inhibited"]
        print("simulated replay: passed, outputs inhibited")

        console, owner = owner_console(rig)
        (pending,) = rig.service.pending()
        assert pending["subject_digest"] == made["digest"]
        label = console.label(pending)
        page = console.page()
        assert label in page and "outputs_inhibited" in page and made["digest"] in page
        print("simulated console:", label)

        ident = pending["id"]
        gesture = owner.get(console.approval_options(ident))
        approval = console.approve(ident, gesture)
        assert approval["subject_digest"] == made["digest"]
        print("simulated approval: exact digest recorded")

        proposal["routine"]["label"] += "!"
        revised = rig.gateway.routine(AGENT, proposal)
        assert revised["digest"] != approval["subject_digest"]
        print("simulated edit: new digest needs its own approval")
        assert rig.cable.writes == 0
    finally:
        rig.close()


if __name__ == "__main__":
    with TemporaryDirectory() as home:
        review(Path(home))
