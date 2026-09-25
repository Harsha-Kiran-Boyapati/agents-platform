# Temporal drives a period, and the lease is gone

A period is a Temporal workflow keyed `workflow_id = thread_id`, which is what
makes it exclusive; the hand-rolled lease (`lease_owner`, `lease_expires`, a
heartbeat thread and a sweeper) was deleted in favour of it.

The objection at the time was real and worth recording: Temporal makes *code
position* durable by replaying a workflow history, while this system makes
*domain state* durable by recomputing from the log, and two recoverable states
can disagree. Worse, Temporal's instinct on a dead activity is to retry it,
which for a non-idempotent tool is the double execution the lease existed to
prevent. What made it safe was doing the idempotency work first: every
activity carries a key, so a retried tool call returns the answer already paid
for instead of running the command twice. Without those keys this decision
would have been wrong.

We accept the lock-in. Temporal is not a library we would swap out in an
afternoon.
