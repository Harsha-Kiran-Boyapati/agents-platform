#!/usr/bin/env bash
# Issue an invite key. The secret is shown once; it cannot be recovered.
#
#   PLATFORM_API_TOKEN=<admin token> deploy/invite.sh alice          # default cap
#   PLATFORM_API_TOKEN=<admin token> deploy/invite.sh alice 250      # 250 cents = $2.50
set -euo pipefail

: "${PLATFORM_API_TOKEN:?set PLATFORM_API_TOKEN to the admin token}"
BASE="${PLATFORM_URL:-https://agents.harshakiran.com}"
LABEL="${1:?usage: invite.sh <label> [cap_cents]}"
CAP="${2:-}"

BODY=$(LABEL="$LABEL" CAP="$CAP" python3 - <<'PY'
import json, os
b = {"label": os.environ["LABEL"]}
if os.environ["CAP"]:
    b["spend_cap_cents"] = int(os.environ["CAP"])
print(json.dumps(b))
PY
)

curl -fsS -X POST "$BASE/v1/keys" \
  -H "authorization: Bearer $PLATFORM_API_TOKEN" -H 'content-type: application/json' \
  -d "$BODY" | python3 -c '
import json, sys
k = json.load(sys.stdin)
print()
print("key for", k["label"], "(cap", k["spend_cap_cents"], "cents, id", k["id"] + ")")
print()
print("  " + k["key"])
print()
print("Send it privately. It is shown once. They paste it into the token box at the site.")'
