"""Every error the public API raises. A refusal is not among them: it is a `Refusal` value."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .contract.canonical import Json


class NeuromastError(Exception):
    """The base of every Neuromast error."""


class ServerError(NeuromastError):
    """The server did not start, or the connection to it broke."""


class ToolError(NeuromastError):
    """A tool gave no valid answer; the message says what to read before trying again."""


class UnconfirmedError(ServerError):
    """An `nm_request` went out but its reply was lost, so its effect may have happened.

    Read the outcome with `Client.command(cmd)`; never send the request again.
    """

    def __init__(self, cmd: str, cause: object, *, stop: bool = False) -> None:
        advice = f"Read it with Client.command({cmd!r}); do not send it again."
        if stop:
            advice = (
                "Use the local stop immediately and verify the equipment locally. "
                f"With observe permission, check Client.command({cmd!r}). "
                "Otherwise ask the owner to check that command. Either way, do not send it again."
            )
        super().__init__(
            f"nm_request {cmd} lost its reply ({cause}), so the outcome is unknown. {advice}"
        )
        self.cmd = cmd
        """The request's command id, to read its outcome by."""


class FleetToolError(ToolError):
    """Structured refusal or unsuccessful cycle, without echoing device data in the message."""

    def __init__(self, data: "dict[str, Json]") -> None:
        self.data = data
        outcome = data.get("outcome")
        receipt = data.get("receipt")
        if outcome == "recorded" and isinstance(receipt, Mapping):
            # "recorded" describes the lookup. Report the original failure.
            outcome = receipt.get("outcome") or outcome
        self.reason = str(data.get("error") or outcome or "fleet_error")
        self.next = str(data.get("next") or "read_status")
        super().__init__(f"Fleet call returned {self.reason}. Next step is {self.next}.")


class FleetOutcomeUnknown(ServerError):
    """The connection failed after a state-changing fleet call was submitted."""

    def __init__(self, operation: str, state_id: str | None) -> None:
        self.operation = operation
        self.state_id = state_id
        lookup = (
            f"Client.fleet('history', receipt={state_id!r})"
            if state_id is not None
            else "Client.fleet('status')"
        )
        super().__init__(
            f"The outcome of fleet {operation} is unknown. Reconnect and read "
            f"{lookup} before any further change."
        )
