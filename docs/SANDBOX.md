# The sandbox, from scratch

Start here. This replaces the reasoning trail in `FILESYSTEM.md` with the
decisions it was circling. It is short on purpose.

## Four rules

**1. The sandbox is disposable.** Nothing in it is durable. Assume it can vanish
between any two commands. We never design around a provider's snapshot, fsync or
restore guarantees, because we never depend on them.

**2. Everything durable lives in our database.** Memory, outputs, uploads: rows
we own. The sandbox holds copies.

**3. No real secret ever enters the sandbox.** Not our provider keys, not a
user's tokens. Code in the sandbox can *use* a secret without ever *holding* it.

**4. The sandbox knows nothing about memory, outputs or mounts** -- but the
**layout is reserved from day one.** The sandbox knows a machine and files, and
every product concept is built above it. What cannot wait is the agent-visible
shape: which paths belong to the platform, and what they mean. Layout is
interface and machinery is implementation. Machinery can arrive later; an
interface introduced after agents and prompts have come to depend on its absence
is a breaking change -- a write the agent believed was scratch becomes durable and
shared, or is clobbered by a copy-in.

Rule 1 is the one that removes the overwhelm. Every durability question --
snapshot semantics, fsync, data-loss windows, restore fidelity -- is a question
about the provider's storage. Stop storing anything there and they stop being
our questions.

## The contract

### Step 1 -- a sandbox (build now)

```
start() -> sandbox_id
run(sandbox_id, command, timeout) -> (output, is_error)
stop(sandbox_id)
```

Three verbs. That is a complete sandbox for a bash tool: a place to run commands
that cannot see our keys and leaves nothing behind.

Plus the reservation from rule 4, which ships in step 1 even with zero mounts:

- **A mount root the platform owns.** The agent cannot write to it except inside
  a mount it was given. With no mounts, it cannot write there at all.
- **The system prompt states the layout from the first turn**, empty or not.
- **Mount paths are reported, never assumed.** The reference returns
  `mount_path` on the resource rather than letting the caller construct it. We
  need the same, for a concrete reason: the `local` backend on macOS has no
  `/mnt` -- an instance is a directory, not a root filesystem, and
  `sandbox-exec` cannot bind-mount -- so a literal `/mnt/memory` cannot exist
  there. What is fixed is the reported root and its meaning, not a string, and
  agents learn their paths from the prompt.

Enforcement: on `local`, `srt`'s `denyWrite`-beats-`allowWrite` can make the root
unwritable while the working directory stays writable; the exact pattern is
untested. On E2B it is **advisory until verified** -- `user=` is not a boundary
against the agent and volume mounts carry no access mode
(`SANDBOX-CONTRACTS.md` §4-5), so a root-owned mount root holds only if the
agent's user cannot `sudo`, which is unchecked.

**Lifetime is not in the contract.** Whether the harness stops a sandbox at the
end of each turn or keeps it for the session is harness policy -- the same three
verbs either way. So the contract can be settled without settling that.

### Step 2 -- files in and out (unlocks everything else)

```
write(sandbox_id, path, bytes)
read(sandbox_id, path) -> bytes
list(sandbox_id, dir) -> [(path, size, mtime)]
```

Needed the moment anything goes into the sandbox (uploads, memory) or comes out
(outputs). Both backends already have these natively: E2B's `files` API, and the
host filesystem for `local`. `list` returns size and mtime and no hash, because
neither backend offers one; the harness hashes only what changed.

After step 2, the contract is done for a long time. Everything below is built on
it without touching it.

### Later -- add only when something needs it

| extension | adds | needed when |
|---|---|---|
| read-only paths | a `readonly` flag on `write` | an agent must be *stopped* from editing, not just ignored |
| secrets | placeholder substitution at egress (below) | code in the sandbox must call an authenticated API |
| working directory survives turns | keep the sandbox for the session, or snapshot | agents need a checkout to persist between turns |
| network policy | per-sandbox allowed hosts | beyond today's single allow-list |
| limits | cpu, memory, disk caps | multi-tenant load |

Each row is additive. None requires changing the six verbs.

## Mounts are not a sandbox feature

A mount is the harness copying files into a path before a turn, and maybe copying
changes back out after. That is all.

| | copied in at turn start | copied out after tool calls | durable copy |
|---|---|---|---|
| upload | yes | no | our database |
| output | no | yes | our database |
| memory | yes | yes | our database |
| repo | `git clone` | `git push`, through a tool | GitHub |

Read-only comes free in the first version: an upload's edits are simply never
copied back, and the durable copy is ours. Enforcing it inside the sandbox is the
later extension, and only matters for telling the agent *early*.

## Memory, the simplest version that is correct

A table of `(store, path, content, sha256, updated_at, session)`, plus an
append-only history of every change.

- **Turn start:** `write` each memory into `/mnt/memory/<store>/`. Remember each
  file's sha for this turn.
- **After each tool call:** `list` the directory. For anything whose size or
  mtime moved, `read` it, hash it, and save it if the hash changed. For anything
  gone, delete it. Cost: one `list`, usually nothing else.
- **Two sessions, same file:** last write wins. The history keeps the loser, so
  nothing is lost -- only overwritten. Precondition checks come later, if needed.

The sandbox dying mid-turn loses at most what was written since the last tool
call finished. That is the durability window, and it is one tool call wide.

**The one failure that must not be silent:** if copying memory *in* fails, fail
the turn. An empty `/mnt/memory/notes/` is indistinguishable, to the agent, from
"you have no notes", and it will confidently act on the wrong one.

## Secrets: use without holding

The reference's answer, read from the SDK (`types/beta/vaults/`): a credential
has a value, a list of **allowed hosts**, and an **injection location** (header or
body). Its docstrings describe substituting the secret "when the placeholder
appears in a request header value", on "outbound" requests to "the listed hosts".

So the sandbox sees `GITHUB_TOKEN=<placeholder>`. When a request leaves for
`api.github.com`, an egress proxy swaps the placeholder for the real token. An
agent that prints the variable, or a prompt injection that exfiltrates it, gets a
placeholder that is worthless anywhere else.

*Documented by the reference:* substitution happens on outbound requests, on
allowed hosts only, where the placeholder appears. *Inferred:* that the variable
inside the sandbox holds the placeholder rather than the value -- but see below,
where Anthropic's own open-source runtime documents exactly that.

Credentials for MCP servers (`static_bearer`, `mcp_oauth`) are bound to a server
URL, and the platform makes those calls -- they never reach the sandbox at all.

For us, in order:

1. **Now:** no secrets in the sandbox, ever. Rule 3 is already true.
2. **When a tool needs one:** run that tool in the worker, not the sandbox. The
   secret stays where it already is.
3. **When sandboxed code needs one:** placeholder substitution -- and on the
   `local` backend it already exists. `srt`, which `local` runs every command
   under, has credential mode `mask`: "the sandboxed process sees a per-session
   sentinel value; the host proxy substitutes sentinel->real on egress to
   `injectHosts`" (`dist/sandbox/sandbox-config.d.ts`). It covers environment
   variables and credential files, substitutes in headers and in streamed
   request bodies, and keys on the real CONNECT destination rather than the
   spoofable `Host` header. Its failure direction is the right one: a sentinel
   the proxy misses reaches the API as the fake and auth fails -- never a leak
   (`dist/sandbox/body-substitution.d.ts`). HTTPS needs `network.tlsTerminate`,
   because the proxy must see the decrypted request to substitute in it.
   **What E2B offers here is unverified**, and that is the open question for this
   rung.

Never: putting a real secret in the sandbox's environment. Treat any secret that
enters a sandbox as leaked.

## What this deletes from today's code

- the handle, `close() -> handle` and `discard(handle)`
- `STATE/` and both `copytree` calls in `sandbox/local.py` -- measured at 19s for
  a 40,000-file tree, paid twice a turn
- the session's stored snapshot and the ordering care around replacing it

The price, stated plainly: until the "working directory survives turns"
extension is built, **files outside a mount no longer survive between turns.**
Today they do. That is a real regression for any agent that clones something in
one turn and edits it in the next, and it is the one thing to decide before
building step 1.

Rule 4's argument applies here too, and says *when*: retracting a promise is
cheap only before anyone depends on it. No consumer outside our own UI and tests
depends on this one yet, so if it is going to be retracted, the time is now.
