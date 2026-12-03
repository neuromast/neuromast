# Gateway operations

The authority service owns device credentials, grants, approvals, and the pipes to output adapters.

## Run the authority service locally

See the [authority setup guide](../../docs/guides/set-up-the-authority.md) for the owner's macOS and Jetson service configuration and the simulated console exercise.

Start `python -m neuromast.gateway.authority --db PATH --socket PATH --gateway-uid UID` under
the authority account. Give that account write access to the socket directory and give the gateway
account access to traverse it. Use a dedicated directory that agent and adapter accounts cannot
modify. Connect with `AuthorityClient(UnixSocket(path, authority_uid))`. The server verifies the
gateway UID and the client verifies the authority UID through the kernel.

Pass `--console-port PORT` and the mutual TLS paths from the setup guide to serve the local WebAuthn console. A hold request that needs
supervision queues a prompt tied to the principal and output. Confirm it at the console, then
request the hold or renewal while that confirmation still leaves room for the device's lease and
settling time. An ordinary host call cannot refresh this confirmation.

Register a wake route from the owner account with
`python -m neuromast.gateway.authority --db PATH --register-route ROUTE.json`.
Provide the route's `id`, `host`, `delivery`, `liveness`, `quota_account`, and
`purchase_isolated`. The optional `credential` is a local credential reference. Routes that
draw on the same host quota use the same `quota_account`.

When the load attached to an installed output changes, record it from the owner account with
`--db PATH --load-changed TARGET`. The output's site block, and every alias's, is void until
the owner installs the description again (DC-17). An installed description whose refs name one
physical output (`budget_key`) through two enforcers is refused (DC-1).

## Launch an output adapter

Pass `--adapters SETTINGS.json` to the authority service. Each entry in the array gives the
installed `thing`, a local `driver` JSON path, the driver's `values`, and a dedicated
`workdir` and `account`. Set `ops` to the qualified operations by capability. Set
`programs` to the approved stored programs by capability when an adapter supports start.
If it requires vendor credentials, map the driver's secret keys to local paths in `secret_files`.

Pass `--catalogue-index INDEX.json`, the driver catalogue's index as last fetched:
`{"expires": TIME, "drivers": {DIGEST: "active" | "withdrawn"}}`, keyed by the SHA-256 of
each `driver.json` in RFC 8785 form. A driver is enabled for a thing only when that index is
fresh and lists it as active, or when the owner has recorded an override for its digest with
`--db PATH --override-index DIGEST`. A driver already enabled for a thing keeps starting on a
stale index (DC-21). The index is not yet signature-checked.

The launcher must have permission to switch to each adapter account. Each account needs access
to its driver, its own work directory and its vendor interface. The authority gives the child
its vendor secret on an inherited descriptor and keeps the private database under its own UID.
The gateway attaches the installed description with the session returned by
`AuthorityClient.adapter(thing)`.

## Simulation status

The in-process path and same-account adapter launch are for simulation. Same-account adapters
require the owner's explicit `simulated` setting. The tests use a simulated plant and instrument,
recorded camera frames, and local confirmation fixtures. No board, live camera, real instrument,
or hosted inference observer has run through this implementation. Live device expiry and
enforcement remain the responsibility of the installed device or controller.
