#!/usr/bin/env bash
# Solar-aware Night Light manager using wlsunset and ~/.config/theme/config.toml.
# Usage: nightlight.sh [auto|toggle|on|off|status]

set -u

THEME_SCRIPT="${HOME}/.config/theme/apply-theme.py"
THEME_CFG="${HOME}/.config/theme/config.toml"
STATE_FILE="/tmp/sway-nightlight-${UID}.mode"

read_solar_cfg() {
    python3 - "$THEME_CFG" <<'PY'
import sys, tomllib
from pathlib import Path
p = Path(sys.argv[1])
cfg = {"latitude": 40.71, "longitude": -74.01, "temp_day": 6500, "temp_night": 4000}
if p.exists():
    with p.open("rb") as f:
        cfg.update(tomllib.load(f))
print(cfg["latitude"], cfg["longitude"], cfg["temp_day"], cfg["temp_night"])
PY
}

is_daytime_now() {
    python3 "$THEME_SCRIPT" status 2>/dev/null | grep -q 'Phase:    day'
}

notify_osd() {
    local msg="$1"
    local icon="$2"
    if pgrep -x swayosd-server >/dev/null 2>&1; then
        swayosd-client --custom-message "$msg" --custom-icon "$icon" >/dev/null 2>&1 || true
    else
        notify-send "Night Light" "$msg"
    fi
}

stop_wlsunset() {
    pkill -x wlsunset 2>/dev/null || true
    for _ in $(seq 1 10); do
        pgrep -x wlsunset >/dev/null 2>&1 || break
        sleep 0.1
    done
}

start_auto() {
    local quiet="${1:-0}"
    read -r lat lon t_day t_night <<<"$(read_solar_cfg)"
    stop_wlsunset
    echo "auto" > "$STATE_FILE"
    nohup wlsunset -l "$lat" -L "$lon" -t "$t_night" -T "$t_day" >/dev/null 2>&1 </dev/null &
    disown
    [[ "$quiet" == "0" ]] && notify_osd "Night Light Auto (Solar)" "weather-clear-night-symbolic"
}

start_forced_on() {
    read -r _ _ _ t_night <<<"$(read_solar_cfg)"
    stop_wlsunset
    echo "on" > "$STATE_FILE"
    nohup wlsunset -t "$t_night" -T "$((t_night + 1))" >/dev/null 2>&1 </dev/null &
    disown
    notify_osd "Night Light On (${t_night}K)" "weather-clear-night-symbolic"
}

turn_off() {
    stop_wlsunset
    echo "off" > "$STATE_FILE"
    notify_osd "Night Light Off" "weather-clear-symbolic"
}

current_status() {
    if ! pgrep -x wlsunset >/dev/null 2>&1; then
        echo "OFF"
        return
    fi
    case "$(cat "$STATE_FILE" 2>/dev/null || echo auto)" in
        on)   echo "ON" ;;
        *)    echo "AUTO" ;;
    esac
}

case "${1:-toggle}" in
    auto)
        start_auto "${2:-0}"
        ;;
    on)
        start_forced_on
        ;;
    off)
        turn_off
        ;;
    toggle)
        st="$(current_status)"
        case "$st" in
            ON)
                start_auto 0
                ;;
            AUTO)
                if is_daytime_now; then
                    start_forced_on
                else
                    turn_off
                fi
                ;;
            OFF)
                if is_daytime_now; then
                    start_forced_on
                else
                    start_auto 0
                fi
                ;;
        esac
        ;;
    status)
        current_status
        ;;
    *)
        echo "Usage: $0 [auto|toggle|on|off|status]" >&2
        exit 1
        ;;
esac
