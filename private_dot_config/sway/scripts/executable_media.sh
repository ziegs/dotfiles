#!/usr/bin/env bash
# Reliable media control via playerctl/playerctld with non-blocking SwayOSD feedback.
# Avoids SwayOSD 0.3's built-in MPRIS backend conflicts with playerctld.

set -u

action="${1:-}"
case "$action" in
    play-pause|next|previous|stop)
        playerctl "$action" || exit 0
        ;;
    *)
        echo "Usage: $0 {play-pause|next|previous|stop}" >&2
        exit 1
        ;;
esac

if ! pgrep -x swayosd-server >/dev/null 2>&1; then
    exit 0
fi

(
    sleep 0.1
    status="$(playerctl status 2>/dev/null || true)"
    title="$(playerctl metadata --format '{{artist}} - {{title}}' 2>/dev/null | sed 's/^ - //; s/ - $//' || true)"

    case "$action" in
        play-pause)
            if [[ "$status" == "Playing" ]]; then
                icon="media-playback-start-symbolic"
                msg="${title:-Playing}"
            else
                icon="media-playback-pause-symbolic"
                msg="${title:-Paused}"
            fi
            ;;
        next)
            icon="media-skip-forward-symbolic"
            msg="${title:-Next Track}"
            ;;
        previous)
            icon="media-skip-backward-symbolic"
            msg="${title:-Previous Track}"
            ;;
        stop)
            icon="media-playback-stop-symbolic"
            msg="Stopped"
            ;;
    esac

    if [[ ${#msg} -gt 48 ]]; then
        msg="${msg:0:45}..."
    fi
    swayosd-client --custom-message "$msg" --custom-icon "$icon" >/dev/null 2>&1 || true
) &
