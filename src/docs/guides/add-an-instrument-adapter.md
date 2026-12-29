# Add an instrument adapter

Run an instrument adapter as a stdio driver and check its session, description and reads with `neuromast doctor`.

**Status.** The tray example is simulated. The P1S qualification fixtures are scripted. An adapter runs as a separate process and speaks newline-delimited JSON-RPC on stdin and stdout.

## Check a read-only driver

Install the locked dependencies. From `src/`, check the read-only simulated tray.

<!-- include: examples/stories/stdio-driver/check.sh -->
```sh
config=neuromast/data/vectors/fixtures/nm-sim-tray.config.json
uv run neuromast doctor --target "stdio:python -m neuromast.adapters.nm_sim_tray --config $config" \
  --read-ref lens --read-ref tray
```

Expected simulated route checks with recorded software versions. Your installed versions may differ.

<!-- include: examples/stories/stdio-driver/output.txt -->
```text
Python 3.13.13 on darwin
PASS  neuromast 0.5.0.dev0
PASS  jsonschema 4.26.0
PASS  mcp 2.3.0
PASS  MCP stdio entry point found
PASS  default vector inputs found
PASS  route/session  Hello and health agree on the current boot.
PASS  route/describe  Describe and health agree on firmware identity.
PASS  route/read  Each of 2 requested refs appears once.
PASS  route/DC-29  Simulated peer credential check passed. Account separation on the deployed OS is unverified without a configured service.
```

`doctor` starts the command after `stdio:` and sends `hello` with the configured thing id. It checks that `health` and `describe` agree, and that each `--read-ref` appears once in a read. A `FAIL` line makes the command exit with the scripted status `1`. Check the named route stage.

## Write the driver

1. **Describe it.** Write the driver record (`driver.schema.json`), the installed description (`installed-description.schema.json`) and the manifest. The fixtures in `neuromast/data/vectors/fixtures/` show one of each for nm-sim-tray, nm-sim-spectro and nm-sim-p1s.
2. **Configure it.** The driver configuration (`driver-config.schema.json`) names the thing, who launches the driver and its own keys. Relative paths resolve beside the configuration.
3. **Serve it.** Read requests on stdin and flush replies and notifications to stdout. Answer `hello` first. `neuromast/adapters/stdio.py` serves this loop for the drivers in this repository.
4. **Check it.** For a read-only driver, run `uv run neuromast doctor --target "stdio:COMMAND" --read-ref REF`. Replace `COMMAND` and `REF` as in the tray example. Supply `--thing ID` if the command lacks a configuration with a thing ID. Repeat the same flags with `uv run neuromast conformance run`.

## Run output drivers under the authority service

For a driver with outputs, use the [authority service](set-up-the-authority.md#launch-an-output-adapter) and a dedicated adapter account. Check the qualification records and require an admission for each protected operation. The driver checks that the configuration names `authority` as its launcher. That field alone cannot prove which account started it. Verify the account separation and credential permissions on the host before connecting equipment.

The P1S driver is read-only by default. Its controls need qualification records measured on the owner's printer; the fixtures hold scripted records only.

## Next

- Look up the [driver modules and configuration keys](../../neuromast/adapters/README.md).
- [Run conformance](run-conformance.md) checks a route against the draft contract.
- [Reference](../reference/index.md) gives every device operation's parameters and results.

[All pages](../llms.txt)
