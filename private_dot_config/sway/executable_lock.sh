#!/usr/bin/env bash
# Lock session cleanly with Hyprlock (falls back to swaylock if unavailable).
# Safe to call from swayidle `before-sleep` and `Suspend` without blocking sleep.

set -u

playerctl -a pause 2>/dev/null || true

if command -v hyprlock >/dev/null 2>&1; then
    pgrep -x hyprlock >/dev/null 2>&1 && exit 0
    nohup hyprlock --immediate-render >/dev/null 2>&1 </dev/null &
    disown
    # Give ext-session-lock-v1 a moment to engage before suspend proceeds.
    sleep 0.5
else
    swaylock --indicator-idle-visible \
        --indicator-radius 100 \
        --daemonize \
        --indicator-thickness 7 \
        --line-uses-ring
fi
