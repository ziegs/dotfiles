#!/usr/bin/env bash
# Relaunch Waybar reliably after Sway outputs and Kanshi profiles settle.
# Coalesces rapid bursts (e.g., Sway startup + Kanshi profile switch) into one clean instance.

set -u

PID_MARKER="/tmp/sway-waybar-launch-${UID}.pid"
LOG_FILE="/tmp/waybar-${UID}.log"

echo "$$" > "$PID_MARKER"

# Wait briefly so Kanshi output transitions and dbus env export settle first.
sleep 0.5

# If a newer launch-waybar.sh started while we waited, let it handle startup.
if [[ "$(cat "$PID_MARKER" 2>/dev/null)" != "$$" ]]; then
    exit 0
fi

# Wait up to 3s for at least one active Sway output.
if command -v swaymsg >/dev/null 2>&1 && [[ -n "${SWAYSOCK:-}" ]]; then
    for _ in $(seq 1 15); do
        if swaymsg -t get_outputs 2>/dev/null | grep -q '"active": true'; then
            break
        fi
        sleep 0.2
    done
fi

# Re-check coalescing marker before restarting Waybar.
if [[ "$(cat "$PID_MARKER" 2>/dev/null)" != "$$" ]]; then
    exit 0
fi

# Stop any running or stuck Waybar instances cleanly.
pkill -x waybar 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -x waybar >/dev/null 2>&1 || break
    sleep 0.1
done
pkill -9 -x waybar 2>/dev/null || true

# Launch detached so callers (Sway exec_always / Kanshi) never block on Waybar's fds.
nohup waybar >"$LOG_FILE" 2>&1 </dev/null &
disown
