#!/usr/bin/env bash
# Restart sworkstyle cleanly with deduplicated workspace icons.

set -u

LOG_FILE="/tmp/sworkstyle-${UID}.log"

pkill -x sworkstyle 2>/dev/null || true
for _ in $(seq 1 10); do
    pgrep -x sworkstyle >/dev/null 2>&1 || break
    sleep 0.1
done
rm -f /tmp/sworkstyle.lock

export PATH="${HOME}/.cargo/bin:${HOME}/.local/bin:${PATH}"

nohup sworkstyle -d >"$LOG_FILE" 2>&1 </dev/null &
disown

# Trigger immediate rename of already-open workspaces (sworkstyle otherwise waits for a window event).
(sleep 0.5 && touch "${HOME}/.config/sworkstyle/config.toml") >/dev/null 2>&1 &
