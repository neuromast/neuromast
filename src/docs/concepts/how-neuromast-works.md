# How Neuromast works

Follow a soil reading to the agent and a request back to the simulated device.

The agent uses Model Context Protocol (MCP) to call the server. The server checks the call against the agent's [grant](../glossary.md). The grant names the operations and subjects the owner allows.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/system-dark.svg">
  <img src="../figures/system-light.svg" alt="The gateway connects the agent to devices under authority the owner holds: facts flow up to the agent host, requests flow down to the gateway, the owner approves at an authority service in its own OS account, and only a write with its signed admission reaches the board, whose firmware enforces its own limits.">
</picture>

The board action path. The agent holds no device key; the authority service signs one admission at a time; a Jetson worker sends inferred facts only. Simulated design.

## Readings go up

The device reports a soil count and its sample time. The gateway records the reading as a fact. The agent reads it with `nm_observe` or reads changes after a saved cursor. An armed rule can add a note when its condition holds.

## Requests go down

The agent sends a request with a command ID. The gateway checks the target, grant and current state. For an authorized live write, the authority service signs an admission for that request. The gateway passes the admission to the device. The device checks its own limits and reports the outcome. The gateway records the result under the original command ID.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../figures/request-lifecycle-dark.svg">
  <img src="../figures/request-lifecycle-light.svg" alt="An ordinary write requires the gateway, authority and board to agree. The gateway checks the request. The authority challenges the board and signs an admission. The board rechecks the signed write and acts at most once. Any check can refuse with no effect. An authenticated stop needs no admission.">
</picture>

One `nm_request` to a board, in eight messages. A refusal names the reason and enforcer. For a pulse that is too long, the refusal can also give the requested duration and its limit. A stop skips this path. Simulated only.

Start with a read-only session to follow a fact through MCP. The write path requires an act grant and a signed admission. [Connect an MCP client](../guides/connect-any-mcp-client.md)

## Where this is enforced

- The raw stdio test reads a fact and asks for a dry run beyond the allowed limit. [Wire test](../../tests/mcp/test_mcp_wire_independent.py)
- The executor tests cover admission, stop and settlement. [Executor tests](../../tests/gateway/test_executor.py)

[Docs home](../index.md) · [All pages](../llms.txt)
