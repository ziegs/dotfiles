#!/usr/bin/env bash
# Toggle Wayland screen recording with wf-recorder and update the Waybar indicator.

set -euo pipefail

PID_FILE="/tmp/sway-screenrecord-${UID}.file"

if pgrep -x wf-recorder >/dev/null 2>&1; then
    pkill -INT -x wf-recorder || true
    for _ in $(seq 1 20); do
        pgrep -x wf-recorder >/dev/null 2>&1 || break
        sleep 0.1
    done
    pkill -RTMIN+8 waybar 2>/dev/null || true
    saved="$(cat "$PID_FILE" 2>/dev/null || true)"
    rm -f "$PID_FILE"
    notify-send -a screenrecord "Screen Recording Stopped" "${saved:-Saved recording}"
    exit 0
fi

geometry="$(slurp)" || exit 0
out_dir="${HOME}/Videos/Recordings"
mkdir -p "$out_dir"
out_file="${out_dir}/recording-$(date +%Y%m%d-%H%M%S).mp4"
echo "$out_file" > "$PID_FILE"

wf-recorder -g "$geometry" -f "$out_file" >/dev/null 2>&1 &
disown
sleep 0.2
pkill -RTMIN+8 waybar 2>/dev/null || true
notify-send -a screenrecord "Screen Recording Started" "Press Alt+Print or click the bar indicator to stop"
