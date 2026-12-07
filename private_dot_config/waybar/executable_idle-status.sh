#!/usr/bin/env bash
# Waybar Caffeine / Idle Lock indicator (hidden unless swayidle is paused).

if ! pgrep -x swayidle >/dev/null 2>&1; then
    echo '{"text": "󰅶", "tooltip": "Idle lock paused (click to re-enable)", "class": "active"}'
else
    echo '{"text": ""}'
fi
