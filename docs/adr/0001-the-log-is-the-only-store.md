# The log is the only store

State is an append-only event log, and every view of it — the model's message
array, the transcript, the trace — is recomputed on read rather than stored.
Checkpoints were the obvious alternative and were rejected: a checkpoint is a
second source of truth that can disagree with the log, and the one thing it
buys (fast resume) we get anyway, because replaying a session's events is
cheap at these sizes. The cost we accepted is that every reader pays the
projection, and that a bug in a projection is visible everywhere at once.
