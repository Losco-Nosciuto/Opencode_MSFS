#!/usr/bin/env bash
# CP03.04 synthetic sandbox setup. Never points XDG paths at the real user config/data.
set -euo pipefail
: "${CP0304_SB:?set CP0304_SB to an absolute temp sandbox directory under /tmp}"
: "${CP0304_CLI:?set CP0304_CLI to the opencode-cli executable path}"
case "$CP0304_SB" in /tmp/*) ;; *) echo "refusing non-/tmp sandbox: $CP0304_SB" >&2; exit 2;; esac
HERE="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$CP0304_SB/project/.opencode/agents" "$CP0304_SB/project/.opencode/plugins/cp0304-cache" \
  "$CP0304_SB/xdg-config/opencode/agents" "$CP0304_SB/xdg-data" "$CP0304_SB/xdg-cache" "$CP0304_SB/xdg-state" "$CP0304_SB/emptyproject" "$CP0304_SB/evidence"
cp "$HERE/fixtures/agents/project/"*.md "$CP0304_SB/project/.opencode/agents/"
cp "$HERE/fixtures/agents/global/"*.md "$CP0304_SB/xdg-config/opencode/agents/"
cp "$HERE/fixtures/plugin/cp0304-cache/"* "$CP0304_SB/project/.opencode/plugins/cp0304-cache/"
cp "$HERE/fixtures/engine.py" "$CP0304_SB/engine.py"
# Copy only the selected model name from the user's read-only config into isolated temp config.
MODEL="${CP0304_MODEL:-$(python3 -B - <<'PY'
import json, pathlib, re
p=pathlib.Path.home()/'.config/opencode/opencode.jsonc'
t=p.read_text()
t=re.sub(r'//.*', '', t)
try:
 d=json.loads(t); print(d.get('model',''))
except Exception:
 m=re.search(r'"model"\s*:\s*"([^"]+)"',t); print(m.group(1) if m else '')
PY
)}"
[ -n "$MODEL" ] || { echo "set CP0304_MODEL to the already-selected OpenCode model" >&2; exit 2; }
cat > "$CP0304_SB/xdg-config/opencode/opencode.jsonc" <<JSON
{
  "\$schema": "https://opencode.ai/config.json",
  "model": "$MODEL",
  "disabled_providers": ["ollama"]
}
JSON
# Import existing credentials into isolated temp data dir without printing secrets.
if [ "${CP0304_SKIP_AUTH:-0}" != "1" ]; then
  "$CP0304_CLI" auth export 2>/dev/null | env XDG_CONFIG_HOME="$CP0304_SB/xdg-config" XDG_DATA_HOME="$CP0304_SB/xdg-data" XDG_CACHE_HOME="$CP0304_SB/xdg-cache" XDG_STATE_HOME="$CP0304_SB/xdg-state" "$CP0304_CLI" auth import --standalone >/dev/null
fi
echo "sandbox ready: $CP0304_SB (isolated XDG; delete with rm -rf when finished)"
