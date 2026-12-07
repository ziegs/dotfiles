#!/usr/bin/env bash
# Restart the solar theme autoswitching daemon cleanly without leaving duplicates.

set -u

pkill -f '[t]heme/apply-theme.py daemon' 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -f '[t]heme/apply-theme.py daemon' >/dev/null 2>&1 || break
    sleep 0.1
done

exec python3 "${HOME}/.config/theme/apply-theme.py" daemon
