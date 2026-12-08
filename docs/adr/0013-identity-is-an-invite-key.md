---
status: accepted — amended 2026-12-08: reads are public; only writes are owned
---

# Identity is an invite key, and ownership is enforced by path

Letting other people try the platform needed one thing it deliberately did not
have: knowing who is calling. `api/auth.py` said so -- one shared token, "not
users, not scopes, not per-consumer keys." That was right for one person and is
wrong for several, because a shared token means a shared identity: everyone sees
everyone's conversations, one forwarded token reaches everyone, and revoking one
person means rotating the credential for all.

So each invited person holds a **key**. The configured token stays as the admin:
the old credential, unchanged, seeing everything. What a key creates belongs to
it, and what it spends counts against a cap.

## Ownership is checked in one place

Seventeen routes take or list resources. Checking ownership inside each handler
means seventeen chances to forget, and a route added next month is the one that
leaks. So the middleware enforces it by path -- anything under `/v1/agents/{id}`
or `/v1/sessions/{id}` -- before the handler runs, and the list and create
handlers filter and stamp by owner. `tests/test_ownership.py` walks the real route
table and sends every id route a stranger's request, so a new route is covered
without anyone remembering, and a test fails if one is added that it cannot
classify.

A resource that is not yours is a **404, not a 403**. A 403 confirms it exists.

## The cap is checked where the money goes out

A per-session budget alone is not a limit on a person: they open another
session, or omit the field. The cap is enforced in `call_model`, immediately
before a model request, from the log, summed across everything the key owns. It is
a different thing from a session budget and does not replace it -- a session can
still be given a smaller one.

It is summed from the exact cost each request reported, not from the rounded cents
shown on a session, which would charge a $0.00004 call a full cent. And it
survives deletion: deleting a session deletes the events the sum is read from, so
a session's spend is folded into the key's running total first. Without that, the
cap could be reset by deleting what you spent.

The cap, the running-session limit and the per-hour limit are all
configuration -- `PLATFORM_DEFAULT_CAP_CENTS`, `PLATFORM_MAX_RUNNING`,
`PLATFORM_MAX_SESSIONS_PER_HOUR` -- and the cap can be set per key at creation
and changed afterwards.

## Consequences

**Only model spend counts.** The cap protects the OpenRouter account. Sandbox time
is billed by E2B per second and is bounded by the running-session limit and the
timeout, but is not metered against the cap.

**The cap can be overshot by what is in flight.** It is checked before a request,
so two simultaneous requests can both pass and the total finish marginally over.
The same is true of session budgets and is accepted for the same reason.

**Existing data is the admin's.** Every row that predates keys gets
`owner = 'admin'` from the column default, so nothing disappears from the admin's
view and nobody else can see any of it.

**This is not a login system.** There is no signup, no recovery, no identity beyond
a label the admin typed. Signing in with Google or similar would replace how a key
is *issued*; the ownership, cap and limits above would carry over unchanged. That
is the point of building them first. ADR-0014 does that, and adds a ceiling over all
guests so that an easier way in is not an unlimited one.

**A key is a bearer credential.** Only its SHA-256 is stored, so a database dump
holds nothing usable, and it is shown once. A fast hash is deliberate: the secret
is 256 bits of randomness, so there is nothing for a slow one to defend against,
and the lookup is on every request.
