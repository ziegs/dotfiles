#!/usr/bin/env bash
# Waybar Do Not Disturb indicator (hidden unless active).

if makoctl mode 2>/dev/null | grep -qx 'do-not-disturb'; then
    echo '{"text": "󰂛", "tooltip": "Do Not Disturb active (click to disable)", "class": "active"}'
else
    echo '{"text": ""}'
fi
