# A sandbox keeps its files, not its memory

A turn ends by **pausing** the session's sandbox: the filesystem is snapshotted
and the compute is released. The next turn's first command resumes from that
snapshot. Files survive an arbitrary gap; processes and memory do not.

That split is the whole lifetime contract, and it resolves what looked like a
choice between two bad options — paying to keep a machine warm for a session
that might idle for days, or telling a user their files are gone because they
went to lunch. A paused sandbox costs storage, not a machine. Measured at ~0.5s
to pause and ~0.3s to resume, cheap enough to do at the end of every turn rather
than on a timer.

It is also the honest description of a gap in time. An agent resuming a
week-old session should not find its background processes still running, and
an agent that is told its files are intact and its processes are not can reason
about that.

**Corrected 2026-09-25.** This ADR originally said "it is what the reference
does". The published docs do not say that. They describe a sandbox as
per-session and explicitly state that sessions do not share filesystem state;
what crosses a session boundary there is a **memory store**, a separate resource
mounted into the sandbox. So pausing is *our* design for continuity within a
session across idle periods, and it stands on its own reasoning. It is not
copied behaviour, and `REFERENCE.md` part three is the evidence.

## What this replaced

Two defects, both found by asking what the contract actually was.

**A session that idled was terminated.** `alive()` returning false made
`open_turn` emit `sandbox_unavailable` and terminate — permanently. On E2B that
meant twenty idle minutes killed a session whose conversation was completely
intact. It contradicted ADR-0001: the log is the state, and only the files were
ever at risk. Pausing means the question mostly stops arising.

**Asking whether a sandbox was alive woke it up.** `alive()` used
`connect().is_running()`, and connecting to a paused sandbox resumes it — so
every turn paid for a resume in order to decide whether it needed one, and a
paused box reported itself running only because the question had just started it.
`get_info` reads the state and leaves it alone. A paused sandbox is **alive**;
treating `paused` as dead is what terminated idle sessions.

## Consequences

`pause` is a fifth method on the contract, and a no-op is a valid implementation:
the local backend's storage is a directory, already durable across turns and
process restarts. That makes the stand-in the *more* persistent backend in
wall-clock terms, which is the opposite of what its name suggests and is worth
knowing before trusting a local demo to prove anything about lifetime.

`destroy` is still called by nothing in production, so sandboxes leak — 6322
local directories on the machine where this was written. Pausing does not fix
that and was never going to; it is tracked separately.
