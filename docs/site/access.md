# Access and limits

Anyone can read. Signing in lets you build. Everything you create is yours to change.

## Who can do what

| | signed out | signed in | the owner | the admin |
|---|---|---|---|---|
| Read public agents and sessions | ✓ | ✓ | ✓ | ✓ |
| Create agents, and sessions on your own agents | | ✓ | ✓ | ✓ |
| Start a session on a product, such as Builder | | ✓ | ✓ | ✓ |
| Change, archive or delete | | | ✓ | ✓ |
| Read private agents and their sessions | | | ✓ | ✓ |
| Manage people and API keys | | | | ✓ |

Writing to something that is not yours returns `403`. A private agent, and every session on it, returns `404` to everyone but its owner: the platform does not reveal that it exists.

> **Everything is public by default.** Sessions on a public agent, including their messages and files, can be read by anyone with the link. Set `"visibility": "private"` on the agent for work you do not want to share.

## Signing in

**Google.** Sign in on the home page. Any Google account with a verified address can sign in, and a new account starts with **$1 of model usage**. The browser holds a login cookie for 30 days, and signing out ends it on the server. The cookie is `HttpOnly` and `SameSite=Strict`, so it only works from the app itself.

**API keys.** For scripts, send a key as a bearer token:

```bash
curl $PLATFORM/v1/sessions -H "Authorization: Bearer plat_..."
```

Keys are **issued only by the admin**, one per named person, with a spending cap. The secret is shown once and only its hash is stored. There is no way to create or rotate your own key yet, so signing in with Google does not give you one.

## Limits

| limit | default | when you hit it |
|---|---|---|
| Model spend per account | $1 | The next model request is refused and the turn ends with `budget_reached`. |
| Running sessions at once | 2 | `429`. Wait for one to finish, or interrupt it. |
| New sessions per hour | 20 | `429`. |

Spend counts model usage across all your sessions, including deleted ones, so deleting a session does not refund it. Sandbox time is not charged against it.

Across all guests together there is also a platform-wide ceiling. A session's own [budget](concepts.md#budgets-and-cost) applies on top: whichever runs out first stops the turn.

## Errors

Errors are JSON with a human-readable message:

```json
{ "error": "you already have 2 running sessions (the limit is 2); wait for one to finish or interrupt it" }
```

| status | meaning |
|---|---|
| `400` | The request is malformed. The message says which field. |
| `401` | A write with no credential, or an unknown one. |
| `403` | It exists, and it is not yours. |
| `404` | It does not exist, or it is private. |
| `409` | The session is running (interrupt it first), or an agent `version` is stale. |
| `429` | A rate limit. See above. |
