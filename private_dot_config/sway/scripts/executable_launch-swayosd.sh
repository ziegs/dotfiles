#!/usr/bin/env bash
# Restart swayosd-server cleanly without leaving duplicate instances.

set -u

pkill -x swayosd-server 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -x swayosd-server >/dev/null 2>&1 || break
    sleep 0.1
done

nohup swayosd-server >"/tmp/swayosd-${UID}.log" 2>&1 </dev/null &
disown
