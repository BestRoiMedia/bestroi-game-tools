#!/bin/sh
# Lists the key NAMES in Games/api.env and whether each is set. Never prints values.
f="$(cd "$(dirname "$0")/.." && pwd)/api.env"
[ -f "$f" ] || { echo "no api.env at $f"; exit 1; }
grep -E '^[A-Z_][A-Z0-9_]*=' "$f" | while IFS='=' read -r k v; do
  if [ -n "$v" ]; then echo "$k  (set, ${#v} chars)"; else echo "$k  (EMPTY)"; fi
done
for x in "$(dirname "$f")"/AuthKey_*.p8 "$(dirname "$f")"/play-service-account.json; do [ -f "$x" ] && echo "file: $(basename "$x")"; done
