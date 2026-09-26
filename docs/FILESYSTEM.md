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

**C is the honest reading of rule 1** and the cheapest, and it is wrong for us as
things stand: our instance dies every turn, so "clone a repo, then add auth to
it" loses the repo between turns. The reference does not have this problem
because it never throws the machine away mid-session.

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
/mnt/memory/<slug>/           memory stores, synced, outlive every session
```

Paths copied from the reference deliberately. An agent prompt written for one
should work on the other, and the interesting design is in the rules above, not
in the names.
