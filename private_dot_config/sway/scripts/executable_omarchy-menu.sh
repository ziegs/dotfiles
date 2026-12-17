#!/usr/bin/env bash
# Omarchy-style nested control & system menu for Sway + Rofi 2.0 (Wayland).
# Usage: omarchy-menu.sh [main|style|system|power|toggle|capture|displays|config]

set -u

SCRIPTS="${HOME}/.config/sway/scripts"
THEME_SCRIPT="${HOME}/.config/theme/apply-theme.py"
THEME_CFG="${HOME}/.config/theme/config.toml"
EDITOR_CMD="${EDITOR:-vim}"

rofi_menu() {
    local prompt="$1"
    shift
    printf '%s\n' "$@" | rofi -dmenu -i -p "$prompt" \
        -theme-str 'window { width: 460px; } listview { lines: 12; }'
}

notify_osd() {
    local msg="$1"
    local icon="${2:-dialog-information-symbolic}"
    if pgrep -x swayosd-server >/dev/null 2>&1; then
        swayosd-client --custom-message "$msg" --custom-icon "$icon" >/dev/null 2>&1 || true
    else
        notify-send "Sway" "$msg"
    fi
}

open_in_editor() {
    local target="$1"
    "${SCRIPTS}/launch-tui.sh" --tiled --title "Edit $(basename "$target")" "$EDITOR_CMD" "$target"
}

show_style_menu() {
    local status_info mode cur choice
    status_info="$(python3 "$THEME_SCRIPT" status 2>/dev/null || true)"
    cur="$(awk '/^Theme:/ {print $2}' <<<"$status_info")"
    mode="$(awk '/^Mode:/ {print $2}' <<<"$status_info")"

    local m_auto="" m_dawn="" m_moon="" m_main=""
    [[ "$mode" == "auto" ]] && m_auto="  [active]"
    [[ "$mode" != "auto" && "$cur" == "rose-pine-dawn" ]] && m_dawn="  [active]"
    [[ "$mode" != "auto" && "$cur" == "rose-pine-moon" ]] && m_moon="  [active]"
    [[ "$mode" != "auto" && "$cur" == "rose-pine" ]] && m_main="  [active]"

    choice="$(rofi_menu "Style (${cur:-unset})" \
        "󰔎  Auto (Sunrise / Sunset)${m_auto}" \
        "󰖨  Rosé Pine Dawn  (Light)${m_dawn}" \
        "󰖔  Rosé Pine Moon  (Dark)${m_moon}" \
        "󰽥  Rosé Pine Main  (Deep Dark)${m_main}" \
        "󰍐  Edit Location & Solar Schedule" \
        "󰁍  Back")" || return 0

    case "$choice" in
        *Auto*)
            python3 "$THEME_SCRIPT" auto --force
            "${SCRIPTS}/nightlight.sh" auto 1
            ;;
        *Dawn*)
            python3 "$THEME_SCRIPT" apply rose-pine-dawn
            ;;
        *Moon*)
            python3 "$THEME_SCRIPT" apply rose-pine-moon
            ;;
        *Main*)
            python3 "$THEME_SCRIPT" apply rose-pine
            ;;
        *"Edit Location"*)
            open_in_editor "$THEME_CFG"
            ;;
        *Back)
            show_main_menu
            ;;
    esac
}

show_system_menu() {
    local choice
    choice="$(rofi_menu "System" \
        "󰌾  Lock" \
        "󰒲  Suspend" \
        "󰑓  Reload Sway" \
        "󰀻  Restart Waybar" \
        "󰍃  Logout" \
        "󰜉  Reboot" \
        "󰐥  Shutdown")" || return 0

    case "$choice" in
        *Lock)             exec "${HOME}/.config/sway/lock.sh" ;;
        *Suspend)          "${HOME}/.config/sway/lock.sh" && systemctl suspend ;;
        *"Reload Sway")    swaymsg reload && notify_osd "Sway Reloaded" "view-refresh-symbolic" ;;
        *"Restart Waybar") "${SCRIPTS}/launch-waybar.sh" ;;
        *Logout)           swaymsg exit ;;
        *Reboot)           systemctl reboot ;;
        *Shutdown)         systemctl poweroff ;;
    esac
}

show_toggle_menu() {
    local dnd_state autotile_state night_state idle_state choice

    if makoctl mode 2>/dev/null | grep -qx 'do-not-disturb'; then
        dnd_state="ON"
    else
        dnd_state="OFF"
    fi

    if pgrep -f '[s]way/scripts/autotiling.py' >/dev/null 2>&1; then
        autotile_state="ON"
    else
        autotile_state="OFF"
    fi

    night_state="$("${SCRIPTS}/nightlight.sh" status)"

    if pgrep -x swayidle >/dev/null 2>&1; then
        idle_state="ON"
    else
        idle_state="OFF"
    fi

    choice="$(rofi_menu "Toggles" \
        "󰀻  Waybar (Show / Hide)" \
        "󰖔  Night Light     [${night_state}]" \
        "󰂛  Do Not Disturb  [${dnd_state}]" \
        "󰕰  Autotiling      [${autotile_state}]" \
        "󰅶  Idle Lock       [${idle_state}]" \
        "󰁍  Back")" || return 0

    case "$choice" in
        *Waybar*)
            pkill -SIGUSR1 waybar 2>/dev/null || "${SCRIPTS}/launch-waybar.sh"
            ;;
        *"Night Light"*)
            "${SCRIPTS}/nightlight.sh" toggle
            ;;
        *"Do Not Disturb"*)
            makoctl mode -t do-not-disturb >/dev/null 2>&1 || true
            pkill -RTMIN+9 waybar 2>/dev/null || true
            if makoctl mode 2>/dev/null | grep -qx 'do-not-disturb'; then
                notify_osd "Do Not Disturb On" "notifications-disabled-symbolic"
            else
                notify_osd "Do Not Disturb Off" "preferences-system-notifications-symbolic"
            fi
            ;;
        *Autotiling*)
            if pgrep -f '[s]way/scripts/autotiling.py' >/dev/null 2>&1; then
                pkill -f '[s]way/scripts/autotiling.py' || true
                notify_osd "Autotiling Off (Manual)" "view-grid-symbolic"
            else
                nohup "${SCRIPTS}/launch-autotiling.sh" >/dev/null 2>&1 </dev/null &
                disown
                notify_osd "Autotiling On (Dwindle)" "view-grid-symbolic"
            fi
            ;;
        *"Idle Lock"*)
            if pgrep -x swayidle >/dev/null 2>&1; then
                pkill -x swayidle || true
                pkill -RTMIN+10 waybar 2>/dev/null || true
                notify_osd "Idle Lock Paused" "caffeine-cup-full"
            else
                nohup swayidle -w \
                    timeout 300 "${HOME}/.config/sway/lock.sh" \
                    timeout 600 'swaymsg "output * power off"' resume 'swaymsg "output * power on"' \
                    before-sleep "${HOME}/.config/sway/lock.sh" \
                    >/dev/null 2>&1 </dev/null &
                disown
                sleep 0.1
                pkill -RTMIN+10 waybar 2>/dev/null || true
                notify_osd "Idle Lock Enabled" "system-lock-screen-symbolic"
            fi
            ;;
        *Back)
            show_main_menu
            ;;
    esac
}

show_capture_menu() {
    local choice rec_label out_file geom
    if pgrep -x wf-recorder >/dev/null 2>&1; then
        rec_label="󰻂  Stop Screen Recording"
    else
        rec_label="󰻂  Start Screen Recording"
    fi

    choice="$(rofi_menu "Capture" \
        "󰩭  Screenshot Area (Copy)" \
        "󰏫  Screenshot Area (Annotate)" \
        "󰄀  Screenshot Area (Save + Copy)" \
        "󰖯  Screenshot Active Window (Copy)" \
        "󰍹  Screenshot Monitor (Copy)" \
        "󰈊  Color Picker" \
        "$rec_label" \
        "󰁍  Back")" || return 0

    case "$choice" in
        *"Area (Copy)"*)
            grimshot --notify copy area
            ;;
        *"Area (Annotate)"*)
            geom="$(slurp)" || return 0
            grim -g "$geom" - | swappy -f -
            ;;
        *"Area (Save + Copy)"*)
            mkdir -p "${HOME}/Pictures/Screenshots"
            out_file="${HOME}/Pictures/Screenshots/screenshot-$(date +%Y%m%d-%H%M%S).png"
            grimshot --notify savecopy area "$out_file"
            ;;
        *"Active Window"*)
            grimshot --notify copy active
            ;;
        *Monitor*)
            grimshot --notify copy output
            ;;
        *"Color Picker"*)
            local color
            color="$(hyprpicker -a 2>/dev/null || true)"
            [[ -n "$color" ]] && notify-send "Color Picked" "${color} copied to clipboard"
            ;;
        *"Screen Recording"*)
            "${SCRIPTS}/screenrecord.sh"
            ;;
        *Back)
            show_main_menu
            ;;
    esac
}

show_config_menu() {
    local choice
    choice="$(rofi_menu "Config" \
        "󰏘  Theme & Solar Location" \
        "󰌌  Sway Keybindings" \
        "󰒓  Sway Startup (exec)" \
        "󰏘  Sway Appearance" \
        "󰖯  Sway Window Rules" \
        "󰌌  Sway Input / Keyboards" \
        "󰀻  Waybar Config" \
        "󰌜  Waybar Style" \
        "󰍹  Kanshi Displays" \
        "󰁍  Back")" || return 0

    case "$choice" in
        *"Theme & Solar"*)     open_in_editor "$THEME_CFG" ;;
        *"Sway Keybindings")   open_in_editor "${HOME}/.config/sway/config.d/bindings" ;;
        *"Sway Startup"*)      open_in_editor "${HOME}/.config/sway/config.d/exec" ;;
        *"Sway Appearance")    open_in_editor "${HOME}/.config/sway/config.d/appearance" ;;
        *"Sway Window Rules")  open_in_editor "${HOME}/.config/sway/config.d/window_rules" ;;
        *"Sway Input"*)        open_in_editor "${HOME}/.config/sway/config.d/input" ;;
        *"Waybar Config")      open_in_editor "${HOME}/.config/waybar/config.jsonc" ;;
        *"Waybar Style")       open_in_editor "${HOME}/.config/waybar/style.css" ;;
        *"Kanshi Displays")    open_in_editor "${HOME}/.config/kanshi/config" ;;
        *Back)                 show_main_menu ;;
    esac
}

show_main_menu() {
    local choice
    choice="$(rofi_menu "Omarchy" \
        "󰀻  Apps" \
        "󰌌  Keybindings" \
        "󰏘  Style" \
        "󰔎  Toggles" \
        "󰄀  Capture" \
        "󰅌  Clipboard" \
        "󰕾  Audio" \
        "󰖩  Network" \
        "󰂯  Bluetooth" \
        "󰍹  Displays" \
        "󰒓  Config" \
        "󰐥  System")" || return 0

    case "$choice" in
        *Apps)        exec rofi -show drun -show-icons ;;
        *Keybindings) exec python3 "${SCRIPTS}/keybindings.py" ;;
        *Style)       show_style_menu ;;
        *Toggles)     show_toggle_menu ;;
        *Capture)     show_capture_menu ;;
        *Clipboard)   exec "${SCRIPTS}/clipboard.sh" ;;
        *Audio)       exec "${SCRIPTS}/launch-tui.sh" --class Wiremix --title Audio wiremix ;;
        *Network)     exec "${SCRIPTS}/launch-tui.sh" --class Nmtui --title Network nmtui ;;
        *Bluetooth)   exec blueman-manager ;;
        *Displays)    exec python3 "${SCRIPTS}/displays.py" ;;
        *Config)      show_config_menu ;;
        *System)      show_system_menu ;;
    esac
}

case "${1:-main}" in
    main)         show_main_menu ;;
    style|theme)  show_style_menu ;;
    system|power) show_system_menu ;;
    toggle)       show_toggle_menu ;;
    capture)      show_capture_menu ;;
    displays)     exec python3 "${SCRIPTS}/displays.py" ;;
    config)       show_config_menu ;;
    *)
        echo "Usage: $0 [main|style|system|power|toggle|capture|displays|config]" >&2
        exit 1
        ;;
esac
