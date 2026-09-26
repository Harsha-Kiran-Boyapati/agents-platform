# Where things go in a sandbox

A proposal, not yet a decision. It settles what an agent can rely on surviving,
and it has to be settled before #20 (memory) and #22 (outputs) are built, or
they will land in two incompatible places.

## The reference's layout, for reference

| path | direction | lifetime |
|---|---|---|
| `/mnt/session/uploads/<name>` | in, read-only | the session |
| `/mnt/session/outputs/` | out | beyond the session, via the Files API |
| `/mnt/memory/<slug>/` | both, synced | independent of any session |
| the working directory | — | nothing preserves it |

Observed, in a real session: an agent asked for a Next.js app wrote ten files
under `/mnt/session/outputs/weather-app/` and nowhere else. It is not confined
there — it is **told**. Every mount is described in the system prompt with its
path, access mode and purpose, so the agent does not discover the layout, it is
handed it.

## The five rules worth copying

**1. Durability is visible in the path.** If it is not under `/mnt/`, it does not
survive. One rule, no exceptions, legible from a path alone.

**2. The parent of a mount family is read-only.** `/mnt/memory/` itself rejects
writes, so an agent cannot `mkdir` something that looks durable and is not. This
is what makes rule 1 safe rather than merely stated.

**3. Every mount is announced in the system prompt** — path, access mode,
purpose. Convention that relies on the agent guessing is not convention.

**4. Access is enforced by the filesystem, not by instruction.** A `read_only`
mount fails the write. An agent that is merely *asked* not to write will
eventually write.

**5. Deliverables are not build artifacts.** This one the reference does not
state and it is the one that bites: `outputs` is a manifest of things a consumer
asked for, and every file in it becomes an addressable entry. An `npm install`
there is thousands of entries and a large bill. Builds belong in the working
directory.

## One abstraction, five configurations

Uploads, outputs, memory, repos and vaults look like five subsystems. They are
five points in a space with four axes, and two of the axes are derived rather
than chosen.

| resource | durable copy lives | flow | addressed by | sole copy? | merge |
|---|---|---|---|---|---|
| session uploads | the session record | in, ro | Files API | no | none |
| session outputs | beyond the session | out | Files API | **yes** | replace by path |
| memory store | the slug, agent-scoped | both | slug | unsynced writes only | per document, synced |
| github repo | GitHub | both | remote + ref | no | git |
| vault | the org secret store | in, ro | nothing, deliberately | no | none |

**Rule A: snapshot exactly what the sandbox is the sole copy of *and* the only
writer of.** Both clauses are facts about each store rather than policies, and
together they *derive* the snapshot set. Uploads are re-fetchable from the session
record; a repo is re-clonable from its ref; a secret is re-injectable from the
vault, and snapshotting one would be a leak that outlives the turn. Outputs have
no other copy and one writer, so they are snapshotted.

Memory satisfies the first clause and fails the second, which is why it is synced
and not snapshotted -- see below. The snapshot set is therefore outputs and
nothing else.

**Rule B: the filesystem is the whole interface iff the merge rule is
byte-level and single-writer.** Uploads, outputs and memory all merge as "these bytes at this
path". Git does not -- it needs commits, refs and conflict resolution -- so it
cannot be expressed as bytes at rest. That, and not a difference in storage, is
why repos look like a different animal: a different merge discipline gets a tool
over a mount rather than a mount alone.

A vault then falls out of rule A instead of being special: the store the sandbox
is never the sole copy of *and* must never re-emit. Inbound only, and no path at
all -- injected as environment, not projected as files, which is consistent with
rule 1 above because it is not durable there, it is supplied.

In the contract this is one concept where we were heading for five:

```
Mount = (store, path, mode, sole_copy, exclusive, merge)
```

`sole_copy and exclusive` drives the snapshot. `merge == bytes` decides
mount-alone versus mount-plus-tool. `start(handle)` and `close(instance)` need no new shape: a
handle stops meaning "a filesystem image" and starts meaning **the set of
sole-copy stores**.

Which bears directly on the decision below. Option C's objection was "clone a
repo, then add auth to it" losing the repo between turns. Under rule A a repo is
not lost, it is re-established from its ref, because the sandbox was never its
only copy -- so C survives the objection that ruled it out.

## Memory, which many sessions share

Memory is the one store the sandbox is not the only writer of, and that single
fact decides its whole design.

**The unit is a document, not a directory.** Two sessions mount slug `notes` at
version v7; one writes `a.md`, the other `b.md`. Whichever closes last stores a
whole-directory image, and that image lacks the other's file -- a silent lost
update that gets worse the more useful the store is. Per-document sync loses
nothing in that case: two documents, two mutations, both land. The reference's
limits give the unit away, 10,000 memories per store at 100 kB each: a keyed
collection of documents with a mount as its projection, not a filesystem that
happens to persist.

**So memory is not carried in the session handle.** The handle stays
session-scoped. A memory store is its own resource keyed by slug with its own
version chain, and the sandbox holds a **working copy** plus the base manifest it
was materialised from. Three things depend on that manifest and all of them break
without it:

- *Push only what changed here.* Without a base, "I wrote this" is
  indistinguishable from "it was already there".
- *Deletion.* Local absence is ambiguous -- never had it, or deleted it? Only the
  base separates them, and a fresh-but-incomplete copy without one deletes the
  store.
- *Conflict.* The store takes a `content_sha256` precondition, and the base
  manifest is where that sha comes from -- so the syncer gets optimistic
  concurrency for free and a concurrent edit to the same document fails the
  precondition instead of silently clobbering it.

### What may be done to a memory file

The agent has no memory verb: reads and writes are ordinary file tools appearing
as ordinary `agent.tool_use` / `agent.tool_result`, gated only by the mount mode.
So we do not choose what it attempts, only what a write *means* when it syncs --
and the store can represent exactly four mutations:

| filesystem act | store mutation |
|---|---|
| read | none |
| create a file | create document |
| overwrite or edit in place | replace document, under a `content_sha256` precondition |
| `rm` | delete document |
| `mv` | delete + create; version continuity is broken |

Everything else maps onto nothing and is refused at sync:

- **symlinks and hardlinks** -- one document at two paths, or a link pointing out
  of the mount, which is a read primitive as much as a sync bug
- **mode bits, ownership, xattrs** -- a text document collection is not a
  filesystem
- **FIFOs, sockets, device nodes**
- **binary or non-UTF-8 content** -- accept it and the store stops being the thing
  it is modelled as
- **over the limits** -- 100 kB per document, 10,000 per store
- **empty directories** -- no document, no entry. `mkdir` and nothing else leaves
  nothing behind. Worth stating because it looks like data loss and is not.

A refusal has to reach the agent or the tool lied: it said `ok` and the truth
arrives never. We cannot intercept a write inside the sandbox, so validation
happens at sync and the rejection is written to the log, landing in the next
turn's context -- "`notes/big.md` was not saved: 1.4 MB exceeds the 100 kB limit".
The alternative, a mediating memory tool that validates each write up front, is
rejected: it diverges from the reference, and an agent holding bash routes around
it in one line.

**Cadence.** Syncing at turn close is the cheap start, since the instance dies
then anyway. Note which way this pushes the decision below: instance-per-turn
bounds the divergence window at one turn, where a session-lived instance can hold
a stale working copy for an hour. Shared memory is an argument *for* C.

One note on evidence: the self-hosted worker's 15-second sync interval is a
self-hosted default and is not leaned on here. The cloud-documented part is the
per-document version chain, and that alone forces the unit.

## What this forces us to decide

Rule 1 is only true if we implement it. **Today we snapshot the whole
filesystem** (ADR-0012), so a working-directory file *does* survive a turn.
Publish rule 1 while doing that and the rule is a lie agents will come to depend
on — worse than having no rule.

So adopting the convention means choosing a lifetime for the working directory,
and the choice is coupled to how long an instance lives:

| | instance lives | working dir survives | cost per turn |
|---|---|---|---|
| **A** — today | one turn | yes, snapshotted | O(filesystem) |
| **B** — reference-like | the session | yes, for free; lost on a long gap | nothing |
| **C** — mounts only | one turn | **no** | O(mounts) |

**C is the honest reading of rule 1** and the cheapest. It was ruled out on one
scenario -- our instance dies every turn, so "clone a repo, then add auth to it"
appeared to lose the repo -- but rule A answers that: a repo has an authoritative
copy elsewhere and is re-established from its ref. What C genuinely loses is
working state with no copy anywhere: a half-finished build, an uncommitted edit.

**B is what the reference actually does**, and it is better than A: nothing
copied per turn, and the machinery to survive a dead instance mid-session
already exists (#10). Its price is that a long gap loses working state — which
the reference visibly accepts, and which rule 1 makes honest.

A third option is to keep A and say so: the working directory is durable here,
deliberately, as a divergence. That is defensible but it is a promise to keep
forever, at O(filesystem) per turn, measured at 0.47s per 200 MB.

## Proposed layout, if we adopt B

```
/work                         working directory. Survives within a session,
                              not beyond it. Builds go here.
/mnt/session/uploads/<name>   mounted in, read-only
/mnt/session/outputs/         deliverables; addressable by id, outlive the session
/mnt/memory/<slug>/           memory stores. A working copy, synced per
                              document; never in the session handle.
```

Paths copied from the reference deliberately. An agent prompt written for one
should work on the other, and the interesting design is in the rules above, not
in the names.
