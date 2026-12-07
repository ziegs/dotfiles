#!/usr/bin/env bash
# Restart sworkstyle cleanly with deduplicated workspace icons.

set -u

pkill -x sworkstyle 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -x sworkstyle >/dev/null 2>&1 || break
    sleep 0.1
done

exec sworkstyle -d
