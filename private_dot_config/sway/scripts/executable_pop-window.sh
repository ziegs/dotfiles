#!/usr/bin/env bash
# Omarchy-style "pop" toggle (Super+O):
# - Tiled window  -> float, stick across workspaces, resize neatly, and center.
# - Floating window -> unstick and return to tiling.

set -euo pipefail

is_floating="$(swaymsg -t get_tree | python3 -c '
import json, sys

def find_focused(node, in_floating=False):
    is_f = in_floating or node.get("type") == "floating_con"
    if node.get("focused"):
        return is_f
    for key in ("nodes", "floating_nodes"):
        for child in node.get(key, ()):
            res = find_focused(child, is_f or key == "floating_nodes")
            if res is not None:
                return res
    return None

print("1" if find_focused(json.load(sys.stdin)) else "0")
')"

if [[ "$is_floating" == "1" ]]; then
    swaymsg "sticky disable, floating disable" >/dev/null
else
    swaymsg "floating enable, sticky enable, resize set width 60 ppt height 65 ppt, move position center" >/dev/null
fi
