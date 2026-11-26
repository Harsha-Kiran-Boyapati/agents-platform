#!/usr/bin/env bash
# Ship the committed code to the server and restart it. Run from the repo root.
#
#   deploy/deploy.sh                       # defaults below
#   DEPLOY_HOST=root@1.2.3.4 deploy/deploy.sh
#
# Ships what is COMMITTED (git archive), not the working tree, so what runs on the
# server is something you can name. The server's .env is untouched: it is not in
# git, and holds the secrets.
set -euo pipefail

HOST="${DEPLOY_HOST:-root@129.121.169.86}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/id_ed25519_hermes}"
DIR="${DEPLOY_DIR:-/opt/agents-platform}"
SSH=(ssh -i "$KEY" -o BatchMode=yes -o ConnectTimeout=10)

if [ -n "$(git status --porcelain)" ]; then
  echo "note: uncommitted changes are NOT deployed; committing is what makes them real" >&2
fi
echo "shipping $(git rev-parse --short HEAD) to $HOST"
git archive --format=tar HEAD | "${SSH[@]}" "$HOST" "tar -x -C $DIR"
"${SSH[@]}" "$HOST" "cd $DIR && docker compose --profile prod up -d --build 2>&1 | tail -6"

echo "waiting for the API..."
for _ in $(seq 1 30); do
  code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "https://${DEPLOY_DOMAIN:-agents.harshakiran.com}/v1/agents" || true)
  [ "$code" = 401 ] || [ "$code" = 200 ] && { echo "up (HTTP $code without a token means it is guarded)"; exit 0; }
  sleep 4
done
echo "did not come back within two minutes; check: ssh $HOST 'cd $DIR && docker compose --profile prod ps'" >&2
exit 1
