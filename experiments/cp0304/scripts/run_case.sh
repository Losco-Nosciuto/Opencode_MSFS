#!/usr/bin/env bash
# Run one synthetic case. Usage: CP0304_SB=/tmp/... CP0304_CLI=... run_case.sh name workdir agent prompt [extra flags...]
set -u
[ $# -ge 4 ] || { echo "usage: $0 name workdir agent prompt [extra flags...]" >&2; exit 2; }
name="$1"; workdir="$2"; agent="$3"; prompt="$4"; shift 4
: "${CP0304_SB:?set CP0304_SB}" "${CP0304_CLI:?set CP0304_CLI}"
cd "$workdir" || exit 1
export XDG_CONFIG_HOME="$CP0304_SB/xdg-config" XDG_DATA_HOME="$CP0304_SB/xdg-data" XDG_CACHE_HOME="$CP0304_SB/xdg-cache" XDG_STATE_HOME="$CP0304_SB/xdg-state"
export CP0304_ENGINE="$CP0304_SB/engine.py" CP0304_STATE="$CP0304_SB/engine-state.json" CP0304_HOOK_LOG="$CP0304_SB/hook.log"
timeout 150s "$CP0304_CLI" --standalone run --agent "$agent" --format json --title "cp0304-$name" "$@" "$prompt" > "$CP0304_SB/evidence/$name.jsonl" 2> "$CP0304_SB/evidence/$name.err"
echo "$name exit=$?"
