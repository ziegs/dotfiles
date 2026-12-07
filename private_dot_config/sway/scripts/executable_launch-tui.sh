#!/usr/bin/env bash
# Omarchy-style floating TUI popup launcher for Alacritty + Sway.
# Usage: launch-tui.sh [--tiled] [--class CLASS] [--title TITLE] <command...>

set -euo pipefail

app_class="floating-tui"
title=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --tiled)
            app_class="Alacritty"
            shift
            ;;
        --class)
            app_class="$2"
            shift 2
            ;;
        --title)
            title="$2"
            shift 2
            ;;
        --)
            shift
            break
            ;;
        *)
            break
            ;;
    esac
done

if [[ $# -eq 0 ]]; then
    echo "Usage: $0 [--tiled] [--class CLASS] [--title TITLE] <command...>" >&2
    exit 1
fi

if [[ -z "$title" ]]; then
    title="$(basename "$1")"
fi

exec alacritty --class "$app_class" --title "$title" -e "$@"
