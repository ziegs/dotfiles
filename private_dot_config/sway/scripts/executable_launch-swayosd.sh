#!/usr/bin/env bash
# Coalesced, race-free launcher for swayosd-server.
# Prevents concurrent restarts (e.g. sway reload + theme daemon sync) from
# colliding on D-Bus name `org.erikreider.swayosd-server`.

set -u

PID_MARKER="/tmp/sway-swayosd-launch-${UID}.pid"
LOG_FILE="/tmp/swayosd-${UID}.log"

echo "$$" > "$PID_MARKER"
sleep 0.4
[[ "$(cat "$PID_MARKER" 2>/dev/null)" != "$$" ]] && exit 0

pkill -x swayosd-server 2>/dev/null || true
for _ in $(seq 1 15); do
    pgrep -x swayosd-server >/dev/null 2>&1 || break
    sleep 0.1
done
pkill -9 -x swayosd-server 2>/dev/null || true
# Allow D-Bus to fully release org.erikreider.swayosd-server before relaunching.
sleep 0.2

[[ "$(cat "$PID_MARKER" 2>/dev/null)" != "$$" ]] && exit 0

nohup swayosd-server >"$LOG_FILE" 2>&1 </dev/null &
disown
