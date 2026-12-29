"""The gateway core: journal, world state, rules, notes, receipts, the driver host and executor.

Simulated only: nothing here has run against a real board or a hosted model.

**The API the MCP server calls.** Build a `Gateway` (see "Wiring" below) and pass each call the
principal the server authenticated. Results are the tools' `structuredContent`, already in the
shapes of `schemas/tools/*.result.json`. A refusal is the `refused` member, never an exception.

- `scopes(principal) -> list[Scope]`: list only the tools these scopes allow (SP-7).
- `describe(principal, params) -> nm_describe.result`: the card; `what` of `thing`,
  `objective`, `grant` or `approvals` adds that record. Needs `observe`.
- `observe(principal, params) -> nm_observe.result`: `snapshot` with its cursor from one journal
  revision (SP-11); `changes` and `log` after a cursor or a time, with `gap: true` and a fresh
  snapshot when retention cut it; `history`; `command` by `cmd`. Needs `observe`.
- `objective(principal, params) -> nm_objective.result`: `propose`, `test` (replay), `arm`,
  `pause`, `resume`, `retire`, `status`. Needs `watch`. A rule that needs the console comes back
  refused with `field: approval`, and the gateway queues it there; nothing here approves.
- `request(principal, params) -> nm_request.result`: `dry_run`, `request`, `stop`. The one
  executor; a lost reply is `state: unknown`, never resent.
- `routine(principal, params) -> nm_routine.result`: rules that act: `propose` (queued at the
  console by digest), `test` with outputs inhibited, `retune` inside approved ranges, `status`,
  `list`. The loop arms a rule once the owner approves its exact digest (SP-20). Needs `act`.
- `calibrate(principal, ref, points)`: two `(raw, index)` references. Needs `setup`.
- `notes(principal, cursor) -> {notes, cursor, gap}`: the poll route for `nm.note`; it logs a
  retrieval, which proves only that the client fetched it.
- `deliverable(principal, note_id) -> bool`: recheck before each push (revocation, route,
  purchase isolation, SP-30). Then `record_delivery(note_id, subscription, attempt, status)`.
- `record_run(note_id, run_id | None)`: a run is `seen` only with a host-reported run id.
- `tick() -> list[Note]`: the loop: reads due, events, builders, rules, collapses. New notes
  come back for delivery and stay readable by cursor (SP-10).

`describe`, `observe`, `objective`, `calibrate` and `notes` raise `ScopeError` when the
principal lacks the scope; `observe` raises `ValueError` on input outside its schema. Every call
is reported to the authority service as an authenticated call: the liveness a host can assert.

**Wiring.** Start the authority process with the service configuration in the setup guide.
Connect with `AuthorityClient(UnixSocket(socket_path, authority_uid))`. Create the journal with
`Journal(path, key, clock)`. On the `DriverHost(clock)`, call
`attach(description, SerialSession(port, thing, client.link_key(thing)), simulated)` after
`hello()`, then build
`Gateway(journal, drivers, client, clock)`. `port` is any byte stream with `write` and `read`,
such as `neuromast.sim.port.SimPort`. `SerialSession` accepts a `reopen` callback if the
transport needs to replace a dead stream. The callback owns closing the old port and returning
the replacement, or raises `OSError` while the port is unavailable. The gateway retries from
`tick` using an elapsed-time clock. The gateway's wall clock returns milliseconds since epoch.

**Apart from the agent.** Approval exists only in `console.py`, served by the authority
process on loopback with mutual TLS and WebAuthn user verification. Device keys exist only in
`authority.py`.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .admission import AuthorityClient, ChildProcess, InProcess
    from .driver_host import DriverHost, Launch, SerialSession, StdioSession, launch_plan, start
    from .gateway import Gateway, ScopeError
    from .journal import Journal

__all__ = [
    "AuthorityClient",
    "ChildProcess",
    "DriverHost",
    "Gateway",
    "InProcess",
    "Journal",
    "Launch",
    "ScopeError",
    "SerialSession",
    "StdioSession",
    "launch_plan",
    "start",
]


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


def __getattr__(name: str) -> object:
    """Users of gateway.times do not need the gateway or its drivers."""
    if name in ("AuthorityClient", "ChildProcess", "InProcess"):
        from . import admission

        return getattr(admission, name)
    if name in ("DriverHost", "Launch", "SerialSession", "StdioSession", "launch_plan", "start"):
        from . import driver_host

        return getattr(driver_host, name)
    if name in ("Gateway", "ScopeError"):
        from . import gateway

        return getattr(gateway, name)
    if name == "Journal":
        from .journal import Journal

        return Journal
    raise AttributeError(name)
