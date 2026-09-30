> **Superseded by [`SANDBOX.md`](SANDBOX.md).** Kept as the reasoning trail
> that led there; where the two disagree, `SANDBOX.md` is right.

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
Mount = (store, path, mode, sole_copy, exclusive, merge, transport)
```

`sole_copy and exclusive` drives the snapshot. `merge == bytes` decides
mount-alone versus mount-plus-tool. `transport` is copy-in for small mutable
audited text and mount-through for large immutable blobs, derived rather than
configured -- see below. `start(handle)` and `close(instance)` need no new shape: a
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
- *Conflict.* The store takes a `content_sha256` precondition -- the only
  precondition type there is -- and the base manifest is where that sha comes
  from, so the syncer gets optimistic concurrency for free and a concurrent edit
  to the same document returns 409 `memory_precondition_failed_error` instead of
  silently clobbering. One detail worth copying: when the precondition fails *but
  the stored state already matches the requested content and path*, the server
  answers 200, so a retried sync converges rather than erroring.

### What may be done to a memory file

The agent has no memory verb: reads and writes are ordinary file tools appearing
as ordinary `agent.tool_use` / `agent.tool_result`, gated only by the mount mode.
So we do not choose what it attempts, only what a write *means* when it syncs --
and the store can represent exactly four mutations:

| filesystem act | store call | version op |
|---|---|---|
| read | `GET` a memory, or `list(view=full)` | none |
| create a file | `POST` `{path, content}` | `created` |
| overwrite or edit | `PATCH` `{content, precondition}` | `modified` |
| `mv` | `PATCH` `{path}`, content omitted -- **`id` is preserved** | `modified` |
| `rm` | `DELETE`, returns a tombstone; versions retained | `deleted` |

Read from the SDK (`anthropic/resources/beta/memory_stores/`), not from prose. Two
consequences that a path-keyed model would get wrong:

- **A memory is keyed by `mem_...`, not by its path** -- "stable across renames;
  use this ID, not the path, to read, update, or delete". `path` is the create key
  and is mutable. So this is closer to an *inode store* than to an object store:
  `id` is the inode, `path` is the name, which is why rename preserves identity.
  The listing side is object-store-shaped -- `memory_prefix` items are
  CommonPrefixes, "a list-time rollup, not a stored resource", with no id and no
  lifecycle.
- **Directories are emergent and listing knows it**: `depth=1` "behaves like `ls`",
  omitting `depth` "behaves like `find`", `path_prefix` must be segment-aligned.
  There is no search -- no query or match parameter exists, only prefix and depth.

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
  nothing behind. Worth stating because it looks like data loss and is not. An
  empty *file* is fine: `content: ""` is explicitly legal.
- **paths the store will not accept** -- it wants a leading `/`, at least one
  non-empty segment, at most 1,024 bytes, no empty or `.`/`..` segments, no control
  or format characters, no U+2028/U+2029, and NFC normalisation. Case-sensitive.
  A macOS working copy decomposes to NFD, so normalise on the way out or renames
  will appear from nowhere.

A refusal has to reach the agent or the tool lied: it said `ok` and the truth
arrives never. We cannot intercept a write inside the sandbox, so validation
happens at sync and the rejection is written to the log, landing in the next
turn's context -- "`notes/big.md` was not saved: 1.4 MB exceeds the 100 kB limit".
The alternative, a mediating memory tool that validates each write up front, is
rejected: it diverges from the reference, and an agent holding bash routes around
it in one line.

### Keeping one store in sync across sessions

There is no distributed sync protocol. There is a single authoritative store and
one polling client per sandbox, and convergence is eventual with per-document CAS.
Everything awkward below follows from that.

The syncer holds a **base manifest** -- `(path, mem_id, sha256, memory_version_id)`
per memory -- from its last reconcile. `list(view=basic)` refreshes the remote side
without fetching content, and the three sides make the diff decidable:

| base | remote | local | action |
|---|---|---|---|
| = | changed | unchanged | overwrite the local file |
| = | unchanged | changed | `PATCH {content, precondition: base sha}` |
| = | changed | changed | **conflict; the server offers no merge** |
| present | gone | unchanged | delete the local file |
| present | unchanged | gone | `DELETE` the memory |
| absent | new | -- | create the local file |
| absent | -- | new | `POST {path, content}` |

`memory_version_id` is the head pointer to compare against: versions carry no
`is_latest` flag, so it is the only field that says the remote moved.

**Order.** Pull-then-push clobbers local edits and push-then-pull invites 409s, so
issue the table above as one op set and then pull again for whatever returned 409
-- "re-read the memory and retry against the fresh state". The converging 200 makes
the loop safe to repeat.

**The rename trap.** The first-class rename lives in the store, not in the working
copy. A syncer that sees only paths and bytes reads an `mv` as a delete plus a
create, discarding the lineage the API just offered. Using it means inferring
intent: a path that disappeared plus a path that appeared with the same sha is one
`PATCH {path}`. This is the only place the inode model must be reconstructed on our
side, and it is easy to miss because the naive syncer still appears to work.

**What is not offered: locking, leases, or merge.** Two sessions told to update the
same summary will race, and the loser's content survives only in the version chain.
A mount being a copy also means no read-your-writes across sessions -- an agent
cannot see another session's write until its next pull, so anything needing that
must go through the API rather than the mount. The mitigations are structural and
the platform hands us both: `read_only` for shared reference material, and separate
stores or disjoint path prefixes so concurrent writers touch different documents.

### Why not mount a network filesystem instead

A shared filesystem -- EFS, NFS, anything mounted into every sandbox at once --
would delete the syncer, the manifest and the rename trap in one move. It is the
obvious idea and it is wrong for memory, for one disqualifying reason and three
supporting ones.

**It cannot mediate a write.** The store owes an immutable attributed version per
mutation, retention, and redaction. None of that is implementable behind
`write(2)`: no hook, no actor, no before-image. Mount it and the API has to be
built anyway, over a storage engine that silently permits every mutation the API
exists to record. The invariant then degrades from enforced to hoped-for -- and it
is not decorative, it is the documented answer to the prompt-injection warning: a
poisoned memory is recoverable *because* the write passed through something that
kept the old version and named the writer.

**It inverts the security posture.** With copy-in the sandbox needs no credential
and no network for memory at all; the worker fetches and places files, and the
agent touches plain local ones. With a shared mount the sandbox must hold a
credential to the shared authority, so a compromised agent writes directly into
every other session's memory, with no version chain to recover from because
nothing mediated the write. Multi-tenancy compounds it: a filesystem per store
does not scale, so isolation would rest on mount options and uids inside a box
where the agent may be root. Copy-in gets isolation free -- the other tenants'
bytes are not there.

**It is slower for the access pattern that matters.** There is no search API, so
search is `grep` over the mount: thousands of small reads, free from page cache and
pathological over NFS. A store caps at 10,000 x 100 kB, so one bulk fetch wins, and
instance-per-turn would otherwise pay mount setup every turn through a sandbox whose
network is a per-host allow-list.

**POSIX offers worse conflicts than CAS.** Interleaved partial writes, a truncate
landing under another session's read, no usable mandatory locking. A 409 is better
than a lock here: a legible, document-granular error a syncer or an agent can react
to, rather than silent interleaving.

For large, immutable, read-only data -- a dataset, weights, a shared corpus -- the
conclusion reverses, and copy-in is the absurd option. So this is a derived
property of a mount rather than a new mechanism:

| | small, mutable, audited, text | large, immutable, read-only |
|---|---|---|
| transport | copy-in, sync-out | mount through |
| examples | memory stores | datasets, weights, shared corpora |

**Cadence is asymmetric: pull at turn boundaries, push on every write.** Not an
inconsistency -- reads and writes want opposite things. A mid-turn pull changes
files under the agent, so something read at step 3 differs at step 7 with no way
for it to know; reads want a stable snapshot for the length of a turn. Writes want
the opposite, for three reasons:

- *Durability.* A push at turn close loses the turn's memory if the instance dies,
  the worker restarts, or the turn errors. The instance is deliberately
  untrustworthy, so holding writes there until close stores them in the one place
  we said not to trust.
- *Conflicts become answerable.* A 409 at turn close has nobody to tell. A 409 at
  write time is a tool error the agent reads and reacts to within the same turn,
  which is already the house style (`docs/RUNTIME.md`). The conflict becomes the
  model's problem while the model still exists.
- *The trail matches what happened.* Batching squashes "wrote, rewrote, deleted"
  into one `modified` version, destroying the history the version chain exists for.

**What triggers a push**, given that nobody announces a write: the agent writes to
a plain directory with ordinary tools. A mediating memory tool gets routed around
by bash, and a watcher process inside the sandbox needs network and a credential in
there -- the posture problem argued against above. The harness already mediates
every tool call, though, and a write can only happen during one. So reconcile from
the worker after each tool call that could have written: granularity of a tool call
rather than a turn, no credential inside the box, no new tool to bypass, and the 409
folds into that tool's result. Cheap in the common case -- stat against the
manifest, hash only what changed in mtime or size, push only that, usually nothing.

A memory write that lands before a failing turn **stands**. Agent side effects were
never transactional with the turn, exactly as for a tool that sent an email.

Instance lifetime still matters for the pull: instance-per-turn bounds a stale
working copy at one turn, where a session-lived instance can hold one for an hour.
Shared memory is an argument *for* C.

**The diff is the intended protocol, not our workaround.** `content_size_bytes`
and `content_sha256` are populated on every read "regardless of `view`", stated to
be "so sync clients can diff without fetching content", and `list(view=full)` is
labelled "the bulk-read path for export and sync". A manifest is 64 hex characters
per document; only what moved is fetched.

**Writes are attributed.** Every version carries an actor, and one variant is
`session_actor` -- "a write made by an agent during a session, through the mounted
filesystem at `/mnt/memory/`" -- alongside api, user and service-account actors.
Many writers is a designed-for condition, and the trail names which session did
what. We have nothing like this yet and should, since it is the only way to answer
"where did this memory come from" after a prompt injection.

One note on evidence: the SDK ships the client protocol, not the worker, so the
self-hosted worker's 15-second sync interval remains prose-only and is not leaned
on here. One thing the SDK does not settle: the mount slug is derived from the
store's name and "names need not be unique within a workspace", so two stores can
derive the same slug. How that is resolved is not in the types.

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
deliberately, as a divergence. That is defensible, but it is a promise to keep
forever at a cost that turns out to be driven by **file count, not bytes**.
`shutil.copytree` on this laptop's APFS, which is exactly what `local.close()`
does:

| case | files | MB | copy | MB/s |
|---|---|---|---|---|
| one 200 MB file | 1 | 200 | 0.23s | 864 |
| 200 x 1 MB | 200 | 200 | 0.37s | 546 |
| 20k x 10 KB | 20,000 | 195 | 8.4s | 23 |
| node_modules-ish, 40k x 5 KB | 40,000 | 195 | 19.1s | 10 |

The same 200 MB costs 0.23s or 19s depending on shape, so "per MB" is not a unit
that means anything here. And it is paid twice a turn: `close()` copies out to
`STATE`, the next `start()` copies back in. A `node_modules` tree is roughly 38
seconds of copying per turn on the local backend, which turns rule 5 from a matter
of taste into a measured one.

Scope of that measurement: `local` on APFS, not E2B. ADR-0012's E2B figures --
create 0.6s, snapshot 1.0s, restore 0.8s -- are real but were taken against a
near-empty filesystem, so **how an E2B snapshot scales with contents is still
unmeasured**, and plausibly block-level and closer to O(bytes).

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
