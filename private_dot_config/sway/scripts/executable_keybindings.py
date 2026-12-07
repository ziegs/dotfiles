#!/usr/bin/env python3
"""Live searchable Sway keybinding cheatsheet (Omarchy Super+K equivalent).

Reads ~/.config/sway/config.d/vars and ~/.config/sway/config.d/bindings so the
overlay always reflects the active configuration.

Annotations supported in bindings (always full-line comments — Sway does not
support inline `#` comments):
  # @group Category | Display Key | Description
      Adds a single grouped summary entry (useful for 1..0 workspaces or hjkl).
  # @hide-start / # @hide-end
      Excludes a block of repetitive bindsym lines already summarized by @group.
  # @hide-next
      Excludes the single following bindsym line.
  # @desc Category | Description
      Annotates the next bindsym line with a clean category & description.
  Any unannotated bindsym line is automatically included using its command.
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "sway" / "config.d"
VARS_FILE = CONFIG_DIR / "vars"
BINDINGS_FILE = CONFIG_DIR / "bindings"
CURRENT_THEME_FILE = Path.home() / ".config" / "theme" / "current.json"

KEY_LABELS = {
    "Mod4": "Super",
    "Mod1": "Alt",
    "Control": "Ctrl",
    "Return": "Enter",
    "space": "Space",
    "Escape": "Esc",
    "BackSpace": "Backspace",
    "slash": "/",
    "comma": ",",
    "minus": "-",
    "equal": "=",
    "Tab": "Tab",
    "Print": "Print",
    "Left": "←",
    "Right": "→",
    "Up": "↑",
    "Down": "↓",
    "XF86AudioRaiseVolume": "Vol+",
    "XF86AudioLowerVolume": "Vol-",
    "XF86AudioMute": "Mute",
    "XF86AudioMicMute": "Mic Mute",
    "XF86MonBrightnessUp": "Bright+",
    "XF86MonBrightnessDown": "Bright-",
    "XF86AudioPlay": "Play/Pause",
    "XF86AudioPause": "Play/Pause",
    "XF86AudioNext": "Next Track",
    "XF86AudioPrev": "Prev Track",
    "XF86AudioStop": "Stop Media",
    "XF86Favorites": "Favorites",
    "f12": "F12",
}


def load_vars(path: Path) -> dict[str, str]:
    variables: dict[str, str] = {}
    if not path.exists():
        return variables
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        m = re.match(r"^set\s+(\$\w+)\s+(.+)$", line)
        if m:
            variables[m.group(1)] = m.group(2).strip().strip('"')
    return variables


def format_combo(raw_combo: str, variables: dict[str, str]) -> str:
    parts = raw_combo.split("+")
    out = []
    for part in parts:
        resolved = variables.get(part, part)
        label = KEY_LABELS.get(resolved, resolved)
        if len(label) == 1 and label.isalpha():
            label = label.upper()
        out.append(label)
    return " + ".join(out)


def parse_bindings(bindings_path: Path, vars_path: Path) -> list[tuple[str, str, str]]:
    variables = load_vars(vars_path)
    entries: list[tuple[str, str, str]] = []
    pending_desc: tuple[str, str] | None = None
    in_mode = False
    in_hidden_block = False
    hide_next = False

    if not bindings_path.exists():
        return entries

    for raw in bindings_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue

        if re.match(r'^mode\s+"[^"]+"\s*\{', line):
            in_mode = True
            pending_desc = None
            continue
        if in_mode:
            if line == "}":
                in_mode = False
            continue

        if re.match(r"^#\s*@hide-start\b", line):
            in_hidden_block = True
            pending_desc = None
            continue
        if re.match(r"^#\s*@hide-end\b", line):
            in_hidden_block = False
            pending_desc = None
            continue
        if re.match(r"^#\s*@hide-next\b", line):
            hide_next = True
            pending_desc = None
            continue

        group_match = re.match(r"^#\s*@group\s+([^|]+)\|([^|]+)\|(.+)$", line)
        if group_match:
            cat, key, desc = (g.strip() for g in group_match.groups())
            entries.append((cat, key, desc))
            pending_desc = None
            continue

        desc_match = re.match(r"^#\s*@desc\s+([^|]+)\|(.+)$", line)
        if desc_match:
            pending_desc = (desc_match.group(1).strip(), desc_match.group(2).strip())
            continue

        if line.startswith("#"):
            continue

        if not line.startswith("bindsym "):
            pending_desc = None
            continue

        if in_hidden_block or hide_next:
            hide_next = False
            pending_desc = None
            continue

        tokens = line.split()
        idx = 1
        while idx < len(tokens) and tokens[idx].startswith("--"):
            idx += 1
        if idx + 1 >= len(tokens):
            pending_desc = None
            continue

        combo = format_combo(tokens[idx], variables)
        command = " ".join(tokens[idx + 1 :])

        if pending_desc is not None:
            cat, desc = pending_desc
            pending_desc = None
        else:
            cat, desc = "Custom", command

        entries.append((cat, combo, desc))

    return entries


def load_theme_colors() -> tuple[str, str, str]:
    defaults = ("#9ccfd8", "#ea9a97", "#e0def4")
    if not CURRENT_THEME_FILE.exists():
        return defaults
    try:
        data = json.loads(CURRENT_THEME_FILE.read_text(encoding="utf-8"))
        return (
            data.get("accent_alt", defaults[0]),
            data.get("accent_text", defaults[1]),
            data.get("text", defaults[2]),
        )
    except (ValueError, OSError):
        return defaults


def format_rows(entries: list[tuple[str, str, str]]) -> list[str]:
    if not entries:
        return []
    cat_color, key_color, desc_color = load_theme_colors()
    key_width = max(len(key) for _, key, _ in entries)
    cat_width = max(len(cat) for cat, _, _ in entries)
    rows: list[str] = []
    for cat, key, desc in entries:
        cat_col = html.escape(cat.ljust(cat_width))
        key_col = html.escape(key.ljust(key_width))
        desc_col = html.escape(desc)
        rows.append(
            f'<span foreground="{cat_color}">{cat_col}</span>   '
            f'<span foreground="{key_color}" weight="bold">{key_col}</span>   '
            f'<span foreground="{desc_color}">{desc_col}</span>'
        )
    return rows


def main() -> int:
    entries = parse_bindings(BINDINGS_FILE, VARS_FILE)
    if "--print" in sys.argv:
        for cat, key, desc in entries:
            print(f"{cat:14}  {key:26}  {desc}")
        return 0

    rows = format_rows(entries)
    if not rows:
        return 0

    cmd = [
        "rofi",
        "-dmenu",
        "-i",
        "-markup-rows",
        "-no-custom",
        "-p",
        "Keybindings",
        "-mesg",
        "Type to filter shortcuts  •  Esc to close",
        "-theme-str",
        "window { width: 880px; } listview { lines: 16; }",
    ]
    proc = subprocess.run(
        cmd,
        input="\n".join(rows),
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return 0 if proc.returncode in (0, 1) else proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
