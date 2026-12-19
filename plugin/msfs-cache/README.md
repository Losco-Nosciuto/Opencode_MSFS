# MSFS Cache OpenCode V2 Plugin

Thin OpenCode V2 adapter over the single authoritative Python engine. The
plugin contains no cache, patch, legacy, journal, validation, contract or
identifier logic: at `setup` it loads the tool manifest/JSON Schemas and
capability policy from `python -m msfs_engine schema tools`, asserts runtime
permissions, checks the runtime session chain, and invokes the engine through
asynchronous child processes with structured stdin/stdout.

## Files

- `index.ts` — OpenCode V2 `Plugin.define` entrypoint.
- `runtime.mjs` — async engine runner, manifest loader, runtime chain guard,
  cancellation/timeout handling, hook/ledger adapter.
- `permission-profiles.json` — generated from `msfs_engine.tooling` for M6
  agent-profile application; original agents are not modified in M5.
- `tests/runtime.test.mjs` — deterministic Node runtime/guard/ledger tests.

## Runtime configuration (environment, no hardcoded user paths)

- `MSFS_ENGINE_ROOT` — repository/package root containing `msfs_engine` (if
  omitted, the plugin searches upward from its own directory).
- `MSFS_ENGINE_CONFIG` — engine JSON configuration (cache copy, state/journal/
  backup/artifact paths, feature flags `cache_apply_ordinary` and
  `cache_apply_structural` for apply tools).
- `MSFS_ENGINE_PYTHON` — Python executable (default `python3` on POSIX,
  `python` on Windows).
- `MSFS_ENGINE_TIMEOUT_MS` (default 30000), `MSFS_ENGINE_SETUP_TIMEOUT_MS`
  (default 10000), `MSFS_ENGINE_LEDGER_TIMEOUT_MS` (default 5000).

Install by copying this directory to `<project>/.opencode/plugins/msfs-cache/`.
The Python CLI remains independently usable for administration and tests.

## Tools and capability actions

The normative catalog lives in `msfs_engine/tooling.py` (`schema tools`).
Tool names are unprefixed (`cache_lookup`, `cache_apply_ordinary`,
`cache_apply_structural`, `result_submit`, ...); permission actions use the
approved `msfs_*` names (`msfs_cache_lookup`, `msfs_result_submit`,
`msfs_cache_apply_ordinary`, `msfs_cache_apply_structural`,
`msfs_authority_register`, ...). Matrix constraints enforced by manifest policy:

- `cache_lookup` / `entry_get`: `msfs_cache_lookup` for Orchestrator, Updater,
  Planner, Research, Source Scout and Writer; denied for Triage/`general`.
- Ordinary apply: `msfs_cache_apply_ordinary`, Writer only, chain
  `Writer <- Updater <- Orchestrator`.
- Structural apply: `msfs_cache_apply_structural`, Updater only, chain
  `Updater <- Orchestrator` plus a valid one-use local human approval record.
- Contract-A authority registration: `msfs_authority_register`, Updater only
  (direct root or under Orchestrator); Research/Scout cannot register authority.
- Result submission: `msfs_result_submit`, Research (`research-result`) and
  Scout (`scout-result`).
- Recovery/authority diagnostics/recovery remain role/chain constrained; `general`
  and Triage receive deny rules for all cache plugin actions.

`ctx.permission.assert` runs before the guard and engine. Runtime identity comes
only from `context.sessionID/agent/messageID/id` and `ctx.session.get`; fields
from model input (`claimedAgent`, etc.) are ignored. JSON Schema visibility is
not treated as hiding: the guard/engine remain fail-closed if a tool is visible.

## Structural consent

No plugin tool approves consent. A structural call without a valid local record
returns `E_APPROVAL_REQUIRED` with `pendingId` and canonical digest. The human
runs the local interactive CLI outside agent tools:

```sh
python3 -m msfs_engine consent approve --config <config> --pending-id <pendingId>
```

The prompt shows the summary/digest and requires the exact phrase
`APPROVE <digest[:12]>` on a real TTY. `--auto` and non-interactive stdin fail
closed (`E_APPROVAL_NONINTERACTIVE`). The consent CLI verifies cache identity
binding before mutating the approval record.

## Manual TUI/Desktop verification procedure

1. Use a temporary profile/sandbox copy of a cache and a separate XDG
   config/data/state tree; never point at the operational cache or global
   configuration.
2. Install this plugin in the sandbox project and configure synthetic role
   agents with the M6 profiles from `permission-profiles.json`.
3. Verify plugin load/tool visibility for each role and attempt an unauthorized
   action: expect structured `Permission denied: msfs_*` or `E_CALLER_*`.
4. For a structural synthetic request, verify the dialog/approval path is not
   satisfied by `--auto` or non-interactive run; if the runtime cannot reliably
   distinguish human confirmation, use the local CLI TTY fallback above and keep
   the TUI/Desktop path marked UNVERIFIED.
5. Record sanitized screenshots/logs and remove the sandbox afterwards.
