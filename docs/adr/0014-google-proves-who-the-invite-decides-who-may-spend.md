---
status: accepted — amended 2026-12-08: open sign-in gives any verified address the default cap
---

# Google proves who someone is; the invite decides who may spend

ADR-0013 ended with a promise: signing in with Google "would replace how a key is
*issued*; the ownership, cap and limits would carry over unchanged." This is that,
and the one thing it must not do is quietly remove the limit.

## Why not simply let anyone sign in

Today each person's cap is a dollar and a person costs the admin one command. If any
Google account could sign in and receive a dollar, the cap would stop limiting
anything: Google accounts are free, so a hundred of them is a hundred dollars of the
provider account. A cap bounds one person; an open sign-in makes the number of people
unbounded. So Google here answers *who*, and nothing more.

## The decision

- **The admin invites an email address.** `POST /v1/keys {email}` makes a key for
  that address, with its own cap, and no secret: Google is how that person gets in.
  The same table holds both kinds of person, so ownership, caps and limits are
  untouched -- a person signed in with Google owns what they create exactly as a key
  does.
- **Google's token is a one-time proof, never the credential.** The browser gets an ID
  token from Google; the server has Google's library check its signature, expiry,
  issuer and **audience** (that it was minted for this app, not another), requires the
  address to be one Google has verified, and requires it to be on the list. Only then
  does it mint a login of its own and set it in a cookie scripts cannot read
  (`HttpOnly`, `SameSite=Strict`, `Secure` behind HTTPS). After that Google is not
  consulted, so revoking a person ends every device they are signed in on at once,
  even though Google would still vouch for them.
- **A ceiling over all guests together**, `PLATFORM_TOTAL_CAP_CENTS` ($10 in compose).
  The per-person cap is unchanged. The ceiling is what makes the worst case a known
  number however many people are invited, and it is checked in `call_model` beside the
  per-person cap, so no route around one is a route around the other. It never applies
  to the admin.

- **The admin signs in with Google as well.** `PLATFORM_ADMIN_EMAILS` lists the
  addresses that are the admin: no cap, no ceiling, every route. The login page then
  has no token box at all, and the **People** screen is how the admin invites, sets
  caps and revokes -- so nothing about running the platform needs a pasted secret. The
  token stays for scripts, which cannot use a browser.

## Consequences

**An admin login is only as good as the list, and the list is read every time.** The
address is checked against the setting on each request, not remembered from sign-in, so
removing someone and restarting ends their access immediately -- there is no login left
to hunt down. The cost is that the setting is a security boundary kept in an
environment file: a typo there can make a stranger the admin, which is why the matching
is exact, trimmed and case-folded, and blank entries match nothing.

**Emails are stored.** Personal data, in the database and its dumps. It is the address
the admin typed, and it is the only thing about a person that Google adds.

**Matching is by email, not by Google's stable account id.** That is simpler, and for
an invite list the admin typed by hand it is the same address the admin was thinking
of. It would matter for a Workspace domain that reassigns addresses between people; if
this ever lists a domain rather than individuals, match on the account id instead.

**The ceiling is shared, so one guest can use it up for the rest.** That is the point
of a ceiling and also its cost; the per-person cap limits how fast any one person can
do it.

**Logins last 30 days and do not slide.** There is no refresh: after thirty days the
person signs in again, which for Google is one click. A pasted token still works as
before, and is still admin-or-key.

**Signing in is a network call to Google's keys,** cached by the library. If Google is
unreachable the answer is a 502, not a 401, so a person is not told their account is
wrong when ours is.

**No limit on failed attempts.** A forged token costs a signature check and is
rejected; it cannot reach the list or mint anything. Rate-limiting `/auth/google` is
worth doing if the URL gets attention it should not.

**The Google client id is public** (the page needs it to draw the button) and is not a
secret. What would be a secret, a client *secret*, is never used: this flow only
verifies tokens and never calls Google on anyone's behalf.
