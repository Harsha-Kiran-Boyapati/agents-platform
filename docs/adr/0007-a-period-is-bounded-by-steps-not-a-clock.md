# A period is bounded by steps and budget, not by a wall clock

There is no turn timeout. A period ends when the model stops asking for tools,
when `MAX_STEPS` is reached, or when the session's budget is exhausted. A model
request times out at 90s per attempt and a tool call at 30s, but nothing caps
the period as a whole.

A clock limit kills a legitimate ten-minute build; a step limit only kills a
loop, which is the thing actually worth killing. "Stuck" is Temporal's activity
heartbeat timeout, which is what replaced the lease.
