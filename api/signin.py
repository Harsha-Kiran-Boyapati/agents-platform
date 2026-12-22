"""Sign in with Google (ADR-0014).

Google proves WHO someone is. It does not decide whether they may use this: the
admin's invite does. So the flow is, in order:

    the browser gets an ID token from Google (a signed JWT, from the Sign-in button)
    -> we have Google's library check it: signature, expiry, issuer, and that it was
       minted for THIS app (audience = our client id)
    -> the address must be one Google has verified
    -> the address must be on the admin's list (an api_keys row with that email)
    -> only then do we mint a login of our own, and the browser holds that, in a
       cookie scripts cannot read

Google's token is never the credential. It is a one-time proof, exchanged here for
ours, so revoking a person on our side ends their access even though Google would
still vouch for them.

These routes are outside /v1 because they are what you use before you have a
credential. They are not guarded; they are the guard.
"""
import os

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from store import keys

from ._json import J
from . import auth
from .auth import COOKIE

MAX_AGE = keys.LOGIN_DAYS * 86400


def client_id() -> str | None:
    """`GOOGLE_CLIENT_ID`. Unset means Google sign-in does not exist, which is the
    normal local case and the deployed one until it is configured. Public by design:
    the browser needs it to show the button."""
    return (os.environ.get("GOOGLE_CLIENT_ID") or "").strip() or None


def _verify(credential: str, audience: str) -> dict:
    """The claims in a Google ID token, or ValueError if it is not one Google issued
    for `audience`. The one seam to Google: tests replace it, because the real thing
    needs the network and a live token."""
    from google.auth.transport import requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(credential, requests.Request(), audience)


def _https(request: Request) -> bool:
    # Caddy ends TLS, so the app itself sees http; it says what the browser used
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def config(request: Request):
    return J({"google_client_id": client_id()})


async def google(request: Request):
    audience = client_id()
    if audience is None:
        return J({"error": "google sign-in is not configured"}, status_code=404)
    try:
        credential = (await request.json()).get("credential")
    except Exception:
        credential = None
    if not isinstance(credential, str) or not credential:
        return J({"error": "credential is required"}, status_code=400)

    try:
        claims = await run_in_threadpool(_verify, credential, audience)
    except ValueError:
        return J({"error": "google did not accept that sign-in"}, status_code=401)
    except Exception:
        # keys unreachable, transport failure: not the caller's fault, and not a 401
        return J({"error": "could not reach google to check that sign-in"}, status_code=502)

    email = (claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") is not True:
        return J({"error": "google has not verified that email address"}, status_code=401)

    if email in keys.admin_emails():
        # the admin, and ahead of any invite for the same address: no cap to be held to
        response = J({"label": "Admin", "email": email, "admin": True})
        response.set_cookie(COOKIE, keys.login(admin_email=email), max_age=MAX_AGE, path="/",
                            httponly=True, samesite="strict", secure=_https(request))
        return response

    person = keys.by_email(email)
    if person is None and keys.open_signin() and not keys.ever_invited(email):
        # open sign-in: the address is the invite, and the default cap ($1) is the credit
        row, _ = keys.create(email, email=email)
        person = keys.by_email(row["email"])
    if person is None:
        # a real Google account that nobody invited. The address is echoed so the page
        # can say which one signed in, and so they know what to ask to have invited
        return J({"error": "not_invited", "email": email}, status_code=403)

    response = J({"label": person["label"], "email": email, "admin": False})
    response.set_cookie(COOKIE, keys.login(person["id"]), max_age=MAX_AGE, path="/",
                        httponly=True, samesite="strict", secure=_https(request))
    return response


def products(request: Request):
    """The products on this platform, for the home screen before anyone signs in:
    agents the admin registered with `metadata.product`, then the apps in apps/apps.json
    that run as their own services (api/apps.py). Only what a card shows --
    never the prompt or the model."""
    from store import agents
    from . import apps
    return J({"data": apps.merge(agents.products(), apps.listed())})


def me(request: Request):
    """Whether the caller is the admin, so the page knows which screens to show. The
    server decides what they may do either way; this is only for what to draw."""
    who = auth.principal(request)
    return J({"admin": who.admin, "id": who.id})


def logout(request: Request):
    """End this login on the server, not just in the browser, and clear the cookie
    -- whichever kind it was, a login or the older pasted token."""
    held = request.cookies.get(COOKIE, "")
    if held.startswith(keys.LOGIN_PREFIX):
        keys.logout(held)
    response = J({"ok": True})
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return response
