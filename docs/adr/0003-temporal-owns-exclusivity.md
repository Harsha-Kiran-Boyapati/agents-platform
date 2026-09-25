# Temporal owns a period's exclusivity

A period is a Temporal workflow keyed `workflow_id = thread_id`. That key is
what guarantees one thread is driven from one place at a time, and it is also
what makes a worker's death survivable: the workflow outlives the process, so
recovery is Temporal resuming it rather than anything in this codebase noticing.

The objection worth recording is that Temporal makes *code position* durable by
replaying a workflow history, while this system makes *domain state* durable by
recomputing from the log (ADR-0001), and two recoverable states can disagree.
Sharper still: Temporal's instinct on a dead activity is to retry it, and
retrying a tool call that already ran is a double execution with real side
effects.

What makes it safe is that every activity carries an idempotency key, so a
retried model call or tool call returns the answer already paid for instead of
doing the work twice. That ordering matters — without those keys this decision
would have been wrong, and the retry semantics we rely on would have been the
bug.

We accept the lock-in. Temporal is not a dependency we would swap out in an
afternoon, and the alternative is maintaining exclusivity, heartbeats, crash
detection and reclaim by hand.
