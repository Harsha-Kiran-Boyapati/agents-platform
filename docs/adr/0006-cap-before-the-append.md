# Oversized output is capped before it is appended, not on read

A tool result over 64 KiB is truncated head-and-tail before the event is
written, and the event records `truncated` and `original_bytes`. Truncating in
the projection instead would be too late: the log is permanent, so once a 10 MB
result is in it every reader pays for it forever, and clearing it later cannot
undo that.

A user message over 256 KiB is refused with 413 rather than truncated —
silently eating someone's input is worse than declining it. A system prompt
that alone exceeds the model's window fails loudly, because compaction has
nothing to fold and the alternative is an infinite compact-and-retry loop.
