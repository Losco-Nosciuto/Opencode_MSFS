# CP03.04 — Synthetic Runtime Validation Sandbox (not product code)

These fixtures are isolated, non-destructive tests of OpenCode V2 runtime capabilities. They are not imported by OpenCode, agents, utilities or the cache pipeline.

Setup (outside the repository; requires explicit user authorization for runtime tests):

```sh
export CP0304_SB=/tmp/opencode/cp0304-manual
export CP0304_CLI="$HOME/.local/share/rune-opencode.stable/cli/2.6.3-x64-ad17f7241abb/opencode-cli"
experiments/cp0304/scripts/setup_sandbox.sh
```

`setup_sandbox.sh` refuses non-`/tmp` paths, copies fixtures into the sandbox, selects the same model name already configured in the user's read-only OpenCode config, and imports existing credentials only into the isolated `XDG_DATA_HOME` using `opencode-cli auth import --standalone` without printing them. It never edits the real global config or agents. Delete the sandbox with `rm -rf "$CP0304_SB"` after use.

Example:

```sh
CP0304_SB=/tmp/opencode/cp0304-manual CP0304_CLI="$CP0304_CLI" \
  experiments/cp0304/scripts/run_case.sh smoke /tmp/opencode/cp0304-manual/project sandbox-orch "Reply exactly ORCH_OK"
```

Fixtures:
- `fixtures/agents/project/` — synthetic fake agents used for permissions, nested delegation, question, Build/general delegation, model inheritance and synthetic tool tests.
- `fixtures/agents/global/` — isolated-global fake agents for precedence tests.
- `fixtures/plugin/cp0304-cache/` — thin OpenCode V2 plugin (JSON Schema inputs, permission assertions, Python stub invocation, optional execute.before hook for deterministic counting).
- `fixtures/engine.py` — synthetic Python engine stub; no cache/product access, counts calls per agent in `CP0304_STATE`, simulated error for `cs_force_error`.
- `fixtures/reference-summary.json` — sanitized session/model facts from the validation run (no credentials or transcript text).

The tests require a live model invocation through the user's existing OpenCode provider selection; they do not change provider/model configuration. The plugin is intentionally synthetic and must not be promoted into product code without a separate implementation phase.
