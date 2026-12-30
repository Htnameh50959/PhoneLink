#!/usr/bin/env bash
# Deploys the relay Worker (relay-worker/worker.js) to the Cloudflare account
# wrangler is logged in to, and saves its address and a fresh token in
# ~/.local/share/phone-notify/remote.json. Free plan, no domain needed.
# Not logged in yet: opens Cloudflare's page in the browser, where you press Allow once.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
export WRANGLER_HIDE_BANNER=true WRANGLER_SEND_METRICS=false
WRANGLER="npx --yes wrangler@4.176.2"
cd "$DIR/relay-worker"
# One relay holds one computer, so each gets its own. A relay this computer already has stays in use.
NAME="$(/usr/bin/python3 - "$DIR/../desktop" <<'PY'
import hashlib, re, sys, uuid
sys.path.insert(0, sys.argv[1])
from remote_access import Store
known = re.match(r"https://(phonelink-relay[a-z0-9-]*)\.", Store().relay()[0] or "")
print(known.group(1) if known else "phonelink-relay-" + hashlib.sha256(f"phonelink {uuid.getnode()}".encode()).hexdigest()[:8])
PY
)"
if [ -z "${CLOUDFLARE_API_TOKEN:-}" ] && $WRANGLER whoami 2>&1 | grep -qi 'not authenticated'; then
    echo "Cloudflare's page opens in your browser: log in (or make a free account) and press Allow."
    $WRANGLER login || { echo "The Cloudflare login wasn't finished" >&2; exit 1; }
fi
OUT="$($WRANGLER deploy --name "$NAME" 2>&1)" || { echo "$OUT" >&2; exit 1; }
URL="$(grep -oE "https://$NAME\.[a-z0-9-]+\.workers\.dev" <<<"$OUT" | head -1)"
[ -n "$URL" ] || { echo "$OUT" >&2; echo "No workers.dev address in the output above" >&2; exit 1; }
# The token goes from Python to wrangler through a pipe: never printed or in a command line.
/usr/bin/python3 - "$DIR/../desktop" "$URL" <<'PY' | $WRANGLER secret put PC_TOKEN --name "$NAME" >/dev/null
import secrets, sys
sys.path.insert(0, sys.argv[1])
from remote_access import Store
token = secrets.token_hex(32)
Store().set_relay(sys.argv[2], token)
print(token, end="")
PY
echo "Relay address: $URL"
