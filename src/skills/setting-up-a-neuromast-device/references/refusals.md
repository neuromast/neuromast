# Refusals

How to read a Neuromast refusal and make the one allowed next request.

A refusal is a value, not an error. It always names `reason`, `enforcer` and `retry`. A refusal for a bound also names `field`, `value` and `bound`. Read them before you try again, and never retry the same request unchanged.

## By reason

- **`out_of_range`.** A value is outside its bound. Send a value inside `bound`, in the unit the field's name carries, with a new `cmd`.
- **`denied`, field `scope`.** The grant lacks the scope. Tell the owner; only they can change a grant.
- **`denied`, field `authority`, enforcer `authority`.** In the simulator, the authority service shares the server's account and refuses every agent pulse. Say so plainly. Do not look for another way to start the effect.
- **`denied`, field `route`.** A wake rule needs a route the owner registered. Use a summary rule, or ask the owner to register a route.
- **`inhibited`, field `budget_lost`.** The node rebooted and inhibits outputs for one budget period. Wait `retry_after_ms`, then retry.
- **`stop_latched`.** A person must reset the stop at the device. Tell the owner. Never try to clear it from software.
- **`fenced`.** An earlier command on that output is still unknown. Do not resend it. Tell the owner; a stop still passes.
- **`unsupported`.** This build or this device lacks the action. Do not send it again.
- **`unsupported`, field `cmd`, receipt `rcpt:none`, from `nm_observe`.** No request or dry run was recorded with that `cmd`. Check the `cmd`; do not send the request to find out.
- **`fault`, field `reply`, `dry` `true`.** A dry run's reply was lost. A dry run never acts, so nothing moved. Run the dry run again after `retry_after_ms`.

## By retry hint

- **`never`.** Change the request, or stop.
- **`later`.** Wait at least `retry_after_ms`.
- **`after_owner`.** The owner must act, at the console or on the grant. Tell them what and where.
- **`after_local_reset`.** A person must act at the device.
- **`new_admission`** and **`after_reconcile`.** Read the outcome by `cmd` before anything else, then follow what it records.

## After a lost reply

State `unknown`, or no valid answer, means a live request's reply was lost. Call `nm_observe` with `mode` `command` and that `cmd`, and report what it records. A retry with the same `cmd` never acts twice, but read instead of retrying. If it still says `unknown`, say the outcome is unknown, never that it succeeded, and read again later.
