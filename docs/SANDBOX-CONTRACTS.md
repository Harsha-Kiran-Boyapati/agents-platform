# Sandbox filesystem contracts, provider by provider

Research notes, read 2026-09-30, for the proposed move from four verbs to six
(`start`, `execute`, `close`, `put`, `get`, `walk`, no handle). Written to answer
one question: **what does anyone actually guarantee about files on disk?**

**Method and trust order.** SDK source first (a shipped type cannot be aspirational),
then the provider's own docs, then nothing. E2B read from
`/Users/hk/practice/agents-platform/.venv/lib/python3*/site-packages/e2b/` (version
2.51.0, `e2b_code_interpreter` 2.10.0). Anthropic read from `anthropic` 1.9.0,
`pip download anthropic --no-deps`, unpacked to a scratch directory; the paths below
are relative to `anthropic/` inside that wheel so they can be re-derived. Cloudflare
read from `developers.cloudflare.com` plus the local `cloudflare:sandbox-next` and
`cloudflare:sandbox-stable` skill files. Modal, Daytona and Fly from their docs only.

**Every claim is marked.** **documented** = the provider states it in prose or in a
shipped docstring. **observed** = read out of source, or run here. **inferred** = my
reasoning, and it may be wrong. No inference is dressed as a guarantee. Where a
thing is simply not stated anywhere I could find, it says so; that is a finding, not
a gap to paper over.

**What this file deliberately does not repeat.** `docs/REFERENCE.md` part three and
four already carry the reference's mount table, the 8 GB / 10 GB cloud sandbox specs,
the outputs-upload eventual-consistency quote, and the self-hosted work queue.
`docs/FILESYSTEM.md` already carries the five rules and the memory sync table. What
is below is what those files do not say, or say wrongly.

---

# 1. Durability — the most important question, and the thinnest evidence

The headline: **not one provider documents an fsync contract, and only one
documents anything at all about a write that was in flight when state was
captured.** Everything else is silence, and the silence is the finding.

## 1.1 The one primary statement about in-flight writes

Cloudflare, on backups:

> "Partially written files may not be captured consistently. Completed writes are
> included."

— <https://developers.cloudflare.com/sandbox/api/backups/> (**documented**)

That is the whole industry's written position on the question, as far as I can find.
It says: a `write(2)` that returned is in; a `write(2)` in progress may be torn. It
does *not* say whether "completed" means the syscall returned or the page cache was
flushed, and the page does not mention `fsync`, `sync` or `O_DIRECT` anywhere.
(**inferred**: since the backup is produced by walking the live filesystem into a
squashfs archive from inside the same kernel, page cache is coherent and an `fsync`
is not needed for a *backup* to see a completed write. That is reasoning about
Linux, not a Cloudflare guarantee.)

## 1.2 Per-provider durability table

Read "—" as *not documented anywhere I could find*, not as *no*.

| | (a) command completes | (b) pause / resume | (c) snapshot / restore | (d) idle or hard timeout kill | (e) provider restart / migration |
|---|---|---|---|---|---|
| **E2B** | — | files **and memory** restored; opt out with `keep_memory=False` | files **and memory** captured; sandbox briefly paused and resumed | **default is `kill`** — filesystem gone. Opt in to `on_timeout: pause` | — |
| **Anthropic cloud** | — | no pause/resume exists | no snapshot exists | — | — |
| **Anthropic self-hosted** | — | n/a (your infrastructure) | n/a | n/a | n/a |
| **Cloudflare** | — | **fresh disk from the image** on next start | snapshot restores saved files only; not mounts, memory, processes, `/run` | inactivity timeout → `SIGTERM` → stop "shortly after"; disk ends | disk ends |
| **Modal** | — | no pause; snapshot **terminates** the sandbox | filesystem snapshot = delta from base image; memory snapshot = full clone | timeout → `Finished`, no further commands | — |
| **Modal Volume** | visible in-container; **not durable until a commit** | n/a | not covered by a sandbox snapshot | final commit on shutdown | — |
| **Daytona** | — | stop/archive retain the filesystem | — | auto-stop / auto-archive / auto-delete | — |
| **Fly volume** | — | n/a | daily block-level snapshot, 5-day default retention | n/a | **single NVMe on one host; drive failure = data lost** |

Sources for each row are in the per-provider sections below.

## 1.3 E2B: the default on timeout is to destroy the filesystem

The single most operationally important thing I found, and it is in a docstring
rather than in prose:

> `lifecycle`: Sandbox lifecycle configuration — `on_timeout`: `"kill"` or
> `"pause"` (omitted from the request when unset, leaving the API's default,
> currently `"kill"`, in effect), or an object `{"action": "pause"|"kill",
> "keep_memory": bool}` where `keep_memory` set to `False` makes a timeout
> auto-pause filesystem-only (cold-boots on resume; cannot be combined with
> `auto_resume`); an omitted `keep_memory` leaves the snapshot kind to the API;
> `auto_resume`: leave unset to let the API pick the behavior, set `False` to opt
> out explicitly, or `True` (only when `on_timeout` action is `"pause"`).

— `e2b/sandbox_sync/main.py:202` (identically at `e2b/sandbox_async/main.py:202`)
(**documented**, in the SDK)

**This is a live defect in our `sandbox/e2b.py`.** `start()` passes
`timeout=TURN_TIMEOUT_SECONDS` (900s by default, `sandbox/e2b.py:18`) and no
`lifecycle`. So a turn that runs longer than fifteen minutes does not get a paused
box we can snapshot — it gets a killed box, and `close()` then fails its
`create_snapshot()`, returns `None`, and the session silently keeps the *previous*
turn's handle. Everything the long turn wrote is gone. Passing
`lifecycle={"on_timeout": {"action": "pause", "keep_memory": False}}` turns that
from data loss into a cold-bootable filesystem. (**observed**, from our source and
the docstring above; I have not run a >900s turn to see it.)

## 1.4 E2B pause/resume, verbatim

> "all the files in the sandbox's filesystem will be restored and all the running
> processes, loaded variables, data, etc. will be restored."

> "A paused sandbox is kept indefinitely. There is no time-to-live and no automatic
> deletion."

> pausing takes "approximately 4 seconds per 1 GiB of RAM"; resuming
> "approximately 1 second". "After a sandbox is paused and resumed, the continuous
> runtime limit is reset."

— <https://docs.e2b.dev/sandbox/persistence> (**documented**)

Two things follow that we do not currently know. **Pause cost scales with RAM, not
with disk** — which is the opposite shape from `local`'s cost, where
`docs/FILESYSTEM.md` measured file *count* as the driver. And **there is no TTL on
a paused sandbox**, so E2B's leak mode is paused boxes rather than snapshots.

`keep_memory=False` is the knob that makes pause filesystem-only:

> ":param keep_memory: When `False`, the in-memory state is dropped and only the
> filesystem is persisted (no memory snapshot); resuming such a sandbox cold-boots
> (reboots) it from disk, losing running processes and open connections."

— `e2b/sandbox_async/main.py:826` (**documented**, in the SDK)

And the symmetric knob on the way back in, `connect(on_resume=...)`:

> ":param on_resume: `"restore"` (the default) restores the memory snapshot;
> `"reboot"` [...] Rejected where filesystem-only resume is not enabled; a no-op
> for a snapshot [without memory]"

— `e2b/sandbox_async/main.py:281` (**documented**, in the SDK)

## 1.5 Cloudflare, the candid one

Containers:

> "All disk is ephemeral by default. When a Container instance goes to sleep, the
> next time it starts, it uses a fresh disk from the container image."

— <https://developers.cloudflare.com/containers/faq/>, under the heading "Is disk
persistent? What happens to my disk when my container sleeps?" (**documented**)

> "When the platform is about to stop a container instance, it: 1. Sends `SIGTERM`
> to the main process in the container. 2. Waits up to 15 minutes for that process
> to exit. 3. Sends `SIGKILL` if the process is still running."

— <https://developers.cloudflare.com/containers/platform-details/architecture/>
(**documented**)

Sandboxes, which sit on Containers:

> "The disk of an instance holds the repository, installed packages, configuration
> files, and output written by commands... All of it ends when the instance stops."

> "An instance stops when one of these happens: The inactivity timeout ends. Your
> Worker calls `destroy()`. The main process exits."

> "When the inactivity timeout ends, every process in the instance receives
> `SIGTERM`, and Cloudflare stops the instance shortly after, whether or not the
> processes exit."

> "Cloudflare does not wake the Durable Object when its instance stops."

> "Changes made after the last snapshot exist only in the current instance, so save
> another snapshot before the instance stops."

> "Files in `/run` are in memory, and a snapshot does not save them."

> "Files in a mounted R2 bucket are objects in that bucket. They remain after every
> instance stops."

> "After the Durable Object becomes inactive, the instance keeps running for the
> time set with `setInactivityTimeout()`, up to 6 hours."

— <https://developers.cloudflare.com/sandbox/concepts/lifetime/> (**documented**)

The last two quotes together are **a documented data-loss window, stated as such**:
your code is the only thing that can snapshot, your code lives in a Durable Object,
and the platform will not wake the Durable Object to tell it the instance is going
away. There is no "before you die" callback. Note also the two docs disagree on the
grace period — Containers says up to 15 minutes before `SIGKILL`, Sandboxes says
"shortly after, whether or not the processes exit". (**observed**, comparing the two
pages; which one governs a Sandbox is **not documented**.)

## 1.6 Modal: the only provider that states a consistency model, and it is lossy

> "Any Volume changes made within a container need to be committed for those the
> changes to become visible outside the current container."

> "every few seconds while your Function or Sandbox executes, the contents of
> attached Volumes will be committed without your application code calling
> `.commit`."

> "a final snapshot and commit is also automatically performed on container
> shutdown."

> "Last write wins in case of concurrent modification of the same file — any data
> the last writer didn't have when committing changes will be lost!"

> "We cannot yet guarantee that no data will be lost, so we don't recommend using
> Volumes v2 for mission-critical data at this time."

— <https://modal.com/docs/guide/volumes> (**documented**)

"Every few seconds" plus "final commit on shutdown" is a **bounded, documented
data-loss window of a few seconds** for anything that kills the container without a
clean shutdown. It is the closest thing in this whole survey to the honest sentence
we would want to write ourselves.

For sandboxes specifically:

> "For Volumes, changes are persisted by background commits that run every few
> seconds while the Sandbox executes, with a final commit when the Sandbox
> terminates."

and for Volumes v2 an explicit flush primitive: running `sync` on the mountpoint
"persists all data and metadata changes to the Volume's storage without waiting for
the Sandbox to terminate."

— <https://modal.com/docs/guide/sandbox-files> (**documented**)

That `sync`-on-mountpoint is the **only explicit flush verb any provider exposes.**

Sandbox lifetime: "Sandboxes have a default maximum lifetime of 5 minutes", up to 24
hours via `timeout`; on expiry the sandbox enters `Finished` and "no further commands
can be executed inside the Sandbox"; `idle_timeout` terminates on inactivity, where
active means running commands, stdin writes, or open TCP connections over tunnels.
For >24h work Modal's own advice is to snapshot and restore into a new sandbox.
— <https://modal.com/docs/guide/sandbox> (**documented**). Whether the ephemeral
sandbox filesystem survives `Finished` is **not documented** on that page.

## 1.7 Anthropic cloud: durability is not a documented property of the sandbox

The cloud sandbox reference page is a list of installed packages and four hardware
rows. It contains **no statement about lifetime, idle behaviour, pause, resume,
snapshot, restart, or data loss.** — <https://platform.claude.com/docs/en/managed-agents/cloud-sandboxes-reference>
(**observed**: I read the whole page; the absence is the content.)

Reinforcing that from the SDK: `BetaCloudConfig` has exactly three fields —
`networking`, `packages`, `type` (`types/beta/beta_cloud_config.py`). **There is no
disk, storage, volume or persistence knob on a cloud environment at all.**
(**observed**.) And the session object exposes no filesystem: grepping
`types/beta/` for filesystem verbs returns only the memory-store and file *resource*
configs. (**observed**.)

So for the reference, durability is a property of a **mount**, never of the sandbox —
which is what `docs/REFERENCE.md` part four concluded, and this is the SDK-side
confirmation of it. The one new durability wrinkle: an uploaded file carries
`expires_at`, "RFC 3339 datetime string representing when the file will expire and
become unavailable for download... For files uploaded with `expires_in_seconds`,
this is the upload time plus that value", plus a `downloadable` flag
(`types/beta/beta_file_metadata.py`) (**documented**, in the SDK). Outputs are
durable *until they expire*, which `docs/FILESYSTEM.md` does not mention.

One self-hosted-only durability fact, flagged because we have conflated the two
systems before: work items "are queued when sessions are created **or when
long-dormant sessions receive new messages**" (`types/beta/environments/beta_self_hosted_work.py`)
(**documented**, in the SDK). On self-hosted, a dormant session's sandbox is
re-established by your worker from nothing; there is no platform-side filesystem to
come back to. This says nothing about cloud.

## 1.8 Fly: the only provider that tells you its storage is one disk on one machine

> "A Fly Volume is a slice of an NVMe drive on the same physical server as the
> Machine on which it's mounted and it's tied to that hardware."

> "If you only have a single copy of your data on a single volume, and that drive
> fails, then the data is lost."

> "**Warning: Always provision at least two volumes per app.** Running an app with a
> single Machine and volume leaves you at risk for downtime and data loss."

> "Volumes don't have built-in replication between them, so your app or database
> needs to take care of replicating data between volumes."

> "Fly.io takes daily block-level snapshots of volumes. We keep snapshots for five
> days by default, but you can configure the snapshot retention to be from 1 to 60
> days."

> "Daily automatic snapshots may not have your latest data. You should still
> implement your own backup plan for important data."

— <https://docs.fly.io/volumes/overview/> (**documented**)

Whether a Machine's rootfs survives a restart is **not stated** on that page; it only
says ephemeral root filesystems are "heavily limited" and "should only be used for
temporary data". (**observed**.)

## 1.9 Daytona

States are started / stopped / archived / deleted, with auto-stop, auto-pause,
auto-archive, auto-delete and a wall-clock TTL as separate settings.
— <https://www.daytona.io/docs/en/sandboxes/> (**documented**). The page I could
reach lists the transitions but **does not state whether the filesystem is preserved
across each one, where archived filesystem data lives, or the default intervals**;
the `sandbox-management` page I tried for that returned 404. (**observed**.) So
Daytona's durability contract is, for our purposes, **unverified**.

---

# 2. Snapshot semantics — and the ADR-0012 claim does not survive

## 2.1 The claim under test

`docs/adr/0012-a-sandbox-instance-lives-for-one-turn.md` says:

> "Snapshots are self-contained — deleting a parent leaves its children readable —
> so keeping only the latest is safe."

**Verdict: not documented by E2B anywhere I could find, and the surrounding evidence
points the other way.** Details below. I could not refute it outright either — it may
well be true, and it may have been measured. But it is presented as a fact and it is
sourced to nothing, and the decision it justifies ("keeping only the latest is safe")
is exactly the one you do not want resting on an unsourced belief.

## 2.2 What E2B actually says, and what the SDK shows

The docs page on snapshots says a snapshot is "a persistent point-in-time capture of
a running sandbox, including both its filesystem and memory state", that "The
original sandbox continues running after the snapshot is created", and that "During
the snapshot, the sandbox is temporarily paused and resumed. This causes all active
connections... to be dropped."
— <https://docs.e2b.dev/sandbox/snapshots> (**documented**)

It says **nothing** about layering, parents, chains, deletion of a parent, retention
or expiry. (**observed**: I asked the page for exactly those and it has no such
statements.)

The SDK, however, shows the underlying model, and the model is *templates*:

- `create_snapshot(name=...)`: "If a snapshot template with this name already exists,
  a new build will be assigned to the existing template instead of creating a new
  one." — `e2b/sandbox_async/main.py:920` (**documented**, in the SDK)
- "Snapshots are persistent and survive sandbox deletion." — `e2b/sandbox_async/main.py:915`
  (**documented**, in the SDK)
- `delete_snapshot(snapshot_id)` is implemented as `DELETE /templates/{template_id}`
  — `e2b/sandbox_sync/sandbox_api.py:507-522` (**observed**)
- `list_snapshots(name=...)`: "Filter snapshots by name or ID, optionally
  tag-qualified (e.g. `"my-snapshot"`, `"my-project/my-snapshot"` or
  `"my-snapshot:v1"`)" — `e2b/sandbox_async/main.py` `list_snapshots` docstring
  (**documented**, in the SDK)
- `TemplateWithBuilds` carries `builds: list[TemplateBuild]`; `TemplateTag` is
  `(tag, build_id, created_at)`; `Template` carries `build_id` = "Identifier of the
  last successful build for given template", `build_count`, and `disk_size_mb`
  — `e2b/api/client/models/{template_with_builds,template_tag,template}.py`
  (**observed**)

So: **E2B does version snapshots.** A snapshot is a build inside a template; a
template holds many builds; tags point at builds; the tag syntax `name:v1` is a
generation. That is a straight answer to "does any provider keep generations", and
it is not in any of our docs.

It also produces a hazard our `discard()` would hit the moment we ever passed a
`name`: because `delete_snapshot` deletes the *template*, and a same-named
`create_snapshot` adds a *build to that same template*, discarding the previous
handle would delete the template the current handle's build lives in. Our code
passes no name (`sandbox/e2b.py:65`), so each snapshot gets its own template and we
are safe today — by accident, not by design. (**observed** for the mechanism;
**inferred** for the consequence, since I did not run it.)

## 2.3 Modal: explicitly a delta, and deleting a parent explicitly breaks children

Filesystem snapshots are "calculated as the difference from your base image, so only
modified files are stored", they behave as Images, and **"Deletion is permanent and
breaks dependent Sandboxes."** Memory snapshots capture "entire state, both in memory
and on the filesystem"; "Mounted Volumes are not covered by this Snapshot"; TCP
connections are closed; and — the one to notice — **"Snapshotting a Sandbox will
currently cause it to terminate."** Retention: filesystem and directory snapshots
default to 30 days (`snapshot_filesystem(self, timeout=55, *, ttl=30 * 24 * 3600)`),
memory snapshots to 7 days and not extendable; expired snapshots raise `NotFoundError`.
— <https://modal.com/docs/guide/sandbox-snapshots> and
<https://modal.com/docs/reference/modal.Sandbox> (**documented**)

**This is the direct counter-example to ADR-0012's premise.** The premise is not a
property of snapshots in general; it is a property of *some implementations*. On the
provider that documents its layering, "keeping only the latest" is unsafe.

Modal also has a mount-a-snapshot verb we have no analogue for:
`Sandbox.mount_image("/path", snapshot)` and `unmount_image("/path")` (**documented**).

## 2.4 Cloudflare: self-contained by construction, and it expires

`createBackup(options: BackupOptions): Promise<DirectoryBackup>` /
`restoreBackup(backup: DirectoryBackup): Promise<RestoreBackupResult>`, where each
backup is an independent compressed squashfs archive in R2 and "DirectoryBackup is
serializable. Store it in KV, D1, or Durable Object storage." "Overlapping backups
are independent. Restoring a parent directory overwrites subdirectory mounts."
Default TTL 3 days (259,200s), and — the trap — **"ttl is enforced at restore time
only. Expired objects remain in R2 until you delete them or an R2 lifecycle rule
removes them."** Failure surface is typed: `InvalidBackupConfigError`,
`BackupCreateError`, `BackupNotFoundError`, `BackupExpiredError`,
`BackupRestoreError`. `BackupOptions` is
`{dir, name?, ttl?, gitignore?, excludes?, localBucket?, compression?: {format?: "gzip"|"lz4"|"zstd", threads?}, multipart?}`.
— <https://developers.cloudflare.com/sandbox/api/backups/> (**documented**)

Separately, the instance-level snapshot "expires 30 days after it is created or last
restored" and "does not save separately mounted filesystems, memory, or processes".
— <https://developers.cloudflare.com/sandbox/concepts/lifetime/> (**documented**)

"Expires 30 days after it is created **or last restored**" is a design we should
steal outright: a handle that is used stays alive, a handle that is abandoned ages
out. It is garbage collection without a sweeper, and it is the thing ADR-0010's
"6322 abandoned directories" problem actually wanted.

## 2.5 Snapshot corruption

**Not documented by anyone.** Cloudflare has a named `BackupRestoreError` and
Modal raises `NotFoundError` on an expired snapshot; neither says what happens if the
stored bytes are bad. E2B and Anthropic say nothing. This is the largest unanswered
question in the whole survey and it is the one our `close()` returning `None`
pretends to cover.

---

# 3. The verb set — what providers actually expose

## 3.1 Comparison table

Filesystem verbs only; command execution excluded. "—" means the provider has no
such verb.

| concept | E2B (`sandbox.files.*`) | Anthropic cloud | Cloudflare (stable) | Modal (`sb.filesystem`) | Daytona (`sandbox.fs`) |
|---|---|---|---|---|---|
| write bytes | `write(path, data, user=, gzip=, use_octet_stream=, metadata=)` | — | `writeFile(path, content, options?)` | `write_text(content, path)`, `copy_from_local` | `upload_file`, `upload_files`, `upload_file_stream` |
| write many | `write_files([WriteEntry], ...)` | — | — | — | `upload_files([FileUpload])` |
| read bytes | `read(path, format=, user=)` | — | `readFile(path, options?)` | `read_text(path)`, `copy_to_local` | `download_file`, `download_files`, `download_file_stream` |
| list / walk | **`list(path, depth=1, user=)` → `List[EntryInfo]`** | — | — | `list_files(remote_path)` | **`list_files(path, depth=None)` → `list[FileInfo]`** |
| stat | `get_info(path)` → `EntryInfo` | — | — | `stat(path)` | `get_file_info(path)` → `FileInfo` |
| exists | `exists(path)` → bool | — | `exists(path)` | — | — |
| mkdir | `make_dir(path)` | — | `mkdir(path, options?)` | `make_directory(path, create_parents=True)` | `create_folder(path, mode)` |
| remove | `remove(path)` | — | `deleteFile(path)` | `remove(path, recursive=False)` | `delete_file(path, recursive=False)` |
| rename / move | `rename(old, new)` | — | `renameFile`, `moveFile` | — | `move_files(source, destination)` |
| watch | `watch_dir(path)` | — | — | `watch(path, filter=, recursive=, timeout=)` | — |
| permissions | **via `user=` on every call** | — | — | — | **`set_file_permissions(path, mode=, owner=, group=)`** |
| search names | — | — | — | — | `search_files(path, pattern)` |
| grep contents | — | — | — | — | `find_files(path, pattern)` → `list[Match]` |
| bulk edit | — | — | — | — | `replace_in_files(files, pattern, new_value)` |
| git | `sandbox.git` (`e2b/sandbox_sync/git.py`) | `github_repository` resource | `gitCheckout(repoUrl, options?)` (removed on `@next`) | — | — |
| mount an external store | `volume_mounts={path: Volume\|name}` at create | `resources[]` | `mountBucket(bucket, mountPath, options?)` / `unmountBucket(mountPath)` | `mount_image(path, snapshot)` / `unmount_image(path)` | — |
| snapshot | `create_snapshot(name=)`, `list_snapshots`, `delete_snapshot` | — | `createBackup`, `restoreBackup` | `snapshot_filesystem(ttl=)`, `snapshot_directory(path, ttl=)` | — |
| pause / resume | `pause(keep_memory=)`, `connect(on_resume=)` | — | sleep is implicit | — | stop / archive / start |
| fork | `fork(timeout=, count=)` | — | — | — | — |
| content hash | **none** | `content_sha256` on a *memory*, not a file | — | — | **none** |
| flush / fsync | — | — | — | **`sync` on a Volumes-v2 mountpoint** | — |

Sources: `e2b/sandbox_sync/filesystem/filesystem.py` (method definitions at lines
106/256/296/447/486/517/545/569/602/633), `e2b/sandbox_sync/main.py`,
`anthropic/types/beta/`, <https://developers.cloudflare.com/sandbox/api/files/>,
<https://developers.cloudflare.com/sandbox/api/storage/>,
<https://modal.com/docs/guide/sandbox-files>,
<https://www.daytona.io/docs/en/python-sdk/sync/file-system/>.

## 3.2 `walk` exists, and it is spelled `list(path, depth)`

Two providers give you a depth-parameterised listing with size and mtime, and they
give it the *same shape*:

- E2B: `list(self, path, depth: Optional[int] = 1, user=None, request_timeout=None) -> List[EntryInfo]`,
  with "depth should be at least 1" enforced client-side
  (`e2b/sandbox_sync/filesystem/filesystem.py:447-462`) (**observed**)
- Daytona: `list_files(path: str, depth: int | None = None, request_timeout=None) -> list[FileInfo]`,
  "depth=1 (default) lists the directory's entries, depth=2 also includes their
  children"; `path` is included on each entry only when `depth` is used
  (**documented**)

Note that this is the *same* `depth` convention as the memory store's
`memories.list(path_prefix=, depth=)`, where "omit it (or pass 0) to list the whole
subtree, or pass 1 to list only the immediate children" and "Other values return a
400 error" (<https://platform.claude.com/docs/en/managed-agents/memory>,
**documented**). Three independent APIs converged on `(path, depth)`. If our `walk`
takes a bare path and always recurses, we are the outlier; **`walk(instance, path,
depth=1)` is the shape the field actually uses.** (**inferred**, from three
instances.)

Cloudflare stable has **no listing verb at all** — the Files API page documents
`writeFile`, `readFile`, `exists`, `mkdir`, `deleteFile`, `renameFile`, `moveFile`,
`gitCheckout` and nothing else (**observed**). Anthropic exposes no filesystem verbs
on a session whatsoever (**observed**).

## 3.3 Content hashes: nobody

Confirming what the task already suspected, and extending it: I grepped the whole
E2B SDK for `sha`, `hash`, `checksum`, `etag`, `md5` across the filesystem and volume
modules and got **zero hits** (**observed**). Daytona's `FileInfo` is
`name, is_dir, size, mode, mod_time, permissions, owner, group, path` — no hash
(**documented**). Anthropic's `BetaFileMetadata` is
`id, created_at, filename, mime_type, size_bytes, type, downloadable?, expires_at?, scope?`
— no hash (**observed**, `types/beta/beta_file_metadata.py`). Cloudflare documents
none.

**The only `content_sha256` in the entire survey is on a memory, not a file**, and it
exists there because memories have a CAS precondition to support. `Memory` carries
"the `content_size_bytes` and `content_sha256` fields are always populated so sync
clients can diff without fetching content"
(`types/beta/memory_stores/beta_managed_agents_memory.py:12`) (**documented**, in the
SDK — and this confirms `docs/FILESYSTEM.md`'s reading rather than contradicting it).

So if `walk` is to serve a syncer, **we would be inventing the hash, not copying it**,
and everyone else's syncer diffs on `(size, mtime)` and re-reads on doubt. That is a
real design decision and it should be recorded as ours.

## 3.4 What E2B has instead of a hash: xattr metadata

New, and interesting for a mount model:

> `metadata`: "User-defined metadata stored on the file as `user.e2b.*` extended
> attributes. On writes this reflects the metadata supplied on upload; on reads
> (`get_info`, `list`, `rename`) it reflects any `user.e2b.*` xattr on the file,
> including ones set out-of-band. `None` when none is set."

— `e2b/sandbox/filesystem/filesystem.py:71-77` (**documented**, in the SDK). Sent as
request-scoped `X-Metadata-*` headers, so "the same metadata is applied to every file
in a multi-file upload"; keys are lowercased; requires envd 0.6.2+
(`e2b/sandbox_sync/filesystem/filesystem.py:296-320`) (**observed**).

That is a place to hang a content hash, a source mount id, or a "do not snapshot this"
marker **inside the filesystem itself**, surviving a snapshot, with no side table.
(**inferred**: nobody documents using it that way.)

## 3.5 `put(..., mode)` has no counterpart at E2B

E2B's `write()` takes `path, data, user, request_timeout, gzip, use_octet_stream,
metadata` — **no mode, no permission bits**
(`e2b/sandbox_sync/filesystem/filesystem.py:256-264`) (**observed**). `EntryInfo`
*reports* `mode` and `permissions` but nothing sets them. Daytona is the only
provider with a write-side permission verb (`set_file_permissions(path, mode, owner,
group)`), and Daytona's `create_folder(path, mode)` requires a mode. So a `mode`
argument on `put` is implementable on Daytona and on `local`, and on E2B would have
to be a `chmod` through `execute` — which is exactly the kind of quiet fallback that
makes a contract a lie. (**inferred**.)

---

# 4. Mounts vs plain files — two providers model a mount, and their vocabularies differ

## 4.1 The vocabularies, side by side

| | Anthropic (`resources[]`) | E2B (`volume_mounts`) | Cloudflare (`mountBucket`) |
|---|---|---|---|
| what is projected | a file, a GitHub repo, or a memory store | a named `Volume` | an R2/S3/GCS bucket |
| addressed by | `file_id` / `url` / `memory_store_id` | `Volume` instance or volume `name` | binding name or remote bucket name |
| path | `mount_path`, defaulted per type | `path` | `mountPath` |
| access mode | **`access: read_write \| read_only`, memory store only** | **none** | **`readOnly` (default false)** |
| sub-selection | `checkout: branch \| commit` (repo only) | none | `prefix` |
| guidance to the agent | **`instructions`, max 4096 chars, rendered into the system prompt** | none | none |
| credentials | server-side | volume `token` | `credentials {accessKeyId, secretAccessKey}`, `credentialProxy` |
| transport knobs | none | none | `endpoint`, `provider`, `s3fsOptions`, `localBucket` |
| attach at runtime | files yes; **memory stores only at session creation** | at create only | yes, and `unmountBucket` |

Sources: `anthropic/types/beta/beta_managed_agents_{file,github_repository,memory_store}_resource_config.py`
and `beta_managed_agents_session_resource_config.py` (**observed**);
`e2b/sandbox_sync/main.py:46,180,212-220` and
`e2b/api/client/models/sandbox_volume_mount.py` (**observed**);
<https://developers.cloudflare.com/sandbox/api/storage/> (**documented**);
<https://platform.claude.com/docs/en/managed-agents/memory> (**documented**).

## 4.2 What this does to `Mount = (store, path, mode, sole_copy, exclusive, merge, transport)`

`docs/FILESYSTEM.md` proposes a seven-tuple. The field evidence:

- **`path` and `mode`**: universal. Every mount model has a path; two of three have a
  mode.
- **`instructions`**: nobody has it except Anthropic, and Anthropic has it as a
  *first-class field on the mount*, capped at 4096 characters, "Rendered into the
  memory section of the system prompt"
  (`types/beta/beta_managed_agents_memory_store_resource_config.py`) (**documented**,
  in the SDK). `docs/FILESYSTEM.md` rule 3 says every mount is announced in the
  system prompt; it does not say the announcement is *per-attachment data on the
  mount*, which is what makes the same store readable as reference material in one
  session and as a scratchpad in another. **This field is missing from our tuple and
  should be in it.**
- **`transport`**: Cloudflare puts transport on the mount too, and much more of it
  (`endpoint`, `provider`, `s3fsOptions`) — so `transport` as a derived one-of-two is
  a simplification, not a discovery.
- **`sole_copy`, `exclusive`, `merge`**: **no provider models any of these.** They are
  ours. That is not a criticism — they are the fields that derive the snapshot set —
  but nothing out there validates them, and a reader of `FILESYSTEM.md` could come
  away thinking they were copied. (**observed**, by exhaustion of the three mount
  models above.)

## 4.3 E2B volumes are a real, separately-addressable store with its own API

Not just a mount flag — `e2b/volume/volume_sync.py` is a full client:
`Volume.create(name)`, `Volume.connect(volume_id)`, `list()`, `destroy(volume_id)`,
`make_dir`, `exists`, `get_info`, `update_metadata`, `read_file`, `write_file`,
`remove`, plus an instance `list()`. `VolumeEntryStat` is richer than the sandbox's
own `EntryInfo`: `name, type, path, size, mode, uid, gid, atime, mtime, ctime,
target` — **three timestamps and numeric uid/gid**, where `EntryInfo` gives one
timestamp and string owner/group (`e2b/volume/types.py`) (**observed**).

So E2B lets you read and write the durable store **without a sandbox running at all**,
which is the shape `docs/FILESYSTEM.md` calls "copy-in, sync-out" done by the
provider. And `VolumeAndToken` carries a per-volume `token` and an optional BYOC
`domain` (**observed**) — the volume is its own security principal.

---

# 5. Read-only enforcement — four distinct mechanisms, and one of them is a fiction

## 5.1 Filesystem-level, by the platform (the strong one)

> "`access` is enforced at the filesystem level: a `read_only` mount rejects writes,
> while writes to a `read_write` mount produce memory versions attributed to the
> session."

> "writes to any other path under `/mnt/memory/` fail, because the sandbox mounts
> that parent directory read-only."

— <https://platform.claude.com/docs/en/managed-agents/memory> (**documented**)

This is the mechanism `docs/FILESYSTEM.md` rules 2 and 4 describe, and it is correctly
described — **for cloud**. See §7.2 for what happens to it on self-hosted.

## 5.2 Mount option (Cloudflare)

`readOnly` on `MountBucketOptions`, default false; the mount is an s3fs FUSE mount, so
enforcement is at the FUSE layer. — <https://developers.cloudflare.com/sandbox/api/storage/>
(**documented**)

## 5.3 Lifecycle-based (Anthropic)

> "Archiving makes a store read-only and prevents it from being attached to new
> sessions. Archiving is one-way; there is no unarchive."

— <https://platform.claude.com/docs/en/managed-agents/memory> (**documented**).
Also surfaced as a typed run error, `memory_store_archived_error`
(`types/beta/beta_managed_agents_memory_store_archived_run_error.py`) (**observed**).
A read-only *store*, not a read-only mount — cheaper than a mount mode and it cannot
be forgotten at a call site.

## 5.4 `user=` (E2B) — and this is not a boundary against code inside the box

The task noted E2B accepts `user=` on `commands.run` and on `files.*`. Reading how it
is implemented changes what it means:

```python
def authentication_header(envd_version, user=None) -> dict[str, str]:
    ...
    value = f"{user}:"
    encoded = base64.b64encode(value.encode("utf-8")).decode("utf-8")
    return {"Authorization": f"Basic {encoded}"}
```

— `e2b/envd/utils.py:45-60` (**observed**)

`user=` is an **HTTP Basic header with the username and an empty password**, asserted
by the client to `envd` and trusted. The default is `"user"`
(`e2b/connection_config.py:420,425`). Separately, `envd` is gated by an
`X-Access-Token` header the control plane issues at create/connect time
(`e2b/sandbox_sync/main.py:1073-1074`), and the `secure` parameter is now a no-op:
"Deprecated — every sandbox secures envd access; accepted for backward compatibility
and ignored" (`e2b/sandbox_sync/main.py:191`) (**documented**, in the SDK).

So: `user=` separates *our* calls from each other, and the envd access token is what
separates us from the agent. (**inferred**, and worth testing before we rely on it:
whether a process inside the sandbox can reach `envd` and present
`Authorization: Basic cm9vdDo=` is **not documented**, and if it can, any per-user
scheme we build on `user=` is decoration.) **We should not describe `user=` as
read-only enforcement against the agent until that is tested.**

## 5.5 The explicit "do not do this" from the reference

> "do not mount the store path read-only, because the worker itself must create the
> directory and write the downloaded memories into it."

— <https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes>
(**documented**)

A read-only mount breaks the *syncer*, which needs write access to the same path the
agent must not write. The reference's answer on self-hosted is not a mount mode at
all — it is *tool-level refusal* plus *removing bash*. Which is the next section.

---

# 6. Idempotency and reconnection — there is no answer, anywhere

## 6.1 E2B: nothing declared idempotent, and retries only on 429

Every filesystem RPC in the generated Connect client is declared
`idempotency_level=IdempotencyLevel.UNKNOWN` — all of `stat`, `list_dir`, `remove`,
`rename`, `make_dir`, `watch_dir` and the rest
(`e2b/envd/filesystem/filesystem_connect.py`, ~19 occurrences) (**observed**).

The retry transport retries **only** a 429 that carries a `Retry-After` header, and
only when the body is replayable:

> "Retry replayable requests after a 429 carrying `Retry-After`."
> "Iterators, files, and other streaming bodies may be consumed by the first attempt
> and cannot be safely replayed without buffering them."

— `e2b/retry.py:66,82-84` (**documented**, in the SDK)

There is **no idempotency key, no request id, no `If-Match`, no ETag** anywhere in the
E2B SDK (**observed**). So a `write` that dies mid-flight has an unknown outcome and
the only recovery is to `get_info` and look, or to write again and accept that a
partial file may be on disk in between.

Two related sharp edges found in the same file, worth knowing before we wrap it:

- A **streamed** upload carries no client-side timeout at all — "a stuck streamed
  upload is bounded server-side (envd's per-read idle timeout, envd >= 0.6.7)"
  (`e2b/sandbox_sync/filesystem/filesystem.py:~348`) (**documented**, in the SDK).
  A `put` given a file object therefore has no deadline we control.
- Command `timeout` "bounds the whole stream; `request_timeout` has no per-call
  equivalent here" (`e2b/sandbox_sync/commands/command.py:~308`) (**documented**, in
  the SDK) — so `execute`'s timeout is a stream deadline, not a process limit, which
  is a different thing from what our docstring implies.

## 6.2 The only reconnection story in the survey is a CAS, and it is on memories

> "To avoid clobbering a concurrent write, pass a `content_sha256` precondition. The
> update only applies if the stored content hash still matches the one you read; on
> mismatch, re-read the memory and retry against the fresh state."

— <https://platform.claude.com/docs/en/managed-agents/memory> (**documented**), and
"Currently the only supported variant is `content_sha256`"
(`types/beta/memory_stores/beta_managed_agents_precondition_param.py`) (**documented**,
in the SDK).

One detail for anyone implementing against it: a redacted version "returns 200 with
`content`, `path`, `content_size_bytes`, and `content_sha256` set to `null`; branch
on `redacted_at`, not HTTP status"
(`types/beta/memory_stores/beta_managed_agents_memory_version.py:14`) (**documented**,
in the SDK).

## 6.3 Cloudflare and Modal

Cloudflare documents nothing about mid-operation reconnection for files. Modal's
answer is implicitly "commit again" — commits are idempotent by construction because
they push whole-volume state, at the cost of "last write wins... any data the last
writer didn't have when committing changes will be lost!" (**documented**, cited in
§1.6).

**Summary: no provider gives you a documented way to learn whether a write landed.
The universal answer is read it back.** If our `put` is going to be retried by a
workflow (and in Temporal it will be), the honest contract is *`put` is idempotent
only because it is a whole-file overwrite*, and we should say that rather than imply
transactionality.

---

# 7. What contradicts our current docs

Ordered by how much it would cost us to keep believing.

## 7.1 ADR-0012: "Snapshots are self-contained — deleting a parent leaves its children readable"

**Unsourced, and the one provider that documents its layering says the opposite of
the general claim.** E2B's snapshot docs contain no statement about parents, chains
or deletion (<https://docs.e2b.dev/sandbox/snapshots>); Modal states filesystem
snapshots are "calculated as the difference from your base image" and that "Deletion
is permanent and breaks dependent Sandboxes"
(<https://modal.com/docs/guide/sandbox-snapshots>). The ADR's conclusion — "so
keeping only the latest is safe" — is a provider-specific bet presented as a
property of snapshots. It may be true for E2B. It is not documented to be.

## 7.2 FILESYSTEM.md rule 4: "Access is enforced by the filesystem, not by instruction"

True on cloud (§5.1). **Documented to be false on self-hosted**, by the reference
itself:

> "Changes made through `bash`, or through a custom tool or MCP server you serve from
> the sandbox, are not blocked locally: they are never synced to the store, and the
> next remote change to that memory overwrites them. If you need the local copy itself
> to stay unchanged during the session, disable the `bash` tool for that agent and
> give it no custom tool that writes to the sandbox's filesystem"

> "Paths under `/mnt/memory/` outside the store directories are not scratch space
> there: the worker's file tools refuse to write to them, and anything a shell command
> writes there is never synced to a store."

— <https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes> and
<https://platform.claude.com/docs/en/managed-agents/memory> (**documented**)

So the reference ships both architectures: filesystem-enforced on cloud,
tool-enforced-and-bash-bypassable on self-hosted, with "turn off bash" as the
documented mitigation. `FILESYSTEM.md` asserts rule 4 as *the* reference behaviour
and separately dismisses a mediating tool because "an agent holding bash routes
around it in one line" — which is precisely what the reference's own self-hosted
worker does, knowingly, in writing. **Our worker is architecturally the self-hosted
one.** Rule 4 is an aspiration for us, not an inheritance.

## 7.3 FILESYSTEM.md: the conflict model

`FILESYSTEM.md` has "base = / remote changed / local changed → **conflict; the server
offers no merge**", and argues for surfacing a 409 to the agent mid-turn on the
grounds that this "is already the house style". The reference's worker does something
different and states it plainly:

> "Conflicts resolve in favor of the store. When the agent changes a memory file that
> also changed in the store since the session last synced it, the worker keeps the
> store's version at the next sync, overwrites the local file with it, and logs a
> warning; the `write` and `edit` tools themselves succeed and no error reaches the
> agent. If the agent's change still applies, it can re-read the file after the sync
> and make the change again."

— <https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes>
(**documented**)

Store wins, silently, agent not told. Our design may be better — but it is a
divergence, and `FILESYSTEM.md` presents it as alignment.

## 7.4 FILESYSTEM.md rule 1: "If it is not under `/mnt/`, it does not survive"

A `github_repository` resource's default mount path is **`/workspace/<repo-name>`**,
not `/mnt/...` — stated twice in the SDK
(`types/beta/beta_managed_agents_github_repository_resource_config.py:30` and
`..._resource_params.py:32`) (**documented**, in the SDK). The self-hosted worker's
own default `workdir` is `/workspace`
(<https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes>,
**documented**). So on the reference, a *mount* — a durable, re-establishable resource
— lives outside `/mnt/`, and rule 1's "legible from a path alone" is not true of the
system it is described as copying. (It remains a fine rule for *us*; it is the
attribution that is wrong. Also note `FILESYSTEM.md`'s proposed layout puts the
working directory at `/work` while the reference uses `/workspace` — a gratuitous
divergence given the file's own stated aim that "an agent prompt written for one
should work on the other".)

## 7.5 FILESYSTEM.md: "`rm`, returns a tombstone; versions retained"

Retention is bounded. "Versions are retained for 30 days after they are written;
however, the recent versions of a live memory are always kept regardless of age...
Past memory versions might be deleted after 30 days. To preserve memory history for
longer, export versions through the API." Also: "There is no dedicated restore
endpoint; to roll back, retrieve the version you want and write its `content` back".
— <https://platform.claude.com/docs/en/managed-agents/memory> (**documented**)

"Point-in-time recovery for everything the agent writes" is true for 30 days. If we
copy the version chain as our injection-recovery story (which `FILESYSTEM.md` argues
it is), we are copying a 30-day window and should say so.

## 7.6 FILESYSTEM.md: "the self-hosted worker's 15-second sync interval remains prose-only"

It is documented, with bounds we did not have: `memory_sync_interval` default 15s,
**minimum 5s**, and settable to `None`/`null`/`-1` to disable memory support
entirely. There is also a second option we have no analogue for:
`memory_sync_deletions` ∈ `"enabled"` (default) / `"log_only"` (logs what would be
deleted without deleting) / `"disabled"` (never deletes from store).
— <https://platform.claude.com/docs/en/managed-agents/self-hosted-sandboxes>
(**documented**)

That directly bears on `FILESYSTEM.md`'s sync table, which treats
"local gone → `DELETE` the memory" as the only possible row. The reference makes
deletion propagation a **policy**, and ships a dry-run mode for it — which is exactly
the safety valve for the "a fresh-but-incomplete copy without a base deletes the
store" failure the same section worries about.

## 7.7 FILESYSTEM.md: "push on every write" as the reference-aligned cadence

The reference's worker reconciles "after tool calls, **at most once per sync
interval** (15 seconds by default), and once more when the session ends"
(<https://platform.claude.com/docs/en/managed-agents/memory>, **documented**). Our
argument for per-tool-call push is sound on its own terms; it is rate-limited in the
reference, and "after each tool call" there means "after a tool call, if 15s have
passed".

## 7.8 `sandbox/__init__.py`: "The state of a sandbox is its filesystem. That is all it is."

Not true of the backend we run. E2B's `create_snapshot` captures "the same filesystem
**and state**" and the docs say a resumed sandbox restores "all the running
processes, loaded variables, data, etc."
(`e2b/sandbox_async/main.py:915`; <https://docs.e2b.dev/sandbox/persistence>)
(**documented**). So our handle currently carries a full memory image, and ADR-0010's
"A sandbox keeps its files, not its memory" describes a policy we are not
implementing — `close()` calls `create_snapshot()` with no `keep_memory` control, and
E2B has no `keep_memory` parameter on `create_snapshot` at all (only on `pause`)
(**observed**, `e2b/sandbox_async/main.py:866-930`).

Consequences we are exposed to today: a turn's processes and open file descriptors
are in the handle; snapshot time scales with RAM ("4 seconds per 1 GiB", §1.4) rather
than with the filesystem; and ADR-0012's "no cross-turn contamination — a process
left running, a shell variable, a poisoned PATH — none of it survives" **is false on
E2B**, because a snapshot-restored sandbox is documented to restore exactly those.
To get ADR-0010's stated semantics we would have to `pause(keep_memory=False)` and
carry the sandbox id, or ask E2B for a filesystem-only snapshot, which the SDK does
not offer.

## 7.9 ADR-0012 / FILESYSTEM.md: "how an E2B snapshot scales with contents is still unmeasured"

Still unmeasured — but now partly answered from the other side. Pause cost is
documented as a function of **RAM** (4s/GiB), not of disk, and a template carries
`disk_size_mb` as a configured property rather than a measured one
(`e2b/api/client/models/template.py:26`). Nothing documents snapshot cost as a
function of bytes or file count. (**observed**.)

---

# 8. Two observed bugs in `sandbox/local.py`, found while testing the copy path

Not asked for, but they are failures of the same contract and they are cheap to state.
Run here against `shutil.copytree` on APFS with our exact call shape:

```
copytree RAISED: Error [('ct/src/dangling', 'ct/dst/dangling',
                        "[Errno 2] No such file or directory: 'ct/src/dangling'")]
hardlink preserved: False   nlink: 1
mtime preserved: True
```

(**observed**, run 2026-09-30.)

1. **A dangling symlink anywhere in the instance destroys the turn.**
   `local.close()` calls `shutil.copytree(src, STATE / handle)` with default
   `symlinks=False` and no `try` (`sandbox/local.py:156`), so `copytree` tries to
   *dereference* every symlink and raises on a broken one. The exception escapes
   `close()`, which is documented to return `None` on failure rather than raise. One
   `ln -s /nope x` inside the sandbox and the turn's files are gone *and* the caller
   gets an exception instead of the `None` it is written to expect. `start()` has the
   same shape (`sandbox/local.py:126`).
2. **`symlinks=False` dereferences links out of the instance into the durable copy.**
   A symlink to a large file becomes a full copy (silently inflating the snapshot);
   a symlink to a path outside the instance copies that path's *contents* into
   `STATE`. Given that the whole point of the `srt` profile is that reads outside the
   instance are denied, a copy step that follows links out of it is the wrong default.
   `copytree(..., symlinks=True)` is the fix for both, and it also fixes mtime-only
   fidelity: hardlinks are silently expanded into independent files, so a `walk`
   returning sizes would report the same bytes twice.

---

# 9. Open questions no primary source answers

1. **Is an `fsync` needed for a write to survive a snapshot or a hard kill?** Nobody
   states it. Cloudflare's "Completed writes are included" is the closest and it does
   not define "completed". Modal's Volumes-v2 `sync` on the mountpoint is the only
   flush verb in existence, which implies the others buffer something — but implies
   is all it does.
2. **Are E2B snapshots self-contained?** Not documented. The template/build model in
   the SDK is *consistent with* layering and E2B's template builds are Dockerfile-based
   (i.e. layered), so the burden of proof sits on the "self-contained" side. Testable:
   snapshot A, create from A, snapshot that as B, delete A, try to create from B.
3. **What happens on snapshot corruption?** No provider says. Cloudflare has a
   `BackupRestoreError` class and that is the entire industry's written position.
4. **Can code inside an E2B sandbox reach `envd` and impersonate another `user=`?**
   Determines whether `user=` is a boundary or a convenience (§5.4). Testable from
   inside a sandbox in one `curl`.
5. **Which SIGTERM grace period governs a Cloudflare Sandbox** — the Containers
   platform's "up to 15 minutes" or the Sandbox doc's "shortly after"? The two pages
   disagree and neither cross-references the other.
6. **Does an Anthropic cloud sandbox survive an idle gap at all, and for how long?**
   The cloud sandbox reference is silent; `docs/REFERENCE.md` part four's 17h51m
   output-readability observation proves the *Files API* is durable, which is not the
   same claim. There is no documented pause, resume, snapshot, idle timeout or
   hibernation for a cloud sandbox.
7. **What happens when two memory stores derive the same `/mnt/memory/` slug?** The
   docs' answer is procedural — "The exact path is returned in the `mount_path` field
   on the session's memory-store resource; read it from there rather than constructing
   it yourself" — which tells you how to cope, not what the server does. Still open,
   as `docs/FILESYSTEM.md` says.
8. **Does Daytona preserve the filesystem across stop and archive, and where does an
   archived filesystem live?** The lifecycle page names the states; the page that
   would answer it 404'd for me. Unverified.
9. **Does a Cloudflare `mountBucket` mount give POSIX semantics?** It is s3fs over
   FUSE, so almost certainly not (no atomic rename, no partial write, eventual
   consistency), but the storage page makes **no consistency statement whatsoever**.
   The absence is notable given how candid the same docs are about disk.
10. **Is any of E2B's `EntryInfo.modified_time` reliable across a snapshot/restore?**
    Unstated. Matters directly if `walk` is to feed a `(size, mtime)` diff, since
    that is the only diff primitive anyone offers.

---

# 10. What I would take into the six-verb contract

Not a decision, a shortlist, each traceable to a section above.

- **`walk(instance, path, depth=1)`**, not a bare recursive walk. Three independent
  APIs use `(path, depth)` and ours would be the outlier without it (§3.2).
- **Return `(path, size, mtime)` and say in the docstring that a hash is deliberately
  ours to add.** Nobody returns one (§3.3), so a consumer will assume `(size, mtime)`
  is all there is unless told otherwise.
- **Drop `mode` from `put`, or accept that E2B needs a `chmod` through `execute`.**
  E2B's `write()` has no mode (§3.5). A parameter that works on two backends out of
  three is the kind of thing the four-verb contract was praised for not having.
- **Keep a `lifecycle` on the E2B start call regardless of the verb count.** The
  default is `kill`, and that is a live data-loss path today (§1.3).
- **Borrow "expires N days after creation *or last restore*"** for handles (§2.4). It
  retires the leak ADR-0010 names without a sweeper.
- **Put `instructions` on a mount, not in a prompt template** (§4.2). It is the one
  mount field the reference has that we do not, and it is what lets one store be
  reference material in one session and a scratchpad in another.
- **State that `put` is idempotent only because it is a whole-file overwrite** (§6.3).
  Nobody offers more, and implying more is worse than offering less.
