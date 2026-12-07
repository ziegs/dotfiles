#!/usr/bin/env bash
# Restart autotiling.py cleanly without leaving duplicate instances.

set -u

pkill -f '[s]way/scripts/autotiling.py' 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -f '[s]way/scripts/autotiling.py' >/dev/null 2>&1 || break
    sleep 0.1
done

exec python3 "${HOME}/.config/sway/scripts/autotiling.py"
