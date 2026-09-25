# No `environments` resource

Upstream, an environment is reusable sandbox configuration — packages,
networking, self-hosted versus cloud — and a session references one. We run a
single template, so the configuration has nothing to vary, and the resource
collapses into `sessions.sandbox_id`.

The *semantics* are unchanged and that is the point: a sandbox still belongs to
one session and is never shared. Recorded because the reference has this
resource and its absence looks like an omission rather than a decision.
Reversible — every session backfills to one default environment.
