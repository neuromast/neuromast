# Approve a routine

Review a routine's replay at the local console and approve the exact digest you intend to allow.

**Status.** Rehearse with a simulated console and authenticator. A board run requires a network-independent local stop, a device-enforced safe state after agent or provider loss, device-enforced limits and local approval. The bench checks remain pending. [Safety](../safety.md)

## Review the pending routine

1. Have the agent propose the routine with `nm_routine`, then test its ID with `action: test`. Check that the replay passed with outputs inhibited. [Routine arguments and results](../reference/tools/nm_routine.md)
2. At the [local authority console](set-up-the-authority.md), open **Approval details**. Read the target and scope, the steps, the replay, the subject digest, the expiry and the worst-case limits. Compare the digest with the replayed revision. Leave the request pending if a check fails.
3. Select **Approve act routine** for that routine. Verify yourself with the local WebAuthn authenticator. The recorded approval names the routine digest, target, scope and expiry.

The run uses an installed routine artifact. Installation has its own build approval and requires current-boot output inhibition. At run time, `nm_request` takes the installed artifact ID, digest and command ID. The authority admits each write separately. [Artifact steps](../reference/tools/nm_artifact.md) · [Run a routine request](../reference/tools/nm_request.md)

An edit that changes the routine's canonical bytes changes its digest. Replay and approve the new revision. If the installed bytes change under the old digest, the run is refused with `stale_revision`. [Exact-byte run test](../../tests/gateway/test_routines.py)

## Rehearse the review

From `src/`, run `uv sync --locked` and `uv run python -m docs._snippets.approve_routine`. The [exercise](../_snippets/approve_routine.py) signs with a test authenticator and verifies that the rehearsal issued no writes.

Expected simulated output:

<!-- include: docs/_snippets/approve_routine.txt -->
```text
simulated replay: passed, outputs inhibited
simulated console: Approve act routine routine:three-blinks
simulated approval: exact digest recorded
simulated edit: new digest needs its own approval
```

To prepare the owner console, follow [Set up the authority service](set-up-the-authority.md).

[All pages](../llms.txt)
