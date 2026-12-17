#!/usr/bin/env bash
# Lock session cleanly with Hyprlock (falls back to Rosé Pine-themed swaylock if Hyprlock fails).
# Safe to call from hypridle `before_sleep_cmd` and `Suspend` without blocking sleep.

set -u

LOG_FILE="/tmp/hyprlock-${UID}.log"

playerctl -a pause 2>/dev/null || true

if command -v hyprlock >/dev/null 2>&1; then
    pgrep -x hyprlock >/dev/null 2>&1 && exit 0
    nohup hyprlock --immediate-render >"$LOG_FILE" 2>&1 </dev/null &
    disown
    # Give ext-session-lock-v1 a moment to engage and verify hyprlock stayed up.
    sleep 0.5
    if pgrep -x hyprlock >/dev/null 2>&1; then
        exit 0
    fi
fi

# Fallback to swaylock (styled via ~/.config/swaylock/config)
pgrep -x swaylock >/dev/null 2>&1 && exit 0
exec swaylock --daemonize
