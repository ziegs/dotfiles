#!/usr/bin/env bash
# Self-healing wrapper for volume & brightness keys.
# Uses SwayOSD normally; if swayosd-server ever drops its D-Bus name (e.g. after
# suspend/resume), falls back immediately to wpctl/brightnessctl and restarts SwayOSD.

set -u

heal_swayosd() {
    local launcher="${HOME}/.config/sway/scripts/launch-swayosd.sh"
    if [[ -n "${SWAYSOCK:-}" ]]; then
        swaymsg exec "$launcher" >/dev/null 2>&1 &
    else
        "$launcher" >/dev/null 2>&1 &
    fi
}

case "${1:-}" in
    volume-up)
        swayosd-client --output-volume raise >/dev/null 2>&1 && exit 0
        wpctl set-mute @DEFAULT_AUDIO_SINK@ 0
        wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ 5%+
        heal_swayosd
        ;;
    volume-down)
        swayosd-client --output-volume lower >/dev/null 2>&1 && exit 0
        wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-
        heal_swayosd
        ;;
    volume-mute)
        swayosd-client --output-volume mute-toggle >/dev/null 2>&1 && exit 0
        wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle
        heal_swayosd
        ;;
    mic-mute)
        swayosd-client --input-volume mute-toggle >/dev/null 2>&1 && exit 0
        wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle
        heal_swayosd
        ;;
    brightness-up)
        swayosd-client --brightness raise >/dev/null 2>&1 && exit 0
        brightnessctl set 5%+ >/dev/null
        heal_swayosd
        ;;
    brightness-down)
        swayosd-client --brightness lower >/dev/null 2>&1 && exit 0
        brightnessctl set 5%- >/dev/null
        heal_swayosd
        ;;
    *)
        echo "Usage: $0 {volume-up|volume-down|volume-mute|mic-mute|brightness-up|brightness-down}" >&2
        exit 1
        ;;
esac
