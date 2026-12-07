#!/usr/bin/env bash
# Restart kanshi cleanly without leaving duplicate instances.

set -u

pkill -x kanshi 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -x kanshi >/dev/null 2>&1 || break
    sleep 0.1
done

exec kanshi
