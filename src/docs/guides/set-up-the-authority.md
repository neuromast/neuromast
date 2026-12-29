# Set up the authority service

Run the local owner console, exercise a simulated pulse and configure a dedicated authority account on macOS or Jetson.

**Status.** These service and console procedures are scripted. The software tests use simulated equipment. You need administrator access, dedicated accounts and an owner authenticator.

The gateway and authority verify each other's Unix-socket UIDs. The owner console
uses mutual TLS on loopback and asks for a WebAuthn gesture for every
approval. The setup steps and pulse below are scripted for simulated equipment.
Before physical operation, verify a network-independent local stop, a safe state on agent or provider loss, device-enforced limits and local approval of agent-written routines. [These hardware checks remain pending](../safety.md#four-safety-requirements).

## Owner console credentials

Issue a TLS server certificate with a `localhost` DNS subject alternative
name and the server authentication usage. Issue a client certificate with
the client authentication usage from a CA dedicated to the owner console.
Keep the client private key and the client CA signing key in the owner's
OS account or hardware key. Install the client identity and server trust
in a browser profile held by the owner. Keep this profile and its keys
inaccessible to agent, gateway and adapter accounts.

In the authority's private state directory, install the server certificate
(chain in PEM format), its private key and the dedicated client CA's public
certificate as `console-cert.pem`, `console-key.pem` and `owner-ca.pem`.
Use authority ownership and mode `0600` for these scripted files. The service
requires a trusted client certificate before it serves any HTTP request,
including registration and readback. To run without the console, omit its
port and certificate arguments.

## macOS with launchd

1. In **System Settings → Users & Groups → Add User**, create a **Standard**
   account with the short name `nmauthority`. Keep its credentials with the
   owner. Use separate accounts for the gateway and each agent host. Give the
   agent and adapter accounts no administrative privileges or access to the
   authority account. [Apple account setup](https://support.apple.com/guide/mac-help/add-a-user-or-group-mchl3e281fc9/mac)
2. Install the Neuromast package into an administrator-controlled Python
   environment readable by `nmauthority`. The examples use
   `/opt/neuromast/.venv/bin/python`. Use the gateway and agent account names to
   look up their UIDs with `id -u NAME`. Create the following directories from
   an administrator shell. The database directory is private. The socket
   directory permits traversal and the socket checks each client's UID.

   Run the scripted commands `sudo install -d -o nmauthority -g staff -m 700 /var/db/nmauthority` and
   `sudo install -d -o nmauthority -g staff -m 755 /var/run/nmauthority`.

3. Save this scripted property list as
   `/Library/LaunchDaemons/org.neuromast.authority.plist`, owned by `root:wheel`
   with scripted mode `0644`. Replace `GATEWAY_UID` and `AGENT_UID` with the numeric
   values. Repeat the pair of agent arguments for each agent host.
   [Apple launch daemon setup](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)

<!-- include: docs/guides/authority/org.neuromast.authority.plist -->
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
    "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>org.neuromast.authority</string>
  <key>UserName</key><string>nmauthority</string>
  <key>ProgramArguments</key>
  <array>
    <string>/opt/neuromast/.venv/bin/python</string>
    <string>-I</string><string>-m</string><string>neuromast.gateway.authority</string>
    <string>--db</string><string>/var/db/nmauthority/authority.db</string>
    <string>--socket</string><string>/var/run/nmauthority/rpc</string>
    <string>--gateway-uid</string><string>GATEWAY_UID</string>
    <string>--agent-uid</string><string>AGENT_UID</string>
    <string>--console-port</string><string>8766</string>
    <string>--console-cert</string><string>/var/db/nmauthority/console-cert.pem</string>
    <string>--console-key</string><string>/var/db/nmauthority/console-key.pem</string>
    <string>--console-client-ca</string><string>/var/db/nmauthority/owner-ca.pem</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
```

Run `sudo launchctl bootstrap system /Library/LaunchDaemons/org.neuromast.authority.plist`.
If the socket directory is absent after boot, recreate it before loading
the daemon. When restarting after an abrupt exit, remove a stale socket
only after you have confirmed the daemon stopped.

## Jetson with systemd

Use the standalone uv binary to install the package into the trusted Python
environment. Create a dedicated system account from the owner's administrator
shell.

`sudo useradd --system --user-group --home-dir /var/lib/nmauthority --shell /usr/sbin/nologin nmauthority`

Save the following scripted unit as
`/etc/systemd/system/neuromast-authority.service`. Replace the Python path and
numeric UID placeholders as on macOS. systemd creates the private state
directory and the traversable runtime directory. Create the private state
directory as `nmauthority:nmauthority` with scripted mode `0700` to install
the TLS files before the first start. [systemd execution settings](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)

<!-- include: docs/guides/authority/neuromast-authority.service -->
```ini
[Unit]
Description=Neuromast authority

[Service]
Type=simple
User=nmauthority
Group=nmauthority
StateDirectory=nmauthority
StateDirectoryMode=0700
RuntimeDirectory=nmauthority
RuntimeDirectoryMode=0755
ExecStart=/opt/neuromast/.venv/bin/python -I -m neuromast.gateway.authority --db /var/lib/nmauthority/authority.db --socket /run/nmauthority/rpc --gateway-uid GATEWAY_UID --agent-uid AGENT_UID --console-port 8766 \
    --console-cert /var/lib/nmauthority/console-cert.pem \
    --console-key /var/lib/nmauthority/console-key.pem \
    --console-client-ca /var/lib/nmauthority/owner-ca.pem

[Install]
WantedBy=multi-user.target
```

Run `sudo systemctl daemon-reload` and
`sudo systemctl enable --now neuromast-authority.service`.

## Connect and check

The local gateway factory uses `AuthorityClient(UnixSocket(path, authority_uid))`.
Use the socket path from the service configuration and the UID from
`id -u nmauthority`. The owner can also start the service from a trusted
privileged launcher by adding `--run-as nmauthority` to the same authority
command. It drops its UID, GID and supplementary groups before opening its
records.

From the gateway account, run the scripted check below with the platform's
socket path. The configured check verifies the peer's UID. Verify separately
that agent and adapter accounts cannot read the authority database or access
one another's vendor credentials.

- `neuromast doctor --authority-socket /run/nmauthority/rpc --authority-user nmauthority`
- `neuromast conformance run --rules --authority-socket /run/nmauthority/rpc --authority-user nmauthority`

## Launch an output adapter

Add `--adapters PATH` and, if used, `--catalogue-index PATH` to the
service's arguments. The settings file contains an array of owner-installed
adapters. Give each entry `thing`, an absolute `driver` path to its
`driver.json`, `account`, `workdir`, and `values`. Put each declared
credential in its own authority-owned file with scripted mode `0600` and map its config key
to that file in `secret_files`. Instrument entries can include `ops` and
`programs` maps keyed by output ref.

Give each adapter its own unprivileged OS account and private primary
group. Keep the adapter executable, its fixed arguments and its package
under administrator control. Create each `workdir` under an administrator-owned
parent. Give the work directory to the authority UID and the adapter's
primary group with scripted mode `2710`. The generated config inherits that group.
Inside it, create a `state` directory owned by the adapter UID with scripted mode
`0700`. Packaged instruments keep their journal there across restarts.
Keep the state directory when replacing a generated config. If a journal
already exists beside the config, fully stop the adapter and have the
administrator move the database and any SQLite sidecar files together
into `state` with adapter ownership before restarting.

For the following scripted Spectro account and paths, use `visudo` to
install this delegation on the service host.

Run the scripted command `sudo install -d -o nmauthority -g nmspectro -m 2710 /opt/neuromast/run/spectro`.
Then run the scripted commands `sudo install -d -o nmspectro -g nmspectro -m 0700 /opt/neuromast/run/spectro/state`
and `sudo chmod 00700 /opt/neuromast/run/spectro/state` to clear any inherited setgid bit.

- `Cmnd_Alias NM_SPECTRO = /opt/neuromast/bin/spectro --config /opt/neuromast/run/spectro/adapter.config.json`
- `Defaults!NM_SPECTRO closefrom_override, !use_pty, !log_input, !log_output`
- `nmauthority ALL=(nmspectro) NOPASSWD: NM_SPECTRO`

Use the canonical absolute config path with no path aliases. Provide only
fixed, literal commands and the matching adapter account in each delegation.
The authority opens that adapter's private credential and passes it on a
read-once descriptor. `sudo -C` preserves that descriptor while running
the adapter under its own UID. The generated config contains a descriptor
number. A stale `adapter.config.json` after a crash blocks launch. Remove
it after confirming the authority and its adapter have stopped.

Check the adapter's effective UID and its access to the device. From each
agent and adapter account, verify that the authority state directory and
all credential files are inaccessible. Also verify that an agent's direct
connection to the authority socket is refused and its browser cannot load
the console. The scripted launch configuration still needs these checks on
the deployed host.

### Test account isolation on a disposable host

On a disposable macOS or Linux test host, install the test environment
at an administrator-controlled path readable by the test accounts.
Run these scripted integration tests from `src/` as root so the test runner
can start children under distinct unprivileged UIDs.

- `/opt/neuromast/.venv/bin/python -m pytest -q tests/test_serve_sim.py::test_isolated_simulator_pulse_validates_and_agent_cannot_reach_owner`
- `/opt/neuromast/.venv/bin/python -m pytest -q tests/gateway/test_driver_host.py::test_output_adapter_only_inherits_its_credential_across_distinct_uids`

For the simulated printer test, provision a fresh work directory and
adapter-owned `state` as above. For the sudo
allowlist, use the test Python executable as invoked, followed by
`-I -m neuromast.adapters.nm_sim_p1s --config ABSOLUTE_WORKDIR/adapter.config.json`
with the actual work directory substituted. Use the same per-command sudo
settings as above. From `src/` under the unprivileged authority UID, run
`export NEUROMAST_TEST_ADAPTER_ACCOUNT=nmtestprinter` and
`export NEUROMAST_TEST_ADAPTER_WORKDIR=/opt/neuromast/run/testprinter`
with the disposable account and work directory. Then run
`/opt/neuromast/.venv/bin/python -m pytest -q tests/gateway/test_driver_host.py::test_packaged_adapter_recovers_across_real_sudo_launches`.

The test starts the packaged simulator twice through the real policy.
It supplies a scripted credential over an inherited descriptor, latches
a simulated stop and checks that the next adapter boot retains the latch.

## Simulated pulse

Use the same separate accounts, using a fresh, private simulator authority
database. Before starting the service, run this scripted pairing command
under the authority UID. Give it an authority-owned commissioning directory
and an unused database path in the private state directory.

`/opt/neuromast/.venv/bin/python -I -m neuromast.owner /path/to/commissioning/sim --authority-db /path/to/private/authority.db`

As the administrator, move the simulator home produced by the command to a
gateway-owned directory and give the gateway UID ownership of the directory
and its contents. Keep the authority database and console credentials under
the authority UID. Start the authority with the dedicated simulator database,
then run the following scripted command under the gateway UID.

`neuromast serve --sim --act --home /path/to/gateway/sim --authority-socket /run/nmauthority/rpc --authority-user nmauthority --http 127.0.0.1:8767`

On macOS use the launchd socket path. Give the MCP client in the agent
account the issued `act.token` as its bearer token. Connect to
`http://127.0.0.1:8767/mcp` and call `nm_describe` while setting up. The [scripted grant](../../neuromast/sim/grant.json) opens a 15-minute window at pairing. More than 60 seconds without a tool call closes it early. A restart with earlier liveness recorded also closes it. To try again, approve a fresh grant window or
use a new simulator home and paired database.

[Register the owner authenticator](#use-the-console) and approve the lamp window locally. Call `nm_describe` with `what` set to `thing` and the simulated thing ID. The [simulated node](../../neuromast/node/core.py) inhibits writes for 60 seconds after boot. If you see `budget_lost`, wait for the indicated delay. Check the grant window again.

1. Read `boot` and `rev` from `thing_state`. Use them for `expect_boot` and `expect_rev`.
2. Check the lamp with [`nm_request`](../reference/tools/nm_request.md#parameters) and `action` set to `dry_run`. Use the target `<thing>/lamp`, `args` set to `{"for_ms":100}`, a fresh `cmd` and `expires_ms` set to `5000` for this scripted example.
3. Only after a successful check, use `action` set to `request` with those arguments and a new `cmd`. If the reply is missing, [look up that command](recover-from-a-lost-link.md#a-request-lost-its-reply). [Simulated pulse test](../../tests/test_serve_sim.py)

The simulated node enforces its
limits and local stop, and ends the pulse on its own clock. The receipt
records `simulated: true` and the actual authority placement
`own_account`. The simulator's node state lives in the gateway's
simulator home, so this exercise verifies the admission flow and account
placement only.

An agent stop records `action: stop` and the actual authority placement.
The gateway signs the receipt. The stop itself needs no admission from
the authority.

## Use the console

Read the setup code from `authority.console-code` beside the database using
the owner-controlled account. Open the console at the scripted address `https://localhost:8766` on
the service host and register the owner's authenticator.

- For a rule or routine, review the pending record's digest, target, scope,
  expiry and replay. A measured acting rule that can move away from safety
  needs a successful replay. Confirm with the authenticator. The
  artifact approval workflow needs the build evaluator to submit a verified
  artifact before it can appear here.
- To set a grant, submit grant JSON with its canonical digest and confirm it.
  Replace a grant by revoking it, waiting for the console to report
  **complete**, then submitting a higher revision under the same id. Give a
  new window a fresh approval id and approve it separately.
- To reconcile an instrument, enter its output target and command id. **Release**
  checks fresh native status and lifts that command's fence. **Settle**
  attributes an outcome using the native client reference, or the complete
  native start list for the dispatch interval. List entries contain
  `started_ms` in the adapter's wall clock, `program` and a `record` with
  `state`, `native`, and `job`. Ambiguous outcomes stay unknown and charged.
- **Installed device limits** shows the stored sheet, safe value, stop
  domain and any voided site. These are the limits recorded at installation.

If validation fails, check the account and socket settings in [Connect and check](#connect-and-check). For a refused call, see [refusal codes](../reference/refusals.md).

## Restore a grant or upgrade an existing authority

Revocation blocks new signatures immediately. Check the console for **complete** before replacing a grant. Earlier admissions and leases must finish first. The replacement keeps the principal and grant ID, with a higher revision. The authority retires that principal's window, rule, routine and artifact approvals. Other principals keep their own approvals, including reviews of the same artifact.

On the first upgrade from a version 1 authority database, the service clears old pending prompts. Those prompts did not name a grant revision. Version 1 also removed completed revocation history. For a grant beyond revision 1, the service therefore retires older rule, routine and artifact approvals whose origin it cannot establish. Active first revisions and matching direct windows retain their existing grant checks. A revoked grant keeps none of these permissions. The migration runs once.

Refresh the console and inspect the approved IDs before resuming. Request each needed review again. For a direct window, choose a fresh approval ID when preparing the replacement grant. For supervised operation, check the equipment and confirm presence again. A pending browser gesture from the previous grant cannot authorize its replacement.

## Restore a suspended acting rule

On its first tick after upgrade, the gateway suspends an armed rule that needs measured replay evidence if its approval has no matching review in the authority database and gateway journal. Existing approval IDs remain visible for audit. Restoring a database or journal from a different history can cause the same suspension. Rules that act from inferred inputs alone and qualified operations unconditionally directed towards safety keep the local approval path. Unknown directions and operations that depend on a future measurement require replay for measured rules.

For the simulated button and lamp, use the original rule proposal and the agent's `act` grant. Keep the lamp safe while you review the rule.

1. Call [`nm_routine`](../reference/tools/nm_routine.md) with `action` set to `propose` and the original `rule`. Remove generated fields such as `state`, `revision`, `digest`, `approval` and `tuned`. Check the returned target, producer, calibration and digest. A new proposal by itself enables no output.
2. Wait for a usable reading from each measured input. For this example, send `{"action":"test","id":"rule:basil-button"}` to `nm_routine`. The gateway reads its own history and inhibits outputs during replay. If it returns a missing sample reason, check the producer, calibration, freshness and device identity before retrying.
3. Check that the digest matches the proposal, `replay.outputs_inhibited` and `replay.passed` are true, and `replay.would_exceed_budget` is false. Review the sample count and expected firings. If the history never includes the event of interest, collect representative readings before deciding.
4. Refresh the local console and compare **Approval details** with the replayed digest and limits. Only the owner can confirm with the authenticator. A newer replay requires a new gesture. Once approved, the next gateway tick can arm the rule and a real condition can start an output.
5. Send `{"action":"status","id":"rule:basil-button"}` to `nm_routine`. Check for `armed` and the new approval ID. If the rule remains suspended, check the installation and current grant before repeating the review.

[All pages](../llms.txt)
