# The gate is a derived worklist

A tool call whose policy is `always_ask` is emitted with
`evaluated_permission: "ask"`, the turn ends with
`stop_reason: {"type": "requires_action", "event_ids": [...]}`, and a
`user.tool_confirmation` answering an id resumes it. Answering fewer than all the
ids pauses again on the remainder.

**There is no worklist table, and that is the decision.** What is still awaiting a
human is computed from the log on every read: gated `agent.tool_use` events with
neither an `agent.tool_result` nor a `user.tool_confirmation` naming them. A
column would be a second source of truth for something the events already
answer, and it would fall out of step the first time a confirmation arrived while
a turn was closing — which is precisely the window this feature lives in.

The cost is a read per check rather than a lookup. It is bounded by
`read_for_model`'s slice and by the fact that a session with hundreds of
simultaneously pending confirmations is not a situation worth optimising for.

## Consequences

**Enforcement is at the tool, not only at the decision.** `run_tool` re-reads the
permission and the confirmation before executing, and raises if a gated call
reaches it unanswered. Deciding upstream and trusting the scheduler would mean a
routing bug executes `rm -rf` — and the side effect is the whole thing being
prevented.

**A mixed batch runs its allowed half.** When one call of several needs asking,
the others run. They were allowed, and holding them hostage to a sibling adds
nothing but latency.

**A denial is an answer.** Both a policy `always_deny` and a user's `deny` emit an
`agent.tool_result` with `is_error` and the reason — the user's own
`deny_message` when there is one. Silence would leave the message array invalid,
and the agent needs to read the refusal in order to choose something else.

**`close_dangling` skips held calls.** It runs before `apply_input`, so on the
resuming turn it would otherwise answer the human's question on their behalf with
"interrupted: worker restarted" before their confirmation had been applied. A
call held at the gate has no result because nobody has answered it — that is a
pause, not a dangling call. This was a live bug, caught by the resumption tests.

**An unknown policy is refused at the API and treated as `auto` in the gate.**
Asymmetric on purpose: a bad row must not wedge a session, but a caller who
believes they gated a tool must not be wrong about it.
