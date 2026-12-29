# Security policy

Report a vulnerability in Neuromast privately, and tell us what a model, agent or network peer could do with it.

The default simulator runs locally with read-only access. Device pairing, writes and stops have been tested in simulation. See the [hardware status](src/docs/status.md).

The optional [fleet server](src/docs/guides/operate-a-site.md) uses local stdio. Its default access lets a client inspect the whole site's inventory, plans, readings and history. Use separate homes for groups with different read permissions. Proposal access can also store a plan, check local dependencies and replay scripted data. Operation access adds deployment, sampling, rollback and stop. Only the owner can approve a revision locally.

Keep the site, approvals, adapter executables and service account outside an agent's filesystem and shell access. A state ID guards against stale requests. It is public to the site's clients and grants no authority. After an interrupted action, look up its receipt before asking the owner to resolve the outcome.

A deployment can interrupt a dedicated sensor board's REPL, install a boot sampler with explicit opt-in and load local models. The USB sampler assumes physical control of the cable. A board UID can catch a wiring mix-up but cannot authenticate a board. Use the authenticated gateway for paired devices and actuator requests. Stopping a fleet ends sampling. It does not switch off a connected load.

The local [turn runner](src/docs/guides/operate-a-site.md#run-a-turn-on-a-wake) is an owner command. The runner inherits the calling account's privileges and working directory. Protect its file, interpreter, dependencies, inbox and host configuration from agent edits. Keep prompts and equipment permissions outside wake payloads. A completed receipt records what the runner reported. After an interruption check the actual host before resolving the wake.

## Report privately

Use GitHub's private vulnerability reporting. Open the repository's **Security** tab, choose **Report a vulnerability**, and fill in the form. Only the maintainers see the report.

Do not open a public issue, pull request or discussion for a vulnerability. There is no security email address.

Include what you can:

- the version or commit you tested;
- the route and mode, such as `serve --sim` over stdio, loopback HTTP or a serial link;
- the steps or a script that shows the problem, ideally against the simulator;
- what the attacker controls (tool arguments, a reading, a frame on the wire, a file) and what they gain.

We aim to acknowledge a report within seven days and to agree a disclosure date with you. These are targets, not commitments.

## What counts

Anything that lets a model, an agent or a network peer get past a boundary the owner holds. For example:

- exceed a device limit, budget or interlock, or raise a limit by any message;
- defeat, delay or clear a local stop, or keep an output on after its lease ends or its agent is lost;
- forge, replay or alter a device-contract frame, or get a frame accepted without a valid HMAC;
- obtain an approval, a grant or a wider scope without the owner's action at the local console;
- read a device key from the MCP server's process or from an adapter's account;
- read a camera frame, crop or other evidence outside what the grant and the camera's registered purpose allow;
- make text in a reading or a picture change what an agent may do;
- make a lost or unknown outcome read as a success, or get a command sent twice.

## Out of scope

- Attacks that need the owner's own account, console certificate or security key.
- Physical attacks on a board, beyond the stop and limits the design claims.
- Bugs in third-party dependencies with no Neuromast-specific impact. Report those upstream.
- Missing hardening that the docs already list as not built, such as OAuth or a hosted agent route.

## Supported versions

Only the latest commit on the main branch. There are no releases yet.
