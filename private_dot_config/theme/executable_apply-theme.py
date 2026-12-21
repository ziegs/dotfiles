#!/usr/bin/env python3
"""Unified Rosé Pine theme engine & solar sunrise/sunset autoswitcher for Sway.

Manages cohesive theming across:
  - Sway (borders, titlebars, background)
  - Waybar (theme.css + live CSS reload)
  - Alacritty (theme.toml + live reload; btop inherits automatically)
  - Foot (theme.ini + live SIGUSR1/SIGUSR2 reload)
  - Ghostty (theme line)
  - Rofi 2.0 (colors.rasi)
  - Keybindings cheatsheet (current.json)
  - SwayOSD (style.css + clean restart)
  - Mako (config + makoctl reload)
  - Hyprlock (hyprlock.conf)
  - Vim (theme.vim + live SIGUSR1 reload)
  - GTK 3/4 & Chromium/Electron (gsettings color-scheme + settings.ini)

Commands:
  apply-theme.py apply <theme>     Apply theme now and pin mode in config.toml
  apply-theme.py auto [--force]    Set mode="auto" and apply current solar theme
  apply-theme.py toggle            Toggle between day_theme and night_theme
  apply-theme.py daemon            Background loop checking solar phase every 60s
  apply-theme.py status            Print current theme, mode, and solar times
"""

from __future__ import annotations

import configparser
import datetime as dt
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

HOME = Path.home()
CONFIG_DIR = HOME / ".config"
THEME_DIR = CONFIG_DIR / "theme"
CONFIG_FILE = THEME_DIR / "config.toml"
CURRENT_FILE = THEME_DIR / "current.json"
SCRIPTS_DIR = CONFIG_DIR / "sway" / "scripts"

PALETTES: dict[str, dict[str, str]] = {
    "rose-pine-dawn": {
        "name": "Rosé Pine Dawn",
        "variant": "light",
        "ghostty": "Rose Pine Dawn",
        "vim": "rosepine_dawn",
        "base": "#faf4ed",
        "surface": "#fffaf3",
        "overlay": "#f2e9e1",
        "muted": "#9893a5",
        "subtle": "#797593",
        "text": "#575279",
        "love": "#b4637a",
        "gold": "#ea9d34",
        "rose": "#d7827e",
        "pine": "#286983",
        "foam": "#56949f",
        "iris": "#907aa9",
        "hl_low": "#f4ede8",
        "hl_med": "#dfdad9",
        "hl_high": "#cecacd",
        "accent": "#d7827e",
        "accent_text": "#907aa9",
        "accent_alt": "#286983",
        "osd_bg_rgba": "rgba(250, 244, 237, 0.94)",
        "mako_bg": "#fffaf3EE",
        "hypr_base_rgba": "rgba(250, 244, 237, 1.0)",
        "hypr_inner_rgba": "rgba(255, 250, 243, 0.90)",
        "hypr_brightness": "0.92",
    },
    "rose-pine-moon": {
        "name": "Rosé Pine Moon",
        "variant": "dark",
        "ghostty": "Rose Pine Moon",
        "vim": "rosepine_moon",
        "base": "#232136",
        "surface": "#2a273f",
        "overlay": "#393552",
        "muted": "#6e6a86",
        "subtle": "#908caa",
        "text": "#e0def4",
        "love": "#eb6f92",
        "gold": "#f6c177",
        "rose": "#ea9a97",
        "pine": "#3e8fb0",
        "foam": "#9ccfd8",
        "iris": "#c4a7e7",
        "hl_low": "#2a283e",
        "hl_med": "#44415a",
        "hl_high": "#56526e",
        "accent": "#ea9a97",
        "accent_text": "#ea9a97",
        "accent_alt": "#9ccfd8",
        "osd_bg_rgba": "rgba(35, 33, 54, 0.94)",
        "mako_bg": "#2a273fEE",
        "hypr_base_rgba": "rgba(35, 33, 54, 1.0)",
        "hypr_inner_rgba": "rgba(42, 39, 63, 0.90)",
        "hypr_brightness": "0.68",
    },
    "rose-pine": {
        "name": "Rosé Pine",
        "variant": "dark",
        "ghostty": "Rose Pine",
        "vim": "rosepine",
        "base": "#191724",
        "surface": "#1f1d2e",
        "overlay": "#26233a",
        "muted": "#6e6a86",
        "subtle": "#908caa",
        "text": "#e0def4",
        "love": "#eb6f92",
        "gold": "#f6c177",
        "rose": "#ebbcba",
        "pine": "#31748f",
        "foam": "#9ccfd8",
        "iris": "#c4a7e7",
        "hl_low": "#21202e",
        "hl_med": "#403d52",
        "hl_high": "#524f67",
        "accent": "#ebbcba",
        "accent_text": "#ebbcba",
        "accent_alt": "#9ccfd8",
        "osd_bg_rgba": "rgba(25, 23, 36, 0.94)",
        "mako_bg": "#1f1d2eEE",
        "hypr_base_rgba": "rgba(25, 23, 36, 1.0)",
        "hypr_inner_rgba": "rgba(31, 29, 46, 0.90)",
        "hypr_brightness": "0.62",
    },
}


def load_config() -> dict:
    defaults = {
        "latitude": 40.71,
        "longitude": -74.01,
        "day_theme": "rose-pine-dawn",
        "night_theme": "rose-pine-moon",
        "temp_day": 6500,
        "temp_night": 4000,
        "mode": "auto",
    }
    if CONFIG_FILE.exists():
        with CONFIG_FILE.open("rb") as f:
            data = tomllib.load(f)
        defaults.update(data)
    return defaults


def set_config_mode(new_mode: str) -> None:
    if not CONFIG_FILE.exists():
        return
    text = CONFIG_FILE.read_text(encoding="utf-8")
    if re.search(r'^mode\s*=.*$', text, flags=re.MULTILINE):
        updated = re.sub(
            r'^mode\s*=.*$', f'mode = "{new_mode}"', text, flags=re.MULTILINE
        )
    else:
        updated = text.rstrip() + f'\nmode = "{new_mode}"\n'
    CONFIG_FILE.write_text(updated, encoding="utf-8")


def solar_times(now: dt.datetime, lat: float, lon: float) -> tuple[float | None, float | None]:
    """Return (sunrise_local_minutes, sunset_local_minutes) using NOAA equations."""
    day_of_year = now.timetuple().tm_yday
    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1)

    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )

    lat_rad = math.radians(lat)
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(lat_rad) * math.cos(decl))) - (
        math.tan(lat_rad) * math.tan(decl)
    )
    if cos_ha > 1.0:
        return None, None  # Polar night
    if cos_ha < -1.0:
        return 0.0, 1440.0  # Midnight sun

    ha_deg = math.degrees(math.acos(cos_ha))
    tz_offset = (now.utcoffset() or dt.timedelta()).total_seconds() / 60.0

    sunrise_min = 720.0 - 4.0 * (lon + ha_deg) - eqtime + tz_offset
    sunset_min = 720.0 - 4.0 * (lon - ha_deg) - eqtime + tz_offset
    return sunrise_min, sunset_min


def is_daytime(cfg: dict, now: dt.datetime | None = None) -> bool:
    now = now or dt.datetime.now().astimezone()
    sunrise, sunset = solar_times(now, float(cfg["latitude"]), float(cfg["longitude"]))
    if sunrise is None or sunset is None:
        return False
    cur_min = now.hour * 60.0 + now.minute + now.second / 60.0
    return sunrise <= cur_min < sunset


def format_minutes(mins: float | None) -> str:
    if mins is None:
        return "N/A"
    total = int(round(mins)) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"


def hex_bare(color: str) -> str:
    return color.lstrip("#")


def run_quiet(cmd: list[str]) -> None:
    try:
        subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass


def write_sway_theme(p: dict[str, str]) -> None:
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})
output * bg {p["base"]} solid_color

# class                 border         backgr         text        indicator    child_border
client.focused          {p["accent"]}  {p["overlay"]} {p["text"]} {p["foam"]}  {p["accent"]}
client.focused_inactive {p["hl_high"]} {p["surface"]} {p["subtle"]} {p["hl_med"]} {p["hl_med"]}
client.unfocused        {p["hl_med"]}  {p["base"]}    {p["subtle"]} {p["hl_med"]} {p["hl_med"]}
client.urgent           {p["love"]}    {p["love"]}    {p["base"]} {p["love"]}  {p["love"]}
client.placeholder      {p["hl_med"]}  {p["base"]}    {p["subtle"]} {p["base"]}  {p["hl_med"]}
client.background       {p["base"]}
"""
    (CONFIG_DIR / "sway" / "theme").write_text(content, encoding="utf-8")

    # Apply live to running Sway session without restarting Waybar/Kanshi/Autotiling.
    if os.environ.get("SWAYSOCK"):
        live_cmds = "; ".join(
            [
                f'output * bg {p["base"]} solid_color',
                f'client.focused {p["accent"]} {p["overlay"]} {p["text"]} {p["foam"]} {p["accent"]}',
                f'client.focused_inactive {p["hl_high"]} {p["surface"]} {p["subtle"]} {p["hl_med"]} {p["hl_med"]}',
                f'client.unfocused {p["hl_med"]} {p["base"]} {p["subtle"]} {p["hl_med"]} {p["hl_med"]}',
                f'client.urgent {p["love"]} {p["love"]} {p["base"]} {p["love"]} {p["love"]}',
            ]
        )
        run_quiet(["swaymsg", live_cmds])


def write_waybar_theme(p: dict[str, str]) -> None:
    content = f"""/* Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]}) */
@define-color foreground {p["text"]};
@define-color subtle {p["subtle"]};
@define-color background {p["base"]};
@define-color surface {p["surface"]};
@define-color overlay {p["overlay"]};
@define-color border_subtle {p["hl_med"]};
@define-color accent {p["accent"]};
@define-color accent_alt {p["accent_alt"]};
@define-color warning {p["gold"]};
@define-color urgent {p["love"]};
"""
    waybar_dir = CONFIG_DIR / "waybar"
    (waybar_dir / "theme.css").write_text(content, encoding="utf-8")
    style_css = waybar_dir / "style.css"
    if style_css.exists():
        # Touching style.css triggers Waybar's reload_style_on_change without flicker.
        os.utime(style_css, None)


def write_alacritty_theme(p: dict[str, str]) -> None:
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})
[colors.primary]
background = "{p["base"]}"
foreground = "{p["text"]}"
dim_foreground = "{p["subtle"]}"
bright_foreground = "{p["text"]}"

[colors.cursor]
text = "{p["text"]}"
cursor = "{p["hl_high"]}"

[colors.vi_mode_cursor]
text = "{p["text"]}"
cursor = "{p["hl_high"]}"

[colors.search.matches]
foreground = "{p["subtle"]}"
background = "{p["overlay"]}"

[colors.search.focused_match]
foreground = "{p["base"]}"
background = "{p["rose"]}"

[colors.hints.start]
foreground = "{p["subtle"]}"
background = "{p["surface"]}"

[colors.hints.end]
foreground = "{p["muted"]}"
background = "{p["surface"]}"

[colors.line_indicator]
foreground = "None"
background = "None"

[colors.footer_bar]
foreground = "{p["subtle"]}"
background = "{p["surface"]}"

[colors.selection]
text = "{p["text"]}"
background = "{p["hl_med"]}"

[colors.normal]
black = "{p["overlay"]}"
red = "{p["love"]}"
green = "{p["pine"]}"
yellow = "{p["gold"]}"
blue = "{p["foam"]}"
magenta = "{p["iris"]}"
cyan = "{p["rose"]}"
white = "{p["text"]}"

[colors.bright]
black = "{p["subtle"]}"
red = "{p["love"]}"
green = "{p["pine"]}"
yellow = "{p["gold"]}"
blue = "{p["foam"]}"
magenta = "{p["iris"]}"
cyan = "{p["rose"]}"
white = "{p["text"]}"

[colors.dim]
black = "{p["muted"]}"
red = "{p["love"]}"
green = "{p["pine"]}"
yellow = "{p["gold"]}"
blue = "{p["foam"]}"
magenta = "{p["iris"]}"
cyan = "{p["rose"]}"
white = "{p["subtle"]}"
"""
    alacritty_dir = CONFIG_DIR / "alacritty"
    (alacritty_dir / "theme.toml").write_text(content, encoding="utf-8")
    # Re-write alacritty.toml in-place to emit IN_MODIFY/IN_CLOSE_WRITE so every open
    # Alacritty window reliably reloads imported theme.toml via inotify.
    root_cfg = alacritty_dir / "alacritty.toml"
    if root_cfg.exists():
        root_cfg.write_text(root_cfg.read_text(encoding="utf-8"), encoding="utf-8")


def _foot_color_section(section: str, p: dict[str, str]) -> str:
    return f"""[{section}]
background={hex_bare(p["base"])}
foreground={hex_bare(p["text"])}
cursor={hex_bare(p["text"])} {hex_bare(p["hl_high"])}
selection-foreground={hex_bare(p["text"])}
selection-background={hex_bare(p["hl_med"])}

regular0={hex_bare(p["overlay"])}
regular1={hex_bare(p["love"])}
regular2={hex_bare(p["pine"])}
regular3={hex_bare(p["gold"])}
regular4={hex_bare(p["foam"])}
regular5={hex_bare(p["iris"])}
regular6={hex_bare(p["rose"])}
regular7={hex_bare(p["text"])}

bright0={hex_bare(p["subtle"])}
bright1={hex_bare(p["love"])}
bright2={hex_bare(p["pine"])}
bright3={hex_bare(p["gold"])}
bright4={hex_bare(p["foam"])}
bright5={hex_bare(p["iris"])}
bright6={hex_bare(p["rose"])}
bright7={hex_bare(p["text"])}

dim0={hex_bare(p["muted"])}
dim1={hex_bare(p["love"])}
dim2={hex_bare(p["pine"])}
dim3={hex_bare(p["gold"])}
dim4={hex_bare(p["foam"])}
dim5={hex_bare(p["iris"])}
dim6={hex_bare(p["rose"])}
dim7={hex_bare(p["subtle"])}

urls={hex_bare(p["iris"])}
jump-labels={hex_bare(p["base"])} {hex_bare(p["rose"])}
scrollback-indicator={hex_bare(p["base"])} {hex_bare(p["accent_alt"])}
search-box-match={hex_bare(p["base"])} {hex_bare(p["rose"])}
search-box-no-match={hex_bare(p["base"])} {hex_bare(p["love"])}
flash={hex_bare(p["gold"])}
"""


def write_foot_theme(p: dict[str, str], reload_live: bool) -> None:
    cfg = load_config()
    if p["variant"] == "light":
        light_p = p
        dark_key = cfg.get("night_theme", "rose-pine-moon")
        dark_p = PALETTES.get(dark_key, PALETTES["rose-pine-moon"])
        if dark_p["variant"] != "dark":
            dark_p = PALETTES["rose-pine-moon"]
    else:
        dark_p = p
        light_key = cfg.get("day_theme", "rose-pine-dawn")
        light_p = PALETTES.get(light_key, PALETTES["rose-pine-dawn"])
        if light_p["variant"] != "light":
            light_p = PALETTES["rose-pine-dawn"]

    content = (
        f'# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})\n'
        f'[main]\n'
        f'initial-color-theme={p["variant"]}\n\n'
        f'{_foot_color_section("colors-dark", dark_p)}\n'
        f'{_foot_color_section("colors-light", light_p)}'
    )
    foot_dir = CONFIG_DIR / "foot"
    foot_dir.mkdir(parents=True, exist_ok=True)
    (foot_dir / "theme.ini").write_text(content, encoding="utf-8")

    if reload_live:
        # SIGUSR1 switches running Foot instances/servers to [colors-dark],
        # SIGUSR2 switches them to [colors-light].
        sig = "-USR2" if p["variant"] == "light" else "-USR1"
        run_quiet(["pkill", sig, "-x", "foot"])


def write_ghostty_theme(p: dict[str, str]) -> None:
    ghostty_cfg = CONFIG_DIR / "ghostty" / "config"
    if not ghostty_cfg.exists():
        return
    text = ghostty_cfg.read_text(encoding="utf-8")
    if re.search(r"^theme\s*=.*$", text, flags=re.MULTILINE):
        updated = re.sub(
            r"^theme\s*=.*$", f'theme = {p["ghostty"]}', text, flags=re.MULTILINE
        )
    else:
        updated = text.rstrip() + f'\ntheme = {p["ghostty"]}\n'
    ghostty_cfg.write_text(updated, encoding="utf-8")


def write_rofi_theme(p: dict[str, str]) -> None:
    content = f"""/* Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]}) */
* {{
    bg:          {p["base"]};
    bg-alt:      {p["overlay"]};
    bg-surface:  {p["surface"]};
    fg:          {p["text"]};
    fg-muted:    {p["subtle"]};
    accent:      {p["accent"]};
    accent-text: {p["accent_text"]};
    accent-alt:  {p["accent_alt"]};
    urgent:      {p["love"]};
}}
"""
    rofi_dir = CONFIG_DIR / "rofi"
    rofi_dir.mkdir(parents=True, exist_ok=True)
    (rofi_dir / "colors.rasi").write_text(content, encoding="utf-8")


def write_swayosd_theme(p: dict[str, str], reload_live: bool) -> None:
    content = f"""/* Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]}) */

window#osd {{
  border-radius: 8px;
  border: 2px solid {p["accent"]};
  background: {p["osd_bg_rgba"]};
}}

window#osd #container {{
  margin: 14px 18px;
}}

window#osd image,
window#osd label {{
  color: {p["text"]};
  font-family: "PragmataPro Mono Liga", "Iosevka Nerd Font", monospace;
  font-size: 13px;
}}

window#osd progressbar:disabled,
window#osd image:disabled {{
  opacity: 0.45;
}}

window#osd progressbar,
window#osd segmentedprogress {{
  min-height: 6px;
  border-radius: 4px;
  background: transparent;
  border: none;
}}

window#osd trough,
window#osd segment {{
  min-height: inherit;
  border-radius: inherit;
  border: none;
  background: {p["hl_med"]};
}}

window#osd progress,
window#osd segment.active {{
  min-height: inherit;
  border-radius: inherit;
  border: none;
  background: {p["accent"]};
}}

window#osd segment {{
  margin-left: 6px;
}}

window#osd segment:first-child {{
  margin-left: 0;
}}
"""
    swayosd_dir = CONFIG_DIR / "swayosd"
    swayosd_dir.mkdir(parents=True, exist_ok=True)
    (swayosd_dir / "style.css").write_text(content, encoding="utf-8")
    if reload_live and os.environ.get("WAYLAND_DISPLAY"):
        launcher = SCRIPTS_DIR / "launch-swayosd.sh"
        if launcher.exists():
            if os.environ.get("SWAYSOCK"):
                run_quiet(["swaymsg", "exec", str(launcher)])
            else:
                run_quiet([str(launcher)])


def write_mako_theme(p: dict[str, str], reload_live: bool) -> None:
    icon_theme = "Papirus-Dark" if p["variant"] == "dark" else "Papirus-Light"
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})
markup=1
actions=1
on-button-left=invoke-default-action
on-button-right=dismiss
on-button-middle=exec makoctl menu -n "$id" -- rofi -dmenu -i -p "Action"

font=PragmataPro Mono Liga 12
border-color={p["accent"]}
border-size=2
border-radius=8
background-color={p["mako_bg"]}
text-color={p["text"]}
progress-color=over {p["accent"]}
padding=12
margin=12
default-timeout=5000
format=<b>%s</b> <span color="{p["subtle"]}">(%a)</span>\\n%b

icon-path=/usr/share/icons/{icon_theme}

[hidden]
format=Hidden: %h [%t]

[mode=do-not-disturb]
invisible=1

[actionable=0]
on-button-left=exec python3 "$HOME/.config/sway/scripts/focus-notification.py" "$id"

[urgency=low]
border-color={p["hl_high"]}
text-color={p["subtle"]}

[urgency=low actionable]
border-color={p["subtle"]}

[urgency=normal actionable]
border-color={p["pine"]}

[urgency=high]
border-color={p["love"]}
default-timeout=0

[urgency=high actionable]
border-color={p["iris"]}

[app-name=playerctl]
max-icon-size=96

[app-name=i3-hint]
max-icon-size=48
format=%s\\n%b
width=150
"""
    mako_dir = CONFIG_DIR / "mako"
    mako_dir.mkdir(parents=True, exist_ok=True)
    (mako_dir / "config").write_text(content, encoding="utf-8")
    if reload_live and os.environ.get("WAYLAND_DISPLAY"):
        run_quiet(["makoctl", "reload"])


def write_hyprlock_theme(p: dict[str, str]) -> None:
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})

general {{
    hide_cursor = true
    ignore_empty_input = true
}}

animations {{
    enabled = true
    bezier = linear, 1, 1, 0, 0
    animation = fadeIn, 1, 3, linear
    animation = fadeOut, 1, 2, linear
}}

background {{
    monitor =
    color = {p["hypr_base_rgba"]}
}}

label {{
    monitor =
    text = cmd[update:1000] date +"%H:%M"
    color = rgb({hex_bare(p["text"])})
    font_size = 64
    font_family = PragmataPro Mono Liga Bold
    position = 0, 120
    halign = center
    valign = center
}}

label {{
    monitor =
    text = cmd[update:60000] date +"%A, %B %-d"
    color = rgb({hex_bare(p["subtle"])})
    font_size = 16
    font_family = PragmataPro Mono Liga
    position = 0, 55
    halign = center
    valign = center
}}

input-field {{
    monitor =
    size = 360, 48
    outline_thickness = 2
    rounding = 8
    dots_size = 0.25
    dots_spacing = 0.25
    dots_center = true
    outer_color = rgb({hex_bare(p["accent"])})
    inner_color = {p["hypr_inner_rgba"]}
    font_color = rgb({hex_bare(p["text"])})
    check_color = rgb({hex_bare(p["foam"])})
    fail_color = rgb({hex_bare(p["love"])})
    fail_text = <i>$FAIL ($ATTEMPTS)</i>
    fade_on_empty = false
    placeholder_text = <span foreground="##{hex_bare(p["subtle"])}">Enter Password...</span>
    font_family = PragmataPro Mono Liga
    position = 0, -35
    halign = center
    valign = center
}}
"""
    hypr_dir = CONFIG_DIR / "hypr"
    hypr_dir.mkdir(parents=True, exist_ok=True)
    (hypr_dir / "hyprlock.conf").write_text(content, encoding="utf-8")


def write_swaylock_theme(p: dict[str, str]) -> None:
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})
ignore-empty-password
show-failed-attempts
indicator-idle-visible
indicator-radius=100
indicator-thickness=7
font=PragmataPro Mono Liga

color={hex_bare(p["base"])}
inside-color={hex_bare(p["surface"])}
inside-clear-color={hex_bare(p["overlay"])}
inside-caps-lock-color={hex_bare(p["surface"])}
inside-ver-color={hex_bare(p["surface"])}
inside-wrong-color={hex_bare(p["surface"])}

ring-color={hex_bare(p["hl_high"])}
ring-clear-color={hex_bare(p["gold"])}
ring-caps-lock-color={hex_bare(p["iris"])}
ring-ver-color={hex_bare(p["foam"])}
ring-wrong-color={hex_bare(p["love"])}

line-uses-ring
key-hl-color={hex_bare(p["accent"])}
bs-hl-color={hex_bare(p["love"])}
caps-lock-key-hl-color={hex_bare(p["iris"])}
caps-lock-bs-hl-color={hex_bare(p["love"])}
separator-color={hex_bare(p["base"])}

text-color={hex_bare(p["text"])}
text-clear-color={hex_bare(p["text"])}
text-caps-lock-color={hex_bare(p["iris"])}
text-ver-color={hex_bare(p["foam"])}
text-wrong-color={hex_bare(p["love"])}
"""
    swaylock_dir = CONFIG_DIR / "swaylock"
    swaylock_dir.mkdir(parents=True, exist_ok=True)
    (swaylock_dir / "config").write_text(content, encoding="utf-8")


def write_tmux_theme(p: dict[str, str], reload_live: bool) -> None:
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})
set -g status "on"
set -g status-justify "left"
set -g status-style "none,bg={p["surface"]},fg={p["text"]}"
set -g status-left-style "none"
set -g status-right-style "none"
set -g status-left-length "100"
set -g status-right-length "100"

set -g message-style "fg={p["text"]},bg={p["overlay"]}"
set -g message-command-style "fg={p["text"]},bg={p["overlay"]}"
set -g mode-style "fg={p["text"]},bg={p["hl_med"]}"

set -g pane-border-style "fg={p["hl_med"]}"
set -g pane-active-border-style "fg={p["accent"]}"

setw -g window-status-activity-style "none,fg={p["gold"]},bg={p["surface"]}"
setw -g window-status-separator ""
setw -g window-status-style "none,fg={p["subtle"]},bg={p["surface"]}"

set -g status-left ""
set -g status-right "#[fg={p["base"]},bg={p["accent"]},bold] %H:%M "
setw -g window-status-format "#[fg={p["subtle"]},bg={p["surface"]}] #I #W "
setw -g window-status-current-format "#[fg={p["base"]},bg={p["accent_alt"]},bold] #I #W #[default]"
"""
    tmux_dir = CONFIG_DIR / "tmux"
    if tmux_dir.exists():
        colors_file = tmux_dir / "tmuxcolors.conf"
        colors_file.write_text(content, encoding="utf-8")
        if reload_live:
            run_quiet(["tmux", "source-file", str(colors_file)])


def write_btop_theme(p: dict[str, str], reload_live: bool) -> None:
    btop_dir = CONFIG_DIR / "btop"
    if not btop_dir.exists():
        return
    themes_dir = btop_dir / "themes"
    themes_dir.mkdir(parents=True, exist_ok=True)
    content = f"""# Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})

theme[main_bg]="{p["base"]}"
theme[main_fg]="{p["text"]}"
theme[title]="{p["text"]}"
theme[hi_fg]="{p["rose"]}"
theme[selected_bg]="{p["hl_med"]}"
theme[selected_fg]="{p["text"]}"
theme[inactive_fg]="{p["muted"]}"
theme[graph_text]="{p["subtle"]}"
theme[meter_bg]="{p["hl_med"]}"
theme[proc_misc]="{p["iris"]}"

theme[cpu_box]="{p["rose"]}"
theme[mem_box]="{p["pine"]}"
theme[net_box]="{p["iris"]}"
theme[proc_box]="{p["foam"]}"
theme[div_line]="{p["hl_high"]}"

theme[temp_start]="{p["foam"]}"
theme[temp_mid]="{p["gold"]}"
theme[temp_end]="{p["love"]}"

theme[cpu_start]="{p["foam"]}"
theme[cpu_mid]="{p["iris"]}"
theme[cpu_end]="{p["love"]}"

theme[free_start]="{p["pine"]}"
theme[free_mid]="{p["foam"]}"
theme[free_end]="{p["iris"]}"

theme[cached_start]="{p["foam"]}"
theme[cached_mid]="{p["iris"]}"
theme[cached_end]="{p["rose"]}"

theme[available_start]="{p["gold"]}"
theme[available_mid]="{p["rose"]}"
theme[available_end]="{p["love"]}"

theme[used_start]="{p["love"]}"
theme[used_mid]="{p["rose"]}"
theme[used_end]="{p["gold"]}"

theme[download_start]="{p["pine"]}"
theme[download_mid]="{p["foam"]}"
theme[download_end]="{p["iris"]}"

theme[upload_start]="{p["iris"]}"
theme[upload_mid]="{p["rose"]}"
theme[upload_end]="{p["love"]}"

theme[process_start]="{p["foam"]}"
theme[process_mid]="{p["iris"]}"
theme[process_end]="{p["rose"]}"
"""
    (themes_dir / "rose-pine.theme").write_text(content, encoding="utf-8")

    btop_conf = btop_dir / "btop.conf"
    if btop_conf.exists():
        text = btop_conf.read_text(encoding="utf-8")
        if re.search(r'^color_theme\s*=.*$', text, flags=re.MULTILINE):
            updated = re.sub(
                r'^color_theme\s*=.*$',
                'color_theme = "rose-pine.theme"',
                text,
                flags=re.MULTILINE,
            )
            if updated != text:
                btop_conf.write_text(updated, encoding="utf-8")

    if reload_live:
        run_quiet(["pkill", "-USR2", "-x", "btop"])


def write_vim_theme(p: dict[str, str], reload_live: bool) -> None:
    vim_dir = HOME / ".vim"
    if not vim_dir.exists():
        return
    content = (
        f'" Auto-generated by ~/.config/theme/apply-theme.py ({p["name"]})\n'
        f'set background={p["variant"]}\n'
        f'silent! colorscheme {p["vim"]}\n'
    )
    (vim_dir / "theme.vim").write_text(content, encoding="utf-8")
    if reload_live:
        # Triggers `autocmd SigUSR1` in ~/.vim/vimrc to switch open Vim sessions live.
        run_quiet(["pkill", "-USR1", "-x", "vim"])
        run_quiet(["pkill", "-USR1", "-x", "vim.gtk3"])
        run_quiet(["pkill", "-USR1", "-x", "vim.basic"])


def write_gtk_theme(p: dict[str, str], reload_live: bool) -> None:
    is_dark = p["variant"] == "dark"
    gtk_theme = "Adwaita-dark" if is_dark else "Adwaita"
    icon_theme = "Papirus-Dark" if is_dark else "Papirus-Light"
    prefer_dark = "1" if is_dark else "0"
    color_scheme = "prefer-dark" if is_dark else "prefer-light"

    for ver in ("gtk-3.0", "gtk-4.0"):
        ini_path = CONFIG_DIR / ver / "settings.ini"
        ini_path.parent.mkdir(parents=True, exist_ok=True)
        cp = configparser.RawConfigParser()
        cp.optionxform = str
        if ini_path.exists():
            cp.read(ini_path, encoding="utf-8")
        if not cp.has_section("Settings"):
            cp.add_section("Settings")
        cp.set("Settings", "gtk-theme-name", gtk_theme)
        cp.set("Settings", "gtk-icon-theme-name", icon_theme)
        cp.set("Settings", "gtk-application-prefer-dark-theme", prefer_dark)
        with ini_path.open("w", encoding="utf-8") as f:
            cp.write(f, space_around_delimiters=False)

    if reload_live:
        run_quiet(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", color_scheme])
        run_quiet(["gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", gtk_theme])
        run_quiet(["gsettings", "set", "org.gnome.desktop.interface", "icon-theme", icon_theme])
        run_quiet(["gsettings", "set", "org.gnome.desktop.interface", "accent-color", "pink"])


def apply_theme(theme_key: str, *, reload_live: bool = True, notify: bool = False) -> None:
    if theme_key not in PALETTES:
        raise SystemExit(f"Unknown theme: {theme_key} (choices: {', '.join(PALETTES)})")

    p = PALETTES[theme_key]
    THEME_DIR.mkdir(parents=True, exist_ok=True)

    write_sway_theme(p)
    write_waybar_theme(p)
    write_alacritty_theme(p)
    write_foot_theme(p, reload_live=reload_live)
    write_ghostty_theme(p)
    write_rofi_theme(p)
    write_swayosd_theme(p, reload_live=reload_live)
    write_mako_theme(p, reload_live=reload_live)
    write_hyprlock_theme(p)
    write_swaylock_theme(p)
    write_tmux_theme(p, reload_live=reload_live)
    write_btop_theme(p, reload_live=reload_live)
    write_vim_theme(p, reload_live=reload_live)
    write_gtk_theme(p, reload_live=reload_live)

    CURRENT_FILE.write_text(
        json.dumps({"theme": theme_key, **p}, indent=2) + "\n",
        encoding="utf-8",
    )

    if notify and reload_live and os.environ.get("WAYLAND_DISPLAY"):
        icon = "weather-clear-symbolic" if p["variant"] == "light" else "weather-clear-night-symbolic"
        run_quiet(["swayosd-client", "--custom-message", p["name"], "--custom-icon", icon])


def current_theme_key() -> str | None:
    if not CURRENT_FILE.exists():
        return None
    try:
        return json.loads(CURRENT_FILE.read_text(encoding="utf-8")).get("theme")
    except (ValueError, OSError):
        return None


def desired_theme(cfg: dict) -> str:
    mode = cfg.get("mode", "auto")
    if mode != "auto" and mode in PALETTES:
        return mode
    return cfg["day_theme"] if is_daytime(cfg) else cfg["night_theme"]


def cmd_status() -> int:
    cfg = load_config()
    now = dt.datetime.now().astimezone()
    sr, ss = solar_times(now, float(cfg["latitude"]), float(cfg["longitude"]))
    phase = "day" if is_daytime(cfg, now) else "night"
    cur = current_theme_key() or "unset"
    print(f"Theme:    {cur}")
    print(f"Mode:     {cfg['mode']}")
    print(f"Phase:    {phase} (sunrise {format_minutes(sr)}, sunset {format_minutes(ss)})")
    print(f"Location: lat={cfg['latitude']}, lon={cfg['longitude']}")
    return 0


def cmd_daemon() -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))

    # Always sync on startup/reload so gsettings + XDG desktop portal match current theme.
    cfg = load_config()
    target = desired_theme(cfg)
    apply_theme(target, reload_live=True, notify=False)

    while True:
        time.sleep(60)
        cfg = load_config()
        target = desired_theme(cfg)
        if current_theme_key() != target:
            apply_theme(target, reload_live=True, notify=True)


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print("Usage: apply-theme.py {apply <theme>|auto [--force]|toggle|daemon|status}", file=sys.stderr)
        return 1

    action = args[0]
    if action == "apply":
        if len(args) < 2:
            print("Usage: apply-theme.py apply <theme> [--no-reload]", file=sys.stderr)
            return 1
        theme_key = args[1]
        reload_live = "--no-reload" not in args
        pin = "--no-pin" not in args
        if pin:
            set_config_mode(theme_key)
        apply_theme(theme_key, reload_live=reload_live, notify=reload_live)
        return 0

    if action == "auto":
        force = "--force" in args
        reload_live = "--no-reload" not in args
        set_config_mode("auto")
        cfg = load_config()
        target = desired_theme(cfg)
        if force or current_theme_key() != target:
            apply_theme(target, reload_live=reload_live, notify=reload_live)
        return 0

    if action == "toggle":
        cfg = load_config()
        cur = current_theme_key()
        target = cfg["night_theme"] if cur == cfg["day_theme"] else cfg["day_theme"]
        set_config_mode(target)
        apply_theme(target, reload_live=True, notify=True)
        return 0

    if action == "daemon":
        return cmd_daemon()

    if action == "status":
        return cmd_status()

    print(f"Unknown action: {action}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
