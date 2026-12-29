# Glossary

Look up the terms used by the gateway, its tools and its device contract.

The packaged schemas define the exact record fields. [Record schemas](../neuromast/data/schemas/)

## Records

- **Thing.** One device in the gateway's records, with an id such as `urn:nm:thing:477e32628048a536`. Its installed description lists its inputs and outputs.
- **Installed description.** A thing's description at this site. It lists each input, with its subject and calibration, and each output, with its limits, safe state, stop domain and what it does on loss.
- **Fact.** One value about a subject, with its declared unit if any, its kind, its state, when it was observed and who produced it.
- **Objective.** What to watch, in the owner's words, with its subjects, its sources and its rules.
- **Rule.** A condition on facts and what follows when it holds for long enough. A notify rule tells; an acting rule asks for an effect.
- **Trigger.** A notification rule bound to its inputs and evaluated by the gateway. When the condition holds, the gateway can add a note or request a wake within the owner's attention limits.
- **Grant.** What one principal may do: its scopes, subjects, attention limits and effects. The owner issues it.
- **Approval.** The owner's consent to one exact digest, given in person at the console.
- **Artifact.** Bytes to install, such as a model, firmware or a routine, named by their digest.
- **Receipt.** The journal's record of one request and its outcome, such as `rcpt:0004`.
- **Routine.** A short fixed list of steps that runs only once the owner approves its digest.
- **Note.** A message to an agent that something changed, delivered as `nm.note`. It is data and grants nothing.
- **Wake.** A note that asks the agent to pay attention now. The owner's route allowance limits how many wakes the gateway can send.

## Parts

- **Model Context Protocol (MCP).** The interface the agent uses to list and call Neuromast tools.
- **Edge worker.** A read-only local service that turns input into a typed claim. An image worker applies the owner's crop and mask before running the model.
- **Node.** Any part that speaks the device contract: firmware, a Linux service or an instrument adapter.
- **Driver.** A node that runs as its own process and speaks the device contract on stdin and stdout.
- **Adapter.** A driver for an instrument that does not speak the device contract itself.
- **Enforcer.** The part that refused, named in each refusal: the `device`, a `guard`, the `instrument`, an `adapter`, the `gateway`, the `authority` service or the `host`. The device or an independent controller holds every hazardous limit.
- **Gateway.** The process that keeps the journal and the world state, runs rules and serves the MCP tools.
- **Driver host.** The gateway part that holds the link to each node, with the link key only.
- **Authority service.** Holds pairing secrets, device keys, grants and approvals, and checks each admission. In a deployed setup the service runs under a separate account. Plain `serve --sim` uses a separate process under the server's account. Some test fixtures run the service in process.
- **Console.** The authority service's local web page, where the owner approves. It answers only on loopback and needs WebAuthn user verification.
- **nm-sim.** The simulated plant: one node with the inputs `soil_raw`, `button` and `cover`, and outputs such as `lamp`. `neuromast serve --sim` starts it.
- **Owner.** The person who holds the site, issues grants and approves.
- **Principal.** Whoever calls a tool, such as `agent:claude-code-1`, named by its token.

## Words on the wire

- **Scope.** One kind of permission in a grant: `observe`, `watch`, `evidence`, `act`, `stop`, `setup` or `build`.
- **Subject.** What facts are about, such as `basil`.
- **Ref.** The name of one input or output on a thing, such as `soil_raw` or `lamp`.
- **Target.** A thing id and a ref, such as `urn:nm:thing:477e32628048a536/lamp`.
- **cmd.** The caller's name for one intended effect. Use a fresh `cmd` for each new effect, routine run, stop or dry run. To [renew a live hold](../tests/gateway/test_holds.py), use `action=renew` with that hold's original `cmd`. If the reply is lost, [check the original command and receipt](guides/recover-from-a-lost-link.md#a-request-lost-its-reply). Never resend an uncertain request. Use the local stop immediately if a stop is refused, still stopping or unconfirmed.
- **Boot.** One power-up of a node. Admissions end with it.
- **rev.** A node's control revision. A request made against an older `rev` is refused.
- **Dry run.** A check of a request against the grant and the device, with no effect. For a `cmd` used only for dry runs, `nm_observe` in `command` mode returns the latest recorded dry run, marked `dry`. A dry run never acts, so its outcome is never `unknown`.
- **Refusal.** A typed answer that says why nothing happened: `reason`, `enforcer`, `retry`, and for a bound also `field`, `value` and `bound`.
- **Domain.** The outputs one stop covers, such as `lamp`. Each output names its stop domain.
- **Stop.** A request that returns a domain to its safe state and latches it until a person resets it at the device.
- **Pulse.** A self-ending output, such as a scripted 400 ms of light.
- **Hold.** An output kept on under a lease, which ends unless renewed.
- **Admission.** A one-time nonce and deadline that a node issues for one ref and `cmd`. The authority service signs the write that uses it, so it allows one effect.
- **Cursor.** A position in the journal. Keep it and pass it back for the changes since.
- **Evidence handle.** An expiring name for captured bytes, such as `evd:...`, good for one principal.

## Evidence labels

- **Simulated.** Produced by nm-sim or a simulated driver.
- **Scripted.** A setting, rated limit, fixture or target supplied the value.
- **Real.** A recorded software or physical run on a named setup. A test suite can run for real while its equipment is simulated. [Evidence labels and run records](concepts/simulated-scripted-real.md)

## Fact kinds and states

- **Measured.** An input reports the reading.
- **Computed.** A fixed calculation derives the value from its inputs.
- **Inferred.** A model makes the claim. Its provenance records the source, licence, runtime and evaluation record.
- **Fresh.** The value is current within its declared validity window.
- **Unknown.** The gateway has no current usable value. `why` gives the reason and `last_valid`, when present, gives history. [Read a fact's state](concepts/facts-and-evidence.md#read-time-and-state)

## Requirement numbers

A code such as `DC-13` or `SP-14` in a schema cites a numbered requirement of the draft design, in `design/v0.5/` of the repository. DC numbers are in the device contract and SP numbers in the specification. These pages state each requirement in plain words, so you never need the number.

For the exact fields and errors, see the [reference](reference/index.md).

[All pages](llms.txt)
