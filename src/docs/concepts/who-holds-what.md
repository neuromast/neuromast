# Who holds what

See who can request, approve, admit and stop an action on a device.

Imagine an agent asks for a pulse on the simulated lamp. Each actor makes a different decision.

| Who | Holds | Decides |
|---|---|---|
| Agent | No device key | Reads permitted facts and asks for effects within its grant. It cannot approve, raise a limit or reset a stop. |
| Gateway and MCP server | The link key only | Checks each request against the grant, limits and current state, then relays the admission. |
| Authority service, in its own OS account | Device keys, grants and approvals | Signs one admission at a time, when the gateway asks. |
| Owner, at the local console | A fingerprint or security key (WebAuthn) | Sets limits, issues grants and approves exact routine digests. |
| Device firmware or instrument controller | Its own limits and local stop | Enforces its limits and ends effects on its own clock. The stop is reset by hand. |

No agent tool can approve, and no message can raise a device limit. Simulated only.

| Actor | Decision |
|---|---|
| Owner | Issues grants and approves exact routine revisions in the local console. |
| Agent | Reads permitted facts, proposes rules, and requests effects within its grant. |
| Gateway | Checks the request, tracks each command and records the outcome. |
| Authority service | Checks the owner's grant and approvals, budgets and current supervision before signing an admission. |
| Device or independent controller | Enforces local limits, deadlines, interlocks and the stop latch. |

## Why the device has the last word

The device can refuse a signed request. Its stop works locally and keeps the output latched until a local reset. Its own clock bounds a hold when the agent or provider disappears. A provider outage can look like a live host on a host-asserted route. The simulated tests exercise verified local presence for supervised holds.

The owner approves an agent-written routine by digest. The authority service checks each write during a run. Read the safety page before considering an acting setup. [Safety](../safety.md)

## Where this is enforced

- The authority checks local approval, liveness and admission. [Authority tests](../../tests/gateway/test_authority.py)
- The node checks limits and latches stops. [Node tests](../../tests/test_node.py)

[Docs home](../index.md) · [All pages](../llms.txt)
