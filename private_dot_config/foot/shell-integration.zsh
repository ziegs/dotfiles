# Foot terminal Zsh shell integration + Ghostty-style SSH terminfo auto-sync.
# Sourced via ~/.zshrc.d/99-foot.zsh.

if [[ "${TERM:-}" == foot* ]]; then
  autoload -Uz add-zsh-hook

  # --- OSC 7: report CWD so Ctrl+Shift+N spawns a new Foot window in the same directory ---
  _foot_osc7_cwd() {
    emulate -L zsh
    setopt nomultibyte
    local LC_ALL=C
    local dir="$PWD"
    local encoded=""
    local i ch hex
    for (( i = 1; i <= ${#dir}; i++ )); do
      ch="${dir[i]}"
      case "$ch" in
        [-/:_.!\'\(\)~[:alnum:]] ) encoded+="$ch" ;;
        * ) printf -v hex '%%%02X' "'$ch"; encoded+="$hex" ;;
      esac
    done
    printf '\e]7;file://%s%s\e\\' "${HOST}" "${encoded}"
  }

  # --- OSC 133: semantic prompt marks for Ctrl+Shift+Z/X prompt jumping & Ctrl+Shift+G pipe-command-output ---
  typeset -gi _foot_cmd_executed=0
  typeset -gi _foot_osc7_initialized=0

  _foot_osc133_precmd() {
    local last_status=$?
    if (( _foot_cmd_executed )); then
      printf '\e]133;D;%d\e\\' "$last_status"
      _foot_cmd_executed=0
    fi
    # Emit initial OSC 7 on first precmd rather than at source time so Powerlevel10k
    # instant prompt (verbose mode) sees zero console output during zsh startup.
    if (( ! _foot_osc7_initialized )); then
      _foot_osc7_cwd
      _foot_osc7_initialized=1
    fi
    printf '\e]133;A\e\\'
  }

  _foot_osc133_preexec() {
    _foot_cmd_executed=1
    printf '\e]133;C\e\\'
  }

  add-zsh-hook chpwd _foot_osc7_cwd
  add-zsh-hook precmd _foot_osc133_precmd
  add-zsh-hook preexec _foot_osc133_preexec

  # --- Ghostty-style automatic SSH terminfo sync for Foot ---
  # Ensures remote hosts have the `foot` terminfo entry (installing into ~/.terminfo
  # once per host via a shared ControlMaster socket so you only authenticate once).
  # Falls back to TERM=xterm-256color if `tic` is unavailable or ~/.terminfo is not writable.
  # Set FOOT_SSH_TERMINFO=0 to disable temporarily.
  ssh() {
    if [[ "${TERM:-}" != foot* || "${FOOT_SSH_TERMINFO:-1}" == "0" || ! -t 0 || ! -t 1 ]]; then
      command ssh "$@"
      return $?
    fi

    # Parse OpenSSH options so we only probe actual connections and never forward
    # ports/commands/backgrounding during the one-time terminfo check.
    local -a conn_opts=()
    local dest=""
    local arg next_takes_arg=0
    local i=1
    while (( i <= $# )); do
      arg="${argv[i]}"
      if (( next_takes_arg )); then
        conn_opts+=("$arg")
        next_takes_arg=0
        (( i++ ))
        continue
      fi

      case "$arg" in
        --)
          (( i++ ))
          if (( i <= $# )); then
            dest="${argv[i]}"
          fi
          break
          ;;
        -[VGQONfW]* )
          # Query, version, control, no-command, or stdio-forward invocations: pass through untouched.
          command ssh "$@"
          return $?
          ;;
        -[LRDew])
          # Skip option + its argument for the terminfo pre-flight.
          (( i += 2 ))
          continue
          ;;
        -[LRDew]*)
          (( i++ ))
          continue
          ;;
        -[BbcEFIiJlmoPpS])
          conn_opts+=("$arg")
          next_takes_arg=1
          (( i++ ))
          continue
          ;;
        -[BbcEFIiJlmoPpS]*)
          conn_opts+=("$arg")
          (( i++ ))
          continue
          ;;
        -*)
          # Keep other single/bundled boolean flags that are safe, strip -M/-T/-t/-n/-s.
          local cleaned="${arg//[MTtns]/}"
          [[ "$cleaned" != "-" ]] && conn_opts+=("$cleaned")
          (( i++ ))
          continue
          ;;
        *)
          dest="$arg"
          break
          ;;
      esac
    done

    if [[ -z "$dest" ]]; then
      command ssh "$@"
      return $?
    fi

    # Ask OpenSSH itself for the resolved user@hostname:port and ControlPath.
    local resolved
    resolved="$(command ssh -G "${conn_opts[@]}" -- "$dest" 2>/dev/null)" || {
      command ssh "$@"
      return $?
    }

    local r_user r_host r_port r_ctrlpath r_ctrlmaster
    r_user="$(awk '$1 == "user" { print $2; exit }' <<< "$resolved")"
    r_host="$(awk '$1 == "hostname" { print $2; exit }' <<< "$resolved")"
    r_port="$(awk '$1 == "port" { print $2; exit }' <<< "$resolved")"
    r_ctrlpath="$(awk '$1 == "controlpath" { print $2; exit }' <<< "$resolved")"
    r_ctrlmaster="$(awk '$1 == "controlmaster" { print $2; exit }' <<< "$resolved")"

    if [[ -z "$r_host" ]]; then
      command ssh "$@"
      return $?
    fi

    local host_key="${r_user}@${r_host}:${r_port}"
    local cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/foot"
    local cache_file="${cache_dir}/ssh-terminfo-hosts"

    if [[ -r "$cache_file" ]] && grep -Fqx -- "$host_key" "$cache_file"; then
      command ssh "$@"
      return $?
    fi

    local term_info
    term_info="$(infocmp -x "$TERM" 2>/dev/null)" || {
      TERM=xterm-256color command ssh "$@"
      return $?
    }

    # Reuse an existing ControlMaster/ControlPath if configured; otherwise enable a
    # short-lived ControlMaster socket so the real ssh session won't re-prompt for auth.
    local -a mux_opts=()
    if [[ -z "$r_ctrlpath" || "$r_ctrlpath" == "none" ]]; then
      local sock_dir="${XDG_RUNTIME_DIR:-/tmp}"
      mux_opts=(
        -o ControlMaster=auto
        -o "ControlPath=${sock_dir}/foot-ssh-%C.sock"
        -o ControlPersist=15s
      )
    elif [[ -z "$r_ctrlmaster" || "$r_ctrlmaster" == "no" || "$r_ctrlmaster" == "false" ]]; then
      mux_opts=(
        -o ControlMaster=auto
        -o ControlPersist=15s
      )
    fi

    local remote_cmd="sh -c 'if infocmp \"\$1\" >/dev/null 2>&1; then exit 0; elif command -v tic >/dev/null 2>&1; then mkdir -p \"\$HOME/.terminfo\" && tic -x -o \"\$HOME/.terminfo\" - >/dev/null 2>&1; else exit 2; fi' _ '${TERM}'"

    local rc=0
    printf '%s\n' "$term_info" | command ssh \
      -T \
      -o ClearAllForwardings=yes \
      -o RequestTTY=no \
      -o RemoteCommand=none \
      "${mux_opts[@]}" \
      "${conn_opts[@]}" \
      -- "$dest" \
      "$remote_cmd" >/dev/null || rc=$?

    if (( rc == 0 )); then
      mkdir -p "$cache_dir"
      printf '%s\n' "$host_key" >> "$cache_file"
      command ssh "${mux_opts[@]}" "$@"
      return $?
    elif (( rc == 255 )); then
      # Transport or authentication error — don't prompt a second time; let ssh report cleanly.
      return 255
    else
      # Remote lacked `tic` or couldn't write ~/.terminfo; fall back gracefully.
      TERM=xterm-256color command ssh "${mux_opts[@]}" "$@"
      return $?
    fi
  }
fi
