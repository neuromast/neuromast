# Arm a trigger

Propose, replay and arm a notification rule for a measured input within the owner's grant.

**Status.** The simulated rehearsal supplies an owner-registered wake route. Plain `serve --sim` has no registered wake route. A trigger asks for attention. Its notes carry no permission to act.

## Choose the input and route

Open the site card with `nm_describe`. Use `nm_observe` to check the fact's producer, kind and freshness. Match the owner-registered route and the timing and wake limits in the grant. Set the note's evidence to `summary`.

Check `replay.arm_mode`. A rule can arm with `grant` only if the owner allows self-arming. Use an unpinned rule with measured inputs listed in the grant and keep the timing, route and evidence within its limits. A pinned rule, a computed or inferred input, or a crop request needs local approval of the rule’s exact digest with scope `watch`. If the mode is `blocked`, check the grant limits before trying again.

## Propose, replay and arm

1. Call `nm_objective` with `action: propose` and the objective and rule. Bind each input to its producer. Save the objective ID and digest.
2. Call `nm_objective` with `action: test` and the rule ID. Read `replay.passed` and `replay.arm_mode`. If it fails, check the inputs, route and grant limits before testing again.
3. Call `nm_objective` with `action: arm`, the rule ID and the tested rule digest. If the result asks for approval, the owner reviews that digest at the local console. Retry after approval. Arm the objective with its own digest to make it active.

If an edit changes the digest, replay the revision before trying to arm it. If the rule goes blind after arming, check the producer and freshness before changing the rule. [Objective arguments and results](../reference/tools/nm_objective.md) · [Recover a reading](recover-from-a-lost-link.md#a-sensor-reading-went-unknown)

## Rehearse on the plant

From `src/`, run `uv sync --locked` and `uv run python -m docs._snippets.watch_and_wake`. Read the [exercise source](../_snippets/watch_and_wake.py) for the exact rule and tool arguments. It uses the gateway directly and leaves the real equipment untouched.

Expected simulated output:

<!-- include: docs/_snippets/watch_and_wake.txt -->
```text
proposed: obj:basil rule:button
replayed: passed, arm by grant
armed: rule armed, objective active
note: wake rule:button
ledger: wakes spent 1 | retrieval recorded | no run recorded
```

The wake follows a simulated button press. The ledger shows that a client retrieved the note. Follow the [watch and wake tutorial](../tutorials/watch-and-wake.md) to trace the full path.

[All pages](../llms.txt)
