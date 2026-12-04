#!/bin/sh
# Serialises xcodebuild / simulator / device work across parallel agents on this Mac (one at a time, all games).
# Usage: ../_tools/ios/xcb.sh xcodebuild -project ... build
#        ../_tools/ios/xcb.sh sh -c 'xcrun simctl boot X && ... && xcrun simctl shutdown X'
# Lock = atomic mkdir of $XCB_LOCK (default /tmp/games_xcb.lock, shared by every game). Stale locks (owner pid gone)
# are cleared. XCB_WAIT_LOG=1 prints who holds the lock while waiting. Exit status = the wrapped command's.
# From Go Commando/tools/ios/xcb.sh (lock was /tmp/gocommando_xcb.lock, so only Go Commando agents serialised).
LOCK=${XCB_LOCK:-/tmp/games_xcb.lock}
[ $# -gt 0 ] || { echo "usage: xcb.sh COMMAND [ARGS...]" >&2; exit 2; }
while ! mkdir "$LOCK" 2>/dev/null; do
  owner=$(cat "$LOCK/pid" 2>/dev/null)
  if [ -n "$owner" ] && ! kill -0 "$owner" 2>/dev/null; then rm -rf "$LOCK"; continue; fi
  [ -n "$XCB_WAIT_LOG" ] && echo "xcb: waiting for pid $owner: $(cat "$LOCK/cmd" 2>/dev/null | cut -c1-120)" >&2
  sleep 5
done
echo $$ > "$LOCK/pid"
echo "$*" > "$LOCK/cmd"
trap 'rm -rf "$LOCK"' EXIT INT TERM
"$@"
