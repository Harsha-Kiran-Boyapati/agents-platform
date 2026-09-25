# A sandbox is not a resource

The state of a sandbox is its filesystem. There is nothing else to it, so there
is nothing to name: `sandbox_id` is a storage key and does not appear on the
wire. A consumer sees a session that either still has its files or does not.

The reference settled this and we recorded it without acting on it. `API.md`
lists "No `sandbox_id` — the sandbox is never exposed" among the corrections the
SDK forced, and notes that what *is* exposed is `resources`: a union of
`github_repository`, `file` and `memory_store` — **things mounted into a
session, not the box itself.** We kept returning the id anyway, in every session
response and in two places in the UI.

No endpoint ever accepted one. Which id a backend minted is our business, and
putting it on the wire invited a consumer to depend on an implementation detail
of whichever sandbox provider happened to be configured.

## Consequences

The five-method protocol is right as an internal seam and was wrong as a
resource. It is what made swapping `local` for E2B one file plus a selector, and
that value is unaffected by nobody outside being able to see it.

`alive()` is really *"does this session still have its files"* — a property of
the session, not the liveness of an entity. Framed that way, terminating a
session because its sandbox died is obviously wrong: you would not end a
conversation because some state it held was lost, you would tell it. That bug
was found empirically (ADR-0010) before this was understood; this is why it was
a bug.

It also reshapes the open question in #19. If the reference's addressable nouns
are `resources` -- things mounted in -- and the filesystem is opaque state, then
"is a sandbox scratch or a deliverable" is a false choice. The filesystem is
state; anything worth keeping is a resource. For a consumer whose product is
what the agent built, the feature is probably not "download from the sandbox" but
"the output is a resource".
