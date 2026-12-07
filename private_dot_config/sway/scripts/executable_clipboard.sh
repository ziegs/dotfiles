#!/usr/bin/env bash
# Omarchy-style clipboard history picker powered by cliphist (text + images) & Rofi 2.0.
# Enter: copy selected entry   |   Alt+D: delete selected entry   |   Alt+Shift+D: wipe all

set -u

while true; do
    entries="$(cliphist list 2>/dev/null || true)"
    if [[ -z "$entries" ]]; then
        notify-send "Clipboard" "Clipboard history is empty"
        exit 0
    fi

    selection="$(printf '%s\n' "$entries" | rofi -dmenu -i \
        -p "Clipboard" \
        -display-columns 2 \
        -display-column-separator $'\t' \
        -mesg "Enter: copy  •  Alt+D: delete  •  Alt+Shift+D: wipe all" \
        -kb-custom-1 "Alt+d" \
        -kb-custom-2 "Alt+Shift+d" \
        -theme-str 'window { width: 760px; } listview { lines: 12; }')"
    rc=$?

    case "$rc" in
        0)
            [[ -n "$selection" ]] && printf '%s' "$selection" | cliphist decode | wl-copy
            exit 0
            ;;
        10)
            # Alt+D: delete single entry and keep picker open
            [[ -n "$selection" ]] && printf '%s' "$selection" | cliphist delete
            ;;
        11)
            # Alt+Shift+D: wipe history
            cliphist wipe
            notify-send "Clipboard" "Clipboard history cleared"
            exit 0
            ;;
        *)
            exit 0
            ;;
    esac
done
