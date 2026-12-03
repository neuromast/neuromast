"""Every error the public API raises. A refusal is not among them: it is a `Refusal` value."""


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

    def __init__(self, cmd: str, cause: object) -> None:
        super().__init__(
            f"nm_request {cmd} lost its reply ({cause}), so the outcome is unknown. "
            f"Read it with Client.command({cmd!r}); do not send it again."
        )
        self.cmd = cmd
        """The request's command id, to read its outcome by."""
