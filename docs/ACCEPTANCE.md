# What "done" means

There was no goal, so "sacrifice scope for end-to-end" had nothing to aim at.
This is the aim: **one scenario, eight steps.** When a single run passes all
eight, the platform works end to end. Until then, every failing step is a task
in `TASKS.md` and nothing else is.

Written 2026-09-25, replacing the P1–P7 phase model, which had been overtaken:
the two largest things built this week (Temporal, cost) were in no phase, while
two phases that were "next" for three days stayed unbuilt.

## The scenario

| # | step | proves | status |
|---|---|---|---|
| 1 | `POST /v1/agents`, then `POST /v1/sessions` with an initial message | the resource model | ✅ |
| 2 | the agent completes a task needing **several** tool calls — write fizzbuzz, run it, fix the error | the loop, tool pairing | ✅ |
| 3 | **interrupt mid-run and redirect**; the new instruction takes effect and the old one stops | steerability | ✅ |
| 4 | force a **compaction**; the agent still knows the original task | context reduction | ✅ |
| 5 | **kill the worker mid-tool-call**; the session completes and the command ran **once** | durability | ✅ |
| 6 | the **UI transcript** reads correctly, in order, interruption visible | the read path | ✅ |
| 7 | **cost** is non-zero and every charge carries a provider `generation_id` | billing is honest | ✅ |
| 8 | a **budget ceiling** stops a runaway before it spends past it | the ceiling | ✅ |

## Why these eight and not others

Each step is there because something in the architecture claims it. Step 5 is
the whole case for event sourcing — if recovery does not work, the log being
the only state bought nothing. Step 3 is why the harness exposes `step()` and
not `run()`. Step 7 is why cost is recorded at emit time instead of computed
on read. Step 8 is the only one that can lose you money while passing every
other step.

Steps deliberately **not** included:

- **Conformance percentage** against Claude Managed Agents. It measures
  fidelity, not function. Conformance lives in `REFERENCE.md` and is a
  separate question from whether the thing works.
- **A second consumer running on it.** The honest proof that this is a
  platform, and the port of `05-project` was explicitly dropped. Revisit after
  the eight pass.

## How it is checked

Two variants, split on **speed and repeatability** rather than cost:

- **Stubbed** — steps 1–6 and 8 are logic, so they run in `pytest` on every
  run with a canned model. Fast and deterministic.
- **Live** — step 7 cannot be stubbed: the point is that the *provider's* own
  number and `generation_id` reconcile. Marked `@pytest.mark.live`, skipped
  without a key, run deliberately.

`pytest -m live` runs the live variant. As of 2026-09-25 **all eight steps
pass** — the stubbed seven on every run, and step 7 against OpenRouter's own
ledger, where a real request's cost reconciled to `6.68e-05` on both sides.

Their ledger is eventually consistent, six to ten seconds behind the response,
so the live check polls rather than sleeping. A fixed wait against an eventually
consistent ledger is flaky by construction.
