#!/usr/bin/env python3
"""Omarchy-style Sway Display Manager (Rofi UI + CLI + Kanshi profile saver).

Features:
  - Dynamic centered multi-monitor layouts (above, below, left, right, solo)
    computed from Sway's live logical rects so fractional scaling never leaves
    gaps or overlaps.
  - Per-display scale, resolution/refresh rate, rotation, and enable/disable
    controls that automatically re-center/re-align active displays.
  - One-click saving of the live display layout into ~/.config/kanshi/config
    and instant Kanshi profile switching via kanshictl.
  - Smart auto-layout command for Kanshi wildcard fallback profiles (handles
    new/unknown external monitors and respects closed laptop lid).

Usage:
  displays.py [menu]
  displays.py status
  displays.py auto [--quiet]
  displays.py layout <above|below|left|right|external-only|laptop-only> [--quiet]
  displays.py scale <output> <factor> [--no-realign] [--quiet]
  displays.py save [profile-name] [--add] [--quiet]
  displays.py switch <profile-name> [--quiet]
  displays.py move-workspace [--quiet]
  displays.py focus-output [--quiet]
  displays.py profiles
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home()
SCRIPTS_DIR = HOME / ".config" / "sway" / "scripts"
WAYBAR_LAUNCHER = SCRIPTS_DIR / "launch-waybar.sh"
TUI_LAUNCHER = SCRIPTS_DIR / "launch-tui.sh"
KANSHI_CONFIG = HOME / ".config" / "kanshi" / "config"
FALLBACK_MARKER = "# --- Automatic fallback profiles (keep at bottom) ---"

SCALE_PRESETS = ["1", "1.1", "1.2", "1.25", "1.3", "1.4", "1.5", "1.75", "2"]
TRANSFORMS = [
    ("normal", "Normal (0°)"),
    ("90", "Rotate 90° CW"),
    ("180", "Rotate 180°"),
    ("270", "Rotate 270° (90° CCW)"),
]


# ---------------------------------------------------------------------------
# System / Sway / Kanshi helpers
# ---------------------------------------------------------------------------


def run_cmd(
    args: list[str],
    *,
    input_text: str | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        input=input_text,
        text=True,
        capture_output=True,
        check=check,
    )


def notify_osd(message: str, icon: str = "video-display-symbolic", quiet: bool = False) -> None:
    if quiet:
        return
    if run_cmd(["pgrep", "-x", "swayosd-server"]).returncode == 0 and shutil.which("swayosd-client"):
        run_cmd(["swayosd-client", "--custom-message", message, "--custom-icon", icon])
    elif shutil.which("notify-send"):
        run_cmd(["notify-send", "Displays", message])


def refresh_waybar() -> None:
    if not WAYBAR_LAUNCHER.exists():
        return
    subprocess.Popen(
        [str(WAYBAR_LAUNCHER)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def sway_outputs() -> list[dict]:
    proc = run_cmd(["swaymsg", "-r", "-t", "get_outputs"])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Failed to query Sway outputs")
    return json.loads(proc.stdout)


def sway_cmd(command: str) -> None:
    proc = run_cmd(["swaymsg", "--", command])
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"swaymsg failed: {command}")


def kanshictl_status() -> str | None:
    if not shutil.which("kanshictl"):
        return None
    proc = run_cmd(["kanshictl", "status"])
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        if line.lower().startswith("current profile:"):
            val = line.split(":", 1)[1].strip()
            if val and val != "(none)":
                return val
    return None


def kanshictl_reload() -> bool:
    if not shutil.which("kanshictl"):
        return False
    proc = run_cmd(["kanshictl", "reload"])
    if proc.returncode == 0:
        return True
    # Fallback: restart kanshi cleanly via launch-kanshi.sh if daemon wasn't running
    launcher = SCRIPTS_DIR / "launch-kanshi.sh"
    if launcher.exists():
        subprocess.Popen(
            [str(launcher)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    return False


def is_lid_closed() -> bool:
    lid_dir = Path("/proc/acpi/button/lid")
    if not lid_dir.exists():
        return False
    for state_file in lid_dir.glob("*/state"):
        try:
            if "closed" in state_file.read_text(encoding="utf-8").lower():
                return True
        except OSError:
            continue
    return False


# ---------------------------------------------------------------------------
# Output metadata & geometry helpers
# ---------------------------------------------------------------------------


def is_internal(out: dict) -> bool:
    name = out.get("name", "")
    return name.startswith(("eDP", "LVDS", "DSI"))


def split_outputs(outputs: list[dict]) -> tuple[dict | None, list[dict]]:
    internal = next((o for o in outputs if is_internal(o)), None)
    externals = [o for o in outputs if o is not internal]
    externals.sort(key=lambda o: (not o.get("active", False), o.get("name", "")))
    return internal, externals


def output_description(out: dict) -> str:
    make = (out.get("make") or "").strip() or "Unknown"
    model = (out.get("model") or "").strip() or "Unknown"
    serial = (out.get("serial") or "").strip() or "Unknown"
    return f"{make} {model} {serial}"


def kanshi_criterion(out: dict) -> str:
    if is_internal(out):
        return out["name"]
    desc = output_description(out)
    if desc == "Unknown Unknown Unknown":
        return out["name"]
    return desc


def quote_kanshi_token(token: str) -> str:
    if not token or any(ch.isspace() or ch in "\"'#{}" for ch in token):
        if "'" not in token:
            return f"'{token}'"
        escaped = token.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return token


def short_display_name(out: dict) -> str:
    if is_internal(out):
        return "Internal"
    make = (out.get("make") or "").strip()
    model = (out.get("model") or "").strip()
    vendor = make.split()[0] if make and make != "Unknown" else ""
    if model and model != "Unknown":
        if vendor and model.lower().startswith(vendor.lower()):
            return model
        return f"{vendor} {model}".strip()
    return vendor or out.get("name", "External")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "display"


def format_scale(scale: float | None) -> str:
    if not scale:
        return "1"
    rounded = round(float(scale), 3)
    text = f"{rounded:.3f}".rstrip("0").rstrip(".")
    return text or "1"


def format_mode(out: dict) -> str:
    mode = out.get("current_mode") or {}
    w, h = mode.get("width", 0), mode.get("height", 0)
    refresh = mode.get("refresh", 0)
    if not w or not h:
        return "unknown"
    hz = refresh / 1000.0
    if hz > 0:
        return f"{w}x{h}@{hz:.0f}Hz"
    return f"{w}x{h}"


def kanshi_mode_token(out: dict) -> str | None:
    mode = out.get("current_mode") or {}
    w, h = mode.get("width", 0), mode.get("height", 0)
    r = mode.get("refresh", 0)
    if not w or not h:
        return None
    same_res = [m.get("refresh", 0) for m in out.get("modes", []) if m.get("width") == w and m.get("height") == h]
    max_r = max(same_res) if same_res else r
    if r and max_r and abs(r - max_r) >= 500:
        return f"{w}x{h}@{r / 1000.0:.3f}Hz"
    return f"{w}x{h}"


def logical_size(out: dict) -> tuple[int, int]:
    rect = out.get("rect") or {}
    if out.get("active") and rect.get("width", 0) > 0 and rect.get("height", 0) > 0:
        return int(rect["width"]), int(rect["height"])
    mode = out.get("current_mode") or (out.get("modes") or [{}])[0]
    w = int(mode.get("width", 1920))
    h = int(mode.get("height", 1080))
    transform = str(out.get("transform") or "normal")
    if "90" in transform or "270" in transform:
        w, h = h, w
    scale = float(out.get("scale") or 1.0)
    if scale <= 0:
        scale = 1.0
    return max(1, int(w / scale)), max(1, int(h / scale))


def rects_overlap(a: dict, b: dict) -> bool:
    ra, rb = a.get("rect") or {}, b.get("rect") or {}
    ax, ay, aw, ah = ra.get("x", 0), ra.get("y", 0), ra.get("width", 0), ra.get("height", 0)
    bx, by, bw, bh = rb.get("x", 0), rb.get("y", 0), rb.get("width", 0), rb.get("height", 0)
    if aw <= 0 or ah <= 0 or bw <= 0 or bh <= 0:
        return False
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


def detect_layout(outputs: list[dict]) -> str:
    internal, externals = split_outputs(outputs)
    active_ext = [o for o in externals if o.get("active")]
    int_active = bool(internal and internal.get("active"))

    if not active_ext and int_active:
        return "laptop-only"
    if active_ext and not int_active:
        return "external-only"
    if not active_ext or not internal:
        return "single"

    ext = active_ext[0]
    if rects_overlap(internal, ext):
        return "overlap"

    ir = internal["rect"]
    er = ext["rect"]
    if er["y"] + er["height"] <= ir["y"] + 4:
        return "above"
    if ir["y"] + ir["height"] <= er["y"] + 4:
        return "below"
    if er["x"] + er["width"] <= ir["x"] + 4:
        return "left"
    if ir["x"] + ir["width"] <= er["x"] + 4:
        return "right"

    icx = ir["x"] + ir["width"] / 2
    icy = ir["y"] + ir["height"] / 2
    ecx = er["x"] + er["width"] / 2
    ecy = er["y"] + er["height"] / 2
    dx, dy = ecx - icx, ecy - icy
    if abs(dy) >= abs(dx):
        return "above" if dy < 0 else "below"
    return "left" if dx < 0 else "right"


# ---------------------------------------------------------------------------
# Dynamic layout engine
# ---------------------------------------------------------------------------


def wait_for_active(names: set[str], timeout: float = 1.2) -> list[dict]:
    deadline = time.monotonic() + timeout
    outputs = sway_outputs()
    while time.monotonic() < deadline:
        by_name = {o["name"]: o for o in outputs}
        if all(
            n in by_name
            and by_name[n].get("active")
            and (by_name[n].get("rect") or {}).get("width", 0) > 0
            for n in names
        ):
            return outputs
        time.sleep(0.05)
        outputs = sway_outputs()
    return outputs


def apply_layout(layout: str, *, quiet: bool = False) -> str:
    """Arrange outputs with exact centered coordinates from live Sway rects."""
    outputs = sway_outputs()
    internal, externals = split_outputs(outputs)

    if layout == "auto":
        if not externals:
            layout = "laptop-only"
        elif internal and is_lid_closed():
            layout = "external-only"
        else:
            layout = "above"

    if layout == "laptop-only":
        if not internal:
            raise RuntimeError("No internal display found")
        cmds = [f"output {internal['name']} enable pos 0 0"]
        for ext in externals:
            cmds.append(f"output {ext['name']} disable")
        sway_cmd(", ".join(cmds))
        refresh_waybar()
        notify_osd("Display: Laptop Only", quiet=quiet)
        return "laptop-only"

    if layout == "external-only":
        if not externals:
            raise RuntimeError("No external display connected")
        need_enable = [o["name"] for o in externals if not o.get("active")]
        if need_enable:
            sway_cmd(", ".join(f"output {n} enable" for n in need_enable))
            outputs = wait_for_active({o["name"] for o in externals})
            internal, externals = split_outputs(outputs)
        x = 0
        cmds = []
        for ext in externals:
            w, _ = logical_size(ext)
            cmds.append(f"output {ext['name']} enable pos {x} 0")
            x += w
        if internal:
            cmds.append(f"output {internal['name']} disable")
        sway_cmd(", ".join(cmds))
        refresh_waybar()
        notify_osd("Display: External Only", quiet=quiet)
        return "external-only"

    if layout not in ("above", "below", "left", "right"):
        raise ValueError(f"Unknown layout: {layout}")

    if not externals:
        return apply_layout("laptop-only", quiet=quiet)
    if not internal:
        return apply_layout("external-only", quiet=quiet)

    target_names = {internal["name"], *(o["name"] for o in externals)}
    need_enable = [o["name"] for o in outputs if o["name"] in target_names and not o.get("active")]
    if need_enable:
        sway_cmd(", ".join(f"output {n} enable" for n in need_enable))
        outputs = wait_for_active(target_names)
        internal, externals = split_outputs(outputs)
        assert internal is not None

    iw, ih = logical_size(internal)
    ext_sizes = [(ext, *logical_size(ext)) for ext in externals]
    total_ext_w = sum(w for _, w, _ in ext_sizes)
    max_ext_h = max(h for _, _, h in ext_sizes)

    cmds: list[str] = []
    if layout == "above":
        ext_x_offset = max(0, (iw - total_ext_w) // 2)
        int_x = max(0, (total_ext_w - iw) // 2)
        cur_x = ext_x_offset
        for ext, ew, eh in ext_sizes:
            # Align bottom edges of external monitors so they sit flush above eDP-1
            ey = max_ext_h - eh
            cmds.append(f"output {ext['name']} enable pos {cur_x} {ey}")
            cur_x += ew
        cmds.append(f"output {internal['name']} enable pos {int_x} {max_ext_h}")
        label = "External Above Laptop (Centered)"
    elif layout == "below":
        ext_x_offset = max(0, (iw - total_ext_w) // 2)
        int_x = max(0, (total_ext_w - iw) // 2)
        cmds.append(f"output {internal['name']} enable pos {int_x} 0")
        cur_x = ext_x_offset
        for ext, ew, _ in ext_sizes:
            cmds.append(f"output {ext['name']} enable pos {cur_x} {ih}")
            cur_x += ew
        label = "External Below Laptop (Centered)"
    elif layout == "left":
        int_y = max(0, (max_ext_h - ih) // 2)
        ext_y_base = max(0, (ih - max_ext_h) // 2)
        cur_x = 0
        for ext, ew, eh in ext_sizes:
            ey = ext_y_base + (max_ext_h - eh) // 2
            cmds.append(f"output {ext['name']} enable pos {cur_x} {ey}")
            cur_x += ew
        cmds.append(f"output {internal['name']} enable pos {total_ext_w} {int_y}")
        label = "External Left of Laptop"
    else:  # right
        int_y = max(0, (max_ext_h - ih) // 2)
        ext_y_base = max(0, (ih - max_ext_h) // 2)
        cmds.append(f"output {internal['name']} enable pos 0 {int_y}")
        cur_x = iw
        for ext, ew, eh in ext_sizes:
            ey = ext_y_base + (max_ext_h - eh) // 2
            cmds.append(f"output {ext['name']} enable pos {cur_x} {ey}")
            cur_x += ew
        label = "External Right of Laptop"

    sway_cmd(", ".join(cmds))
    refresh_waybar()
    notify_osd(f"Display: {label}", quiet=quiet)
    return layout


def apply_output_property(
    output_name: str,
    sway_args: str,
    *,
    realign: bool = True,
    message: str | None = None,
    quiet: bool = False,
) -> None:
    """Change scale/mode/transform on one output and re-center active layout."""
    before = sway_outputs()
    prev_layout = detect_layout(before)
    sway_cmd(f"output {output_name} {sway_args}")

    if realign and prev_layout in ("above", "below", "left", "right", "overlap"):
        target_layout = "above" if prev_layout == "overlap" else prev_layout
        time.sleep(0.08)
        apply_layout(target_layout, quiet=True)
    else:
        refresh_waybar()

    if message:
        notify_osd(message, quiet=quiet)


def next_active_output(outputs: list[dict]) -> dict | None:
    active = [o for o in outputs if o.get("active")]
    if len(active) < 2:
        return None
    active.sort(
        key=lambda o: (
            (o.get("rect") or {}).get("y", 0),
            (o.get("rect") or {}).get("x", 0),
            o.get("name", ""),
        )
    )
    cur_idx = next((i for i, o in enumerate(active) if o.get("focused")), 0)
    return active[(cur_idx + 1) % len(active)]


def move_workspace_to_next_output(*, quiet: bool = False) -> None:
    target = next_active_output(sway_outputs())
    if target is None:
        return
    sway_cmd(f"move workspace to output {target['name']}")
    notify_osd(f"Moved workspace to {target['name']} ({short_display_name(target)})", quiet=quiet)


def focus_next_output(*, quiet: bool = False) -> None:
    target = next_active_output(sway_outputs())
    if target is None:
        return
    sway_cmd(f"focus output {target['name']}")
    notify_osd(f"Focused {target['name']} ({short_display_name(target)})", quiet=quiet)


# ---------------------------------------------------------------------------
# Kanshi config parser & profile writer
# ---------------------------------------------------------------------------


@dataclass
class KanshiProfile:
    name: str | None
    start: int
    end: int
    criteria: list[tuple[bool, str]]  # (is_variadic, criterion_text)
    is_fallback: bool
    raw: str


def strip_kanshi_comment(line: str) -> str:
    in_quote: str | None = None
    out: list[str] = []
    i = 0
    while i < len(line):
        ch = line[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and in_quote == '"' and i + 1 < len(line):
                i += 1
                out.append(line[i])
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in ("'", '"'):
                in_quote = ch
                out.append(ch)
            elif ch == "#":
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def parse_kanshi_profiles(text: str) -> list[KanshiProfile]:
    profiles: list[KanshiProfile] = []
    pos = 0
    pattern = re.compile(r"(?m)^[ \t]*profile(?:\s+([^\s{]+))?\s*\{")

    while True:
        m = pattern.search(text, pos)
        if not m:
            break
        start = m.start()
        name = m.group(1)
        if name:
            name = name.strip("\"'")

        # Find matching closing brace while ignoring quotes and comments
        depth = 0
        i = m.end() - 1  # points at '{'
        in_quote: str | None = None
        in_comment = False
        while i < len(text):
            ch = text[i]
            if in_comment:
                if ch == "\n":
                    in_comment = False
            elif in_quote:
                if ch == "\\" and in_quote == '"' and i + 1 < len(text):
                    i += 1
                elif ch == in_quote:
                    in_quote = None
            else:
                if ch == "#":
                    in_comment = True
                elif ch in ("'", '"'):
                    in_quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
            i += 1

        end = i
        raw = text[start:end]
        body = text[m.end() : end - 1]

        criteria: list[tuple[bool, str]] = []
        for raw_line in body.splitlines():
            clean = strip_kanshi_comment(raw_line).strip()
            if not clean:
                continue
            try:
                tokens = shlex.split(clean)
            except ValueError:
                continue
            if len(tokens) >= 2 and tokens[0] in ("output", "...output"):
                criteria.append((tokens[0] == "...output", tokens[1]))

        is_fallback = (
            any(is_var or crit == "*" for is_var, crit in criteria)
            or (name is not None and (name == "laptop-only" or name.startswith("auto-")))
            or (len(criteria) == 1 and criteria[0][1].startswith(("eDP", "LVDS", "DSI")))
        )
        profiles.append(
            KanshiProfile(
                name=name,
                start=start,
                end=end,
                criteria=criteria,
                is_fallback=is_fallback,
                raw=raw,
            )
        )
        pos = end

    return profiles


def criterion_matches_output(crit: str, out: dict) -> bool:
    if crit == "*":
        return True
    name = out.get("name", "")
    desc = output_description(out)
    if crit == name or crit == desc:
        return True
    return fnmatch.fnmatchcase(desc, crit) or fnmatch.fnmatchcase(name, crit)


def profile_matches_outputs(profile: KanshiProfile, outputs: list[dict]) -> bool:
    fixed = [c for is_var, c in profile.criteria if not is_var]
    variadic = [c for is_var, c in profile.criteria if is_var]

    if not variadic and len(fixed) != len(outputs):
        return False
    if len(fixed) > len(outputs):
        return False

    # Backtracking bipartite match for fixed criteria, then check variadic on remaining outputs
    used = [False] * len(outputs)

    def backtrack(idx: int) -> bool:
        if idx == len(fixed):
            for i, out in enumerate(outputs):
                if not used[i]:
                    if not any(criterion_matches_output(vc, out) for vc in variadic):
                        return False
            return True
        crit = fixed[idx]
        for i, out in enumerate(outputs):
            if not used[i] and criterion_matches_output(crit, out):
                used[i] = True
                if backtrack(idx + 1):
                    return True
                used[i] = False
        return False

    return backtrack(0)


def profile_exact_criteria_set(profile: KanshiProfile) -> set[str] | None:
    if any(is_var or c == "*" for is_var, c in profile.criteria):
        return None
    return {c for _, c in profile.criteria}


def render_kanshi_profile(name: str, outputs: list[dict]) -> str:
    internal, externals = split_outputs(outputs)
    ordered = list(externals)
    if internal:
        ordered.append(internal)

    lines = [f"profile {name} {{"]
    for out in ordered:
        crit = quote_kanshi_token(kanshi_criterion(out))
        if not out.get("active"):
            lines.append(f"  output {crit} disable")
            continue

        parts = ["output", crit, "enable"]
        mode = kanshi_mode_token(out)
        if mode:
            parts.extend(["mode", mode])
        rect = out.get("rect") or {}
        parts.extend(["position", f"{int(rect.get('x', 0))},{int(rect.get('y', 0))}"])
        parts.extend(["scale", format_scale(out.get("scale", 1.0))])
        transform = out.get("transform", "normal")
        if transform and transform != "normal":
            parts.extend(["transform", str(transform)])
        lines.append("  " + " ".join(parts))

    lines.append("  exec ~/.config/sway/scripts/launch-waybar.sh")
    lines.append("}")
    return "\n".join(lines)


def suggest_profile_name(outputs: list[dict]) -> str:
    internal, externals = split_outputs(outputs)
    layout = detect_layout(outputs)
    suffix_map = {
        "above": "above",
        "below": "below",
        "left": "left",
        "right": "right",
        "external-only": "solo",
        "laptop-only": "laptop-only",
    }
    suffix = suffix_map.get(layout, "custom")

    if not externals:
        return "laptop-only"
    if len(externals) == 1:
        base = slugify(short_display_name(externals[0]))
        return f"{base}-{suffix}"
    base = slugify("-".join(short_display_name(e) for e in externals[:2]))
    return f"{base}-{suffix}"


def find_exact_matching_profiles(profiles: list[KanshiProfile], outputs: list[dict]) -> list[KanshiProfile]:
    cur_set = {kanshi_criterion(o) for o in outputs}
    matches: list[KanshiProfile] = []
    for p in profiles:
        if p.is_fallback:
            continue
        pset = profile_exact_criteria_set(p)
        if pset == cur_set:
            matches.append(p)
    return matches


def save_current_profile(
    profile_name: str | None = None,
    *,
    replace_profile: KanshiProfile | None = None,
    add_new: bool = False,
    quiet: bool = False,
) -> str:
    outputs = sway_outputs()
    KANSHI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    text = KANSHI_CONFIG.read_text(encoding="utf-8") if KANSHI_CONFIG.exists() else ""
    profiles = parse_kanshi_profiles(text)

    if not profile_name:
        profile_name = suggest_profile_name(outputs)
    profile_name = slugify(profile_name)

    target_replace = replace_profile
    if target_replace is None and not add_new:
        # Prefer replacing an existing profile with the exact same name
        target_replace = next((p for p in profiles if p.name == profile_name and not p.is_fallback), None)
        if target_replace is None:
            exact = find_exact_matching_profiles(profiles, outputs)
            if len(exact) == 1:
                target_replace = exact[0]
                if target_replace.name:
                    profile_name = target_replace.name

    # Ensure unique name when adding an alternate profile
    if target_replace is None:
        existing_names = {p.name for p in profiles if p.name}
        if profile_name in existing_names:
            idx = 2
            while f"{profile_name}-{idx}" in existing_names:
                idx += 1
            profile_name = f"{profile_name}-{idx}"

    block = render_kanshi_profile(profile_name, outputs)

    if target_replace is not None:
        new_text = text[: target_replace.start] + block + text[target_replace.end :]
    else:
        insert_at: int | None = None
        marker_idx = text.find(FALLBACK_MARKER)
        if marker_idx != -1:
            insert_at = marker_idx
        else:
            first_fallback = next((p for p in profiles if p.is_fallback), None)
            if first_fallback is not None:
                insert_at = first_fallback.start

        if insert_at is not None:
            before = text[:insert_at].rstrip()
            after = text[insert_at:].lstrip("\n")
            prefix = (before + "\n\n") if before else ""
            new_text = f"{prefix}{block}\n\n{after}"
        else:
            stripped = text.rstrip()
            new_text = f"{stripped}\n\n{block}\n" if stripped else f"{block}\n"

    if not new_text.endswith("\n"):
        new_text += "\n"

    tmp_path = KANSHI_CONFIG.with_suffix(".tmp")
    tmp_path.write_text(new_text, encoding="utf-8")
    os.replace(tmp_path, KANSHI_CONFIG)

    kanshictl_reload()
    notify_osd(f"Saved Kanshi profile: {profile_name}", quiet=quiet)
    return profile_name


# ---------------------------------------------------------------------------
# Rofi interactive UI
# ---------------------------------------------------------------------------


def rofi_select(
    prompt: str,
    items: list[str],
    *,
    mesg: str | None = None,
    width: int = 580,
    allow_custom: bool = False,
) -> str | None:
    lines = max(4, min(14, len(items)))
    cmd = [
        "rofi",
        "-dmenu",
        "-i",
        "-p",
        prompt,
        "-theme-str",
        f"window {{ width: {width}px; }} listview {{ lines: {lines}; }}",
    ]
    if not allow_custom:
        cmd.append("-no-custom")
    if mesg:
        cmd.extend(["-mesg", mesg])
    proc = run_cmd(cmd, input_text="\n".join(items))
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def build_status_mesg(outputs: list[dict]) -> str:
    active_profile = kanshictl_status() or "none (manual)"
    layout = detect_layout(outputs)
    header = f"Kanshi profile: {active_profile}  •  Layout: {layout}"
    rows = [header]
    internal, externals = split_outputs(outputs)
    ordered = list(externals) + ([internal] if internal else [])
    for out in ordered:
        name = out["name"]
        label = short_display_name(out)
        if not out.get("active"):
            rows.append(f"{name} ({label}): disabled")
            continue
        rect = out.get("rect") or {}
        scale = format_scale(out.get("scale", 1.0))
        mode = format_mode(out)
        pos = f"{rect.get('x', 0)},{rect.get('y', 0)}"
        rot = out.get("transform", "normal")
        rot_str = f"  rot {rot}" if rot and rot != "normal" else ""
        rows.append(f"{name} ({label}): {mode}  {scale}x  pos {pos}{rot_str}")
    return "\n".join(rows)


def show_output_settings_menu(output_name: str) -> None:
    while True:
        outputs = sway_outputs()
        out = next((o for o in outputs if o["name"] == output_name), None)
        if out is None:
            return

        label = f"{out['name']} ({short_display_name(out)})"
        active = bool(out.get("active"))
        scale_str = format_scale(out.get("scale", 1.0))
        mode_str = format_mode(out)
        rot_str = str(out.get("transform", "normal"))
        active_count = sum(1 for o in outputs if o.get("active"))

        items = [
            f"󰘖  Scale            [{scale_str}x]",
            f"󰍹  Resolution       [{mode_str}]",
            f"󰑥  Rotation         [{rot_str}]",
        ]
        if active:
            if active_count > 1:
                items.append("󰶐  Disable Display")
        else:
            items.append("󰍹  Enable Display")
        items.append("󰁍  Back")

        choice = rofi_select(label, items, mesg=build_status_mesg(outputs))
        if not choice or choice.endswith("Back"):
            return

        if "Scale" in choice:
            scale_items = [
                f"󰘖  {s}x" + ("  [active]" if s == scale_str else "")
                for s in SCALE_PRESETS
            ]
            if scale_str not in SCALE_PRESETS:
                scale_items.insert(0, f"󰘖  {scale_str}x  [active]")
            scale_items.append("󰁍  Back")
            sel = rofi_select(f"Scale ({out['name']})", scale_items, mesg="Displays automatically re-center after scale change")
            if sel and not sel.endswith("Back"):
                m = re.search(r"([0-9]+(?:\.[0-9]+)?)x", sel)
                if m:
                    new_scale = m.group(1)
                    apply_output_property(
                        out["name"],
                        f"scale {new_scale}",
                        message=f"{out['name']} scale set to {new_scale}x",
                    )

        elif "Resolution" in choice:
            seen: set[tuple[int, int, int]] = set()
            mode_entries: list[tuple[str, str]] = []
            cur = out.get("current_mode") or {}
            cur_key = (cur.get("width", 0), cur.get("height", 0), round(cur.get("refresh", 0) / 1000))
            for m_obj in out.get("modes", []):
                w, h, r = m_obj.get("width", 0), m_obj.get("height", 0), m_obj.get("refresh", 0)
                key = (w, h, round(r / 1000))
                if not w or not h or key in seen:
                    continue
                seen.add(key)
                hz = r / 1000.0
                active_tag = "  [active]" if key == cur_key else ""
                disp = f"󰍹  {w}x{h} @ {hz:.2f} Hz{active_tag}"
                spec = f"{w}x{h}@{hz:.3f}Hz"
                mode_entries.append((disp, spec))

            mode_items = [d for d, _ in mode_entries] + ["󰁍  Back"]
            sel = rofi_select(f"Resolution ({out['name']})", mode_items, mesg="Displays automatically re-center after mode change")
            if sel and not sel.endswith("Back"):
                spec = next((sp for d, sp in mode_entries if d == sel), None)
                if spec:
                    apply_output_property(
                        out["name"],
                        f"mode {spec}",
                        message=f"{out['name']} mode set to {spec}",
                    )

        elif "Rotation" in choice:
            rot_items = [
                f"󰑥  {desc}" + ("  [active]" if key == rot_str else "")
                for key, desc in TRANSFORMS
            ] + ["󰁍  Back"]
            sel = rofi_select(f"Rotation ({out['name']})", rot_items)
            if sel and not sel.endswith("Back"):
                key = next((k for k, d in TRANSFORMS if d in sel), None)
                if key:
                    apply_output_property(
                        out["name"],
                        f"transform {key}",
                        message=f"{out['name']} rotation set to {key}",
                    )

        elif "Disable Display" in choice:
            if active_count > 1:
                sway_cmd(f"output {out['name']} disable")
                refresh_waybar()
                notify_osd(f"Disabled {out['name']}")

        elif "Enable Display" in choice:
            sway_cmd(f"output {out['name']} enable")
            wait_for_active({out["name"]})
            apply_layout("above", quiet=True)
            notify_osd(f"Enabled {out['name']}")


def show_scale_resolution_picker() -> None:
    outputs = sway_outputs()
    if len(outputs) == 1:
        show_output_settings_menu(outputs[0]["name"])
        return

    internal, externals = split_outputs(outputs)
    ordered = list(externals) + ([internal] if internal else [])
    entries: list[tuple[str, str]] = []
    for out in ordered:
        state = f"{format_mode(out)}  {format_scale(out.get('scale', 1.0))}x" if out.get("active") else "disabled"
        entries.append((f"󰍹  {out['name']} ({short_display_name(out)})  —  {state}", out["name"]))

    choice = rofi_select(
        "Configure Display",
        [label for label, _ in entries] + ["󰁍  Back"],
        mesg=build_status_mesg(outputs),
    )
    if not choice or choice.endswith("Back"):
        return
    out_name = next((n for label, n in entries if label == choice), None)
    if out_name:
        show_output_settings_menu(out_name)


def show_save_profile_menu() -> None:
    outputs = sway_outputs()
    text = KANSHI_CONFIG.read_text(encoding="utf-8") if KANSHI_CONFIG.exists() else ""
    profiles = parse_kanshi_profiles(text)
    existing = find_exact_matching_profiles(profiles, outputs)
    suggested = suggest_profile_name(outputs)

    items: list[str] = []
    update_map: dict[str, KanshiProfile] = {}
    for prof in existing:
        pname = prof.name or "(unnamed)"
        label = f"󰆓  Update '{pname}' (make default for this setup)"
        items.append(label)
        update_map[label] = prof

    if existing:
        add_label = f"󰐕  Add alternate profile '{suggested}'"
        items.append(add_label)
    else:
        save_label = f"󰆓  Save as '{suggested}'"
        items.append(save_label)

    custom_label = "󰏫  Save with custom profile name..."
    items.extend([custom_label, "󰁍  Back"])

    choice = rofi_select("Save to Kanshi", items, mesg=build_status_mesg(outputs))
    if not choice or choice.endswith("Back"):
        return

    if choice in update_map:
        prof = update_map[choice]
        save_current_profile(prof.name or suggested, replace_profile=prof)
    elif choice == custom_label:
        raw_name = rofi_select(
            "Profile Name",
            [suggested],
            mesg="Enter a name for this Kanshi profile (letters, numbers, dashes)",
            allow_custom=True,
        )
        if raw_name:
            save_current_profile(raw_name, add_new=True)
    elif "Add alternate" in choice:
        save_current_profile(suggested, add_new=True)
    else:
        save_current_profile(suggested)


def show_profiles_menu() -> None:
    outputs = sway_outputs()
    text = KANSHI_CONFIG.read_text(encoding="utf-8") if KANSHI_CONFIG.exists() else ""
    profiles = parse_kanshi_profiles(text)
    active = kanshictl_status()

    matching = [p for p in profiles if p.name and profile_matches_outputs(p, outputs)]
    if not matching:
        notify_osd("No named Kanshi profiles match current displays")
        return

    items: list[str] = []
    name_map: dict[str, str] = {}
    for p in matching:
        assert p.name is not None
        tag = "  [active]" if p.name == active else ""
        kind = "  (auto fallback)" if p.is_fallback else ""
        label = f"󰕰  {p.name}{kind}{tag}"
        items.append(label)
        name_map[label] = p.name
    items.append("󰁍  Back")

    choice = rofi_select("Switch Kanshi Profile", items, mesg=build_status_mesg(outputs))
    if not choice or choice.endswith("Back"):
        return
    target = name_map.get(choice)
    if target:
        proc = run_cmd(["kanshictl", "switch", target])
        if proc.returncode == 0:
            refresh_waybar()
            notify_osd(f"Switched profile: {target}")
        else:
            notify_osd(f"Switch failed: {proc.stderr.strip() or target}")


def show_main_menu() -> None:
    outputs = sway_outputs()
    internal, externals = split_outputs(outputs)
    layout = detect_layout(outputs)
    active_count = sum(1 for o in outputs if o.get("active"))

    def mark(key: str) -> str:
        return "  [active]" if layout == key else ""

    items: list[str] = []
    if externals and internal:
        items.extend(
            [
                f"󰍹  External Above Laptop (Centered){mark('above')}",
                f"󰍺  External Left of Laptop{mark('left')}",
                f"󰍺  External Right of Laptop{mark('right')}",
                f"󰍹  External Below Laptop (Centered){mark('below')}",
                f"󰶐  External Only (Disable Laptop){mark('external-only')}",
                f"󰌢  Laptop Only (Disable External){mark('laptop-only')}",
            ]
        )

    items.append("󰘖  Scale, Resolution & Rotation...")
    if active_count >= 2:
        items.append("󰓡  Move Workspace to Other Display")
    items.extend(
        [
            "󰆓  Save Current Setup to Kanshi",
            "󰕰  Switch Kanshi Profile...",
            "󰹑  Visual Arranger (wdisplays)",
            "󰑓  Reload Kanshi & Waybar",
            "󰒓  Edit Kanshi Config",
        ]
    )

    choice = rofi_select("Displays", items, mesg=build_status_mesg(outputs), width=600)
    if not choice:
        return

    if "External Above Laptop" in choice:
        apply_layout("above")
    elif "External Left of Laptop" in choice:
        apply_layout("left")
    elif "External Right of Laptop" in choice:
        apply_layout("right")
    elif "External Below Laptop" in choice:
        apply_layout("below")
    elif "External Only" in choice:
        apply_layout("external-only")
    elif "Laptop Only" in choice:
        apply_layout("laptop-only")
    elif "Scale, Resolution" in choice:
        show_scale_resolution_picker()
    elif "Move Workspace" in choice:
        move_workspace_to_next_output()
    elif "Save Current Setup" in choice:
        show_save_profile_menu()
    elif "Switch Kanshi Profile" in choice:
        show_profiles_menu()
    elif "wdisplays" in choice:
        if shutil.which("wdisplays"):
            subprocess.Popen(
                ["wdisplays"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            notify_osd("wdisplays is not installed")
    elif "Reload Kanshi" in choice:
        kanshictl_reload()
        refresh_waybar()
        notify_osd("Reloaded Kanshi & Waybar")
    elif "Edit Kanshi Config" in choice:
        editor = os.environ.get("EDITOR", "vim")
        subprocess.Popen(
            [str(TUI_LAUNCHER), "--tiled", "--title", "Edit kanshi/config", editor, str(KANSHI_CONFIG)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


# ---------------------------------------------------------------------------
# CLI entrypoint
# ---------------------------------------------------------------------------


def print_status() -> None:
    outputs = sway_outputs()
    print(build_status_mesg(outputs))


def print_profiles() -> None:
    outputs = sway_outputs()
    text = KANSHI_CONFIG.read_text(encoding="utf-8") if KANSHI_CONFIG.exists() else ""
    profiles = parse_kanshi_profiles(text)
    active = kanshictl_status()
    for p in profiles:
        name = p.name or "(unnamed)"
        flags = []
        if p.name and p.name == active:
            flags.append("active")
        if profile_matches_outputs(p, outputs):
            flags.append("matches")
        if p.is_fallback:
            flags.append("fallback")
        flag_str = f"  [{', '.join(flags)}]" if flags else ""
        crits = ", ".join(("..." if v else "") + c for v, c in p.criteria)
        print(f"{name:28} {crits}{flag_str}")


def main(argv: list[str]) -> int:
    args = list(argv)
    quiet = False
    if "--quiet" in args:
        quiet = True
        args.remove("--quiet")

    cmd = args[0] if args else "menu"
    rest = args[1:]

    try:
        if cmd == "menu":
            show_main_menu()
        elif cmd == "status":
            print_status()
        elif cmd == "auto":
            apply_layout("auto", quiet=quiet)
        elif cmd == "layout":
            if not rest:
                print("Usage: displays.py layout <above|below|left|right|external-only|laptop-only>", file=sys.stderr)
                return 1
            apply_layout(rest[0], quiet=quiet)
        elif cmd == "scale":
            realign = True
            if "--no-realign" in rest:
                realign = False
                rest.remove("--no-realign")
            if len(rest) != 2:
                print("Usage: displays.py scale <output> <factor> [--no-realign]", file=sys.stderr)
                return 1
            out_name, factor = rest
            float(factor)  # validate numeric scale
            apply_output_property(
                out_name,
                f"scale {factor}",
                realign=realign,
                message=f"{out_name} scale set to {factor}x",
                quiet=quiet,
            )
        elif cmd == "save":
            add_new = False
            if "--add" in rest:
                add_new = True
                rest.remove("--add")
            name = rest[0] if rest else None
            saved = save_current_profile(name, add_new=add_new, quiet=quiet)
            if not quiet:
                print(f"Saved profile: {saved}")
        elif cmd == "switch":
            if not rest:
                print("Usage: displays.py switch <profile-name>", file=sys.stderr)
                return 1
            proc = run_cmd(["kanshictl", "switch", rest[0]])
            if proc.returncode != 0:
                print(proc.stderr.strip() or f"Failed to switch to {rest[0]}", file=sys.stderr)
                return 1
            refresh_waybar()
            notify_osd(f"Switched profile: {rest[0]}", quiet=quiet)
        elif cmd == "move-workspace":
            move_workspace_to_next_output(quiet=quiet)
        elif cmd == "focus-output":
            focus_next_output(quiet=quiet)
        elif cmd == "profiles":
            print_profiles()
        else:
            print(__doc__, file=sys.stderr)
            return 1
    except Exception as exc:
        print(f"displays.py: {exc}", file=sys.stderr)
        notify_osd(f"Display error: {exc}", icon="dialog-error-symbolic", quiet=quiet)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
