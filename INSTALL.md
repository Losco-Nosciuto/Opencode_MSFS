# OpenCode MSFS — Installation, Configuration, Update and Rollback

OpenCode MSFS ships a primary orchestrator (`OpenCode MSFS`), six specialist
subagents (Cache Updater, Cache Writer, Research, Source Scout, Planner,
Triage), a thin OpenCode V2 plugin, a deterministic Python engine and the
knowledge-cache resources. The installer removes manual editing of Python,
plugin sources or agent prompts.

> **Verification status:** the installer, configuration, plugin loading and
> tests are verified on Linux. Path/Wine/Steam logic is unit-tested; real
> Windows execution and the TUI/Desktop agent selector/dialogs remain
> **UNVERIFIED** until the manual procedure at the end of this document is run
> by the Product Owner.

## 1. Requirements

- **OpenCode V2** with an effective CLI executable.
  - On Linux a desktop installation may expose a separate launcher (for
    example `/usr/bin/opencode`) that is **not** the CLI. The installer probes
    `--help`/`--version`, rejects the desktop launcher, checks `opencode-cli`
    on `PATH` and standard local CLI locations, and accepts an explicit
    `--opencode-cli /path/to/opencode-cli`.
  - Multiple CLI candidates must be selected explicitly with `--opencode-cli`.
- **Python 3.10+** (the running interpreter is used by default; override with
  `--python PATH`). The installer validates the interpreter and engine
  reachability. A `.py`/`py -3` launcher is not guessed silently: invoke the
  installer with an explicit Python 3.10+ interpreter if needed.
- **MSFS 2024 SDK (optional for a partial install):** SDK Core path, local
  `Documentation` (with `public/`), `Samples`, and `version.txt` are reported
  separately. The SDK Core version is never used to infer that local
  documentation or samples are current. Installing/updating the SDK,
  Documentation or Samples is out of scope (future standalone SDK Manager).
- No third-party Python packages are required by the installer, engine or
  plugin; the plugin runs inside OpenCode V2's runtime.

## 2. Canonical interfaces

The engine CLI is the canonical deterministic interface and always emits one
JSON object:

```sh
python -m msfs_engine install [options]
python -m msfs_engine install-health
python -m msfs_engine rollback [--backup-id bk_0001] [--dry-run]
python -m msfs_engine uninstall [--component agents|plugin|config|runtime|data ...] [--dry-run]
```

The legacy entry point `utilities/install_agents.py` is a thin wrapper over the
same implementation and keeps the historic flags (`--repo`, `--agents-dir`,
`--sdk`, `--yes`, `--dry-run`) plus the common new options. It prints a concise
human summary.

### Install options (most useful)

| Option | Purpose |
|---|---|
| `--repo PATH` | OpenCode MSFS checkout/source root containing `msfs_engine`, `custom agent`, `plugin/msfs-cache`, `utilities` and the distributed cache. Default: this checkout. |
| `--opencode-cli PATH` | Effective OpenCode V2 CLI executable. |
| `--opencode-config-dir PATH` | OpenCode global config directory (default `$XDG_CONFIG_HOME/opencode` or `~/.config/opencode`; Windows uses `%USERPROFILE%/.config/opencode`). |
| `--agents-dir PATH` | Legacy override; when no config dir is given the parent directory is used as the config root. |
| `--plugin-dir PATH` | Override plugin install directory (default `<config-dir>/plugins/msfs-cache`). |
| `--python PATH` | Python 3.10+ interpreter recorded for the engine/plugin. |
| `--sdk PATH` | MSFS SDK root (native path or Windows drive path). |
| `--wine-prefix PATH` | Wine/Proton prefix required when using a Windows SDK path on Linux. |
| `--docs PATH`, `--samples PATH` | Separate local Documentation/Samples directory paths (native or Windows paths under the prefix). |
| `--cache PATH` | Existing user cache to preserve/use or new path; never overwrites the distributed cache. |
| `--data-dir PATH` | Central user data directory (default `<config-dir>/msfs-cache/user`). |
| `--mode standard|development` | `standard` (default) deploys a self-contained managed runtime under `msfs-cache/runtime/`; `development` explicitly links the source checkout for development. |
| `--dry-run` | Validate and preview without creating directories, backups or files. |
| `--yes`, `--non-interactive` | Non-interactive operation (also automatic when stdin is not a TTY). |
| `--interactive` | Simple text setup UI (prompts are shown only on a TTY). |
| `--require-sdk` | Fail if no SDK root is configured or detected. |

### Simple interactive UI

`python -m msfs_engine install --interactive` (or the legacy wrapper from a
TTY) prompts for: config directory, OpenCode CLI selection/override, Python
interpreter, optional SDK candidate/root, optional Wine prefix and separate
Docs/Samples paths, optional user-cache path, shows the planned create/update/
delete actions and asks for `y/N` confirmation. Non-TTY `--interactive` fails
closed with `E_INSTALL_NONINTERACTIVE`.

## 3. Installed layout and central configuration

All paths below are under the selected OpenCode config directory:

- `agents/` — the seven custom agents (`OpenCode MSFS.md` plus the six existing
  specialists). Frontmatter, modes, steps and permissions are preserved;
  `{{REPO}}`/`{{SDK}}` placeholders and path separators are resolved for the
  target platform. The configured staging root (`{{STAGING}}`, rendered from
  `paths.staging`) appears as read/diagnostic context only: the engine-owned
  `ingest_recover` workflow invokes the canonical shaping utilities, owns the
  atomic inventory, IDs, candidate snapshots, receipt/disposition
  reconciliation and safe cleanup, so shaping/inventory/checkpoint artifacts
  go to the centralized user staging area and never into the managed runtime.
  The Updater has no shell allowlist for utilities and cannot edit inventory
  JSON directly. The shaping utilities create missing output parent
  directories. Triage stays byte-identical. When separate Documentation/Samples
  paths are outside the SDK root, only the necessary additional
  read/external-directory allow rules are added to the role frontmatter.
- `plugins/msfs-cache/` — native V2 plugin directory (`package.json`,
  `index.ts`, `runtime.mjs`, `permission-profiles.json`, `README.md`) plus a
  generated `install.json` pointer containing `engineRoot`, `engineConfig` and
  `python`. Environment variables (`MSFS_ENGINE_ROOT`, `MSFS_ENGINE_CONFIG`,
  `MSFS_ENGINE_PYTHON`) still override the pointer when set.
- `msfs-cache/runtime/` — in standard mode, a self-contained managed copy of
  the authoritative Python runtime: `msfs_engine/` (including
  `data/legacy_registry.json`), `utilities/MSFS2024_informations.guide.json`
  and the three canonical shaping utilities bundled for the engine workflow
  and legacy utility use (`declog_chat.py`, `declogger_FS2020_manualonly.py`,
  `split_extracts.py`).
  Plugin pointer, installed agents' `{{REPO}}` paths and health checks all use
  this directory; the original source checkout may be moved or removed after
  installation. In explicit `--mode development`, no runtime copy is created:
  pointer/agents link the source checkout recorded in the manifest.
- `msfs-cache/engine.json` — centralized M1 engine configuration with paths
  for cache, staging, state, journal, backup, artifacts and logs, SDK settings
  (including optional `documentation_root`/`samples_root`) and feature flags.
- `msfs-cache/installation.json` — installer manifest owned by OpenCode MSFS:
  install mode, source origin, managed runtime path/version, components, file
  hashes (runtime/agents/plugin/config), detected runtime/CLI/SDK summary.
  Runtime/agent/plugin hashes are immutable integrity checks; the mutable user
  `engine.json` is validated by schema, path coherence and preconditions rather
  than rejected solely because a legitimate feature-flag edit changed its hash.
- `msfs-cache/install-backups/bk_NNNN/` — transaction backups and
  `transaction.json` used by rollback/recovery.
- `msfs-cache/user/` (unless `--cache`/`--data-dir` overrides) —
  `MSFS2024_informations.json` user cache and the configured staging/state/
  journal/backups/artifacts/logs directories. These persistent data are
  separate from replaceable runtime/component files and are never replaced by
  runtime updates or default uninstall.

Standard installation is self-contained and independent of the source
checkout after deployment. Updates copy a coherent new runtime/agent/plugin/
config set and record hashes/version in the manifest; rollback restores the
complete previous runtime/component set. If the checkout moves later, normal
runtime use/health check does not need it; run an update from the new checkout
with `--repo <new-checkout>` only when you want to deploy a new version.

### Feature flags (authorized enable/disable without reinstall)

A fresh installation preserves the conservative defaults: all documented
feature flags start `false` (`cache_apply_ordinary`, `cache_apply_structural`,
`plugin_tools`, `artifact_store`, `version_gate_online`). Authorized cutover
stages can enable or disable a documented flag atomically in the existing
configuration without reinstalling or editing files by hand:

```sh
python -m msfs_engine config set-feature cache_apply_ordinary on \
  --config <opencode-config>/msfs-cache/engine.json
python -m msfs_engine config set-feature cache_apply_ordinary off \
  --config <opencode-config>/msfs-cache/engine.json
python -m msfs_engine install-health --opencode-config-dir <opencode-config>
```

Accepted values are `on`/`off` (also `true`/`false`, `enable`/`disable`);
unknown feature names and invalid values fail closed without touching the
file. The updated configuration is revalidated with the normal strict config
loader before atomic replacement, other paths/SDK/runtime settings are
preserved, and `install-health` remains healthy because mutable user config is
checked semantically while runtime/agent/plugin hashes remain enforced.

### OpenCode `opencode.jsonc`, providers, MCP and other agents

The installer writes agents/plugins into OpenCode's dedicated directories and
does **not** rewrite `opencode.jsonc`. Existing JSONC comments, provider
configuration, MCP servers, plugins and foreign agents (for example independent
Architect/Developer/Auditor installations) stay byte-identical. Built-in global
agent configurations are never modified and no model/provider/reasoning is
hardcoded.

### Optional Web Search readiness (read-only preflight)

Web Search is optional. Local SDK sources and known endpoints via `webfetch`
remain available without it. The engine exposes a read-only deterministic
check for OpenCode V2 configuration; it never edits `opencode.jsonc`, never
acquires or modifies credentials, never hardcodes a provider and never uses
`--auto`:

```sh
python -m msfs_engine config websearch-readiness \
  --opencode-config-dir <opencode-config> --directory <project-dir> --headless
```

Classification states are `configured` (explicit `websearch.provider` in JSONC
or a project/.opencode override, including `random`), `disabled`
(`websearch: false`), `absent` (no effective key) and `invalid` (malformed
JSONC/unsupported shape). In a headless harness preflight, `absent` fails with
`E_WEBSEARCH_HEADLESS_UNSAFE`, `invalid` with `E_WEBSEARCH_CONFIG_INVALID`, and
the optional `--require-websearch` requires an explicit provider
(`E_WEBSEARCH_NOT_READY` otherwise). Without `--headless`, all four states are
reported for inspection/interactive clients.

Product vs harness responsibility: the engine reports readiness and fails
closed on demand; the headless benchmark/test harness must invoke the
`--headless` preflight before launching any run that can call Web Search and
must not start the run when it fails. If no provider is already configured and
authorized, the harness must not enable one autonomously; it reports the
condition and can run an explicitly Web-Search-disabled compatibility test
(`websearch: false`). TUI/Desktop clients remain interactive and can display
the provider-selection form; headless clients cannot. `configured` verifies
configuration shape/default selection only, not provider credentials, quota or
network availability.

### Engine-managed dump ingestion, recovery and deterministic cleanup

Staged state lives under the configured working staging root (normally
`<opencode-config>/msfs-cache/user/staging`), while immutable result artifacts
and the raw dump are preserved separately. The same engine service owns dump
preparation, atomic inventory lifecycle, candidate snapshots, batching,
receipt/disposition reconciliation, recovery and safe cleanup without creating
another persistence store:

```sh
python -m msfs_engine ingest prepare --config <engine.json> --dump <raw-dump> [--stem <stem>]
python -m msfs_engine ingest consolidate --config <engine.json> --inventory <staged-inventory> --items <items.json>
python -m msfs_engine ingest sync --config <engine.json> --inventory <staged-inventory>
python -m msfs_engine ingest resolve --config <engine.json> --inventory <staged-inventory> \
  --item-id <id> --disposition dropped|no-mutation --reason <semantic-reason>
python -m msfs_engine ingest record-receipt --config <engine.json> --inventory <staged-inventory> \
  --batch-id <id> [--change-set-id <id>] [--receipt-id <id>] [--item-id <id> ...]
python -m msfs_engine ingest recover --config <engine.json> [--inventory <staged-inventory>]
python -m msfs_engine ingest recover --config <engine.json> --cleanup --dry-run
python -m msfs_engine ingest recover --config <engine.json> --cleanup
```

`prepare` runs the canonical shaping utilities and commits the inventory
atomically (same raw dump reuses it; a different source under the same stem is
refused). `consolidate` assigns stable IDs/`requestRef`s and cache candidates
with a `viewRef`; `sync` reconciles completed artifacts/journal/receipts and
returns the deterministic ready batch or `viewStale` signal without automatic
semantic rebase. The engine never infers DROP/no-mutation from
unknown/silent/incomplete/experimental findings: terminal decisions require an
explicit, semantically motivated `resolve` disposition with traceable reason.
Recovery distinguishes not-started items, partial items (including preserved
partial refs), completed artifacts, already-applied change sets/deduplicated
receipts and pending reconciliation operations; it never copies or reinterprets
finding text. `--cleanup` removes only known transient extracts/inventory files
inside staging and only when the computed state proves safety (terminal items,
no pending transaction/artifact/receipt mismatch, valid cache, and completed
receipts when mutation was required). Interrupted or incomplete workflows keep
their staging for resume/diagnostics; raw dumps, other ingestions and artifacts
are never removed. The Updater uses the single `ingest_recover` plugin tool
with these typed operations instead of manual shell deletion; complete typed
tool schemas are derived from `msfs_engine/schema.py` (the agent-facing
`validate_payload`/`validate_preconditions` tools were removed, while the CLI
`validate payload`/`validate preconditions` admin commands and internal engine
validation remain).

## 4. Linux and Windows

### Linux

```sh
python3 -m msfs_engine install --dry-run \
  --opencode-cli "$HOME/.local/share/rune-opencode.stable/cli/2.6.4-x64-8d9d02c4bc67/opencode-cli" \
  --sdk "$HOME/MSFS 2024 SDK"

python3 -m msfs_engine install --yes --opencode-cli <path> --sdk "$HOME/MSFS 2024 SDK"
python3 -m msfs_engine install-health
```

Automatic CLI discovery looks for `opencode-cli` on `PATH` and common versioned
layout globs such as `~/.local/share/*/cli/*/opencode-cli`; a desktop-only
`opencode` is rejected by probing its CLI help. Pass `--opencode-cli` when
multiple versions exist or for a custom installation.

### Windows (implemented, real execution UNVERIFIED in M8)

Use native path syntax; quote paths containing spaces:

```powershell
python -m msfs_engine install --dry-run --opencode-cli "C:\Users\<you>\AppData\Local\Programs\opencode\opencode-cli.exe" --sdk "C:\MSFS 2024 SDK"
python -m msfs_engine install --yes --opencode-cli "..." --sdk "C:\MSFS 2024 SDK"
python -m msfs_engine install-health
```

The same central layout lives under `%USERPROFILE%\.config\opencode` by
default (override with `--opencode-config-dir`). Path handling is tested for
spaces/Unicode via Python path primitives; real Windows plugin load, locking
and filesystem behavior still require a Windows verification run.

## 5. SDK paths, Wine/Proton and Steam prefixes

Supported configurations:

1. **Native Windows** SDK: `--sdk "C:\MSFS 2024 SDK"` on Windows.
2. **Native Linux** SDK directory: `--sdk "/path with spaces/SDK ü"`.
3. **Windows SDK inside a Wine/Proton prefix** on Linux:

   ```sh
   python3 -m msfs_engine install --sdk 'C:\MSFS 2024 SDK' --wine-prefix "$HOME/.steam/steam/steamapps/compatdata/2537590/pfx"
   ```

   The configuration maps `C:` to `<prefix>/drive_c` (other drive letters map
   through `<prefix>/dosdevices/<letter>:`). The resolved paths are checked for
   existence before writing configuration.

4. **Separate Documentation/Samples roots** (native or Windows paths under a
   prefix):

   ```sh
   python3 -m msfs_engine install --sdk "/sdk" --docs "/docs/Documentation" --samples "/samples/Samples"
   # or inside a prefix:
   python3 -m msfs_engine install --sdk 'C:\MSFS 2024 SDK' --wine-prefix <pfx> --docs 'D:\MSFS Docs' --samples 'E:\MSFS Samples'
   ```

The installer assists detection by inspecting `STEAM_ROOT`/`STEAM_PATH`,
standard Steam locations and `steamapps/libraryfolders.vdf`, then scanning
`steamapps/compatdata/*/pfx/drive_c` for MSFS SDK directories. If multiple
candidates exist it fails closed with `E_INSTALL_SDK_AMBIGUOUS` and lists them;
select one explicitly with `--sdk`/`--wine-prefix` (or pick a number in
interactive mode). A missing SDK with no explicit selection yields a partial
configuration (cache/online paths still work); `--require-sdk` makes it
blocking. SDK Core, local docs, local samples, online release notes and actual
resource availability are recorded separately by the engine/version gate.

## 6. Migration, update, backup, rollback and uninstall

### Detection and conservative behavior

- **Clean install:** creates the product layout; copies the distributed cache
  from the source checkout to the user data path only if no user cache exists.
- **Legacy install detected:** old six-agent deployment (without the V2
  orchestrator/plugin) is backed up before replacement. If a legacy repo cache
  or transactional state exists (`.cache_staging/state|journal|backups...` or
  the cache-anchored `.<cache>.msfs_engine/` binding), the central config adopts
  those existing cache/state paths instead of copying or reinitializing them.
- **Previous V2/untracked install detected:** existing agents/plugin are backed
  up and upgraded to the current product; stale owned files recorded in the
  manifest are removed only when owned by the product.
- **Existing installation:** features (`features` flags) and all configured
  paths are preserved unless explicitly overridden. An existing user cache is
  never overwritten by the distributed cache. `installation.json` records file
  hashes and component ownership.

### Backups and rollback

Every write transaction copies every overwritten/deleted target into
`msfs-cache/install-backups/bk_NNNN/files/` and stores a `transaction.json`
before touching targets. A fresh install's cache copy is included so rollback
restores the pre-install state. Re-running `install` with unchanged inputs is a
no-op (`status: unchanged`, no new backup).

```sh
python -m msfs_engine rollback --dry-run
python -m msfs_engine rollback
python -m msfs_engine rollback --backup-id bk_0001
```

Rollback restores the latest committed transaction (or the selected backup ID),
recreating overwritten/deleted product files (including the managed runtime)
and removing product files created by that transaction. Persistent user data
are not replaced: a knowledge cache created at installation is removed on
rollback only if unmodified; legitimately modified user cache is preserved
(and cache is never in update transactions). An interrupted transaction
(`status: in_progress`) is detected automatically and rolled back before the
next install/rollback; `E_INSTALL_*` errors leave structured backup details.
Backups are kept until you remove them manually.

### Selective uninstall

```sh
python -m msfs_engine uninstall --dry-run
python -m msfs_engine uninstall --component plugin
python -m msfs_engine uninstall                          # agents + plugin + config + runtime
python -m msfs_engine uninstall --component data         # explicit destructive user-data removal
```

Default uninstall removes only the installed agents, plugin directory, managed
runtime directory and central `engine.json`; it preserves user cache (central
or external `--cache`), transactional state/journal/binding, backups, foreign
agents/plugins and `opencode.jsonc`. External user caches are never deleted by
standard uninstall. `--component data` is the explicit opt-in that removes
installer-created cache/user data. Uninstall also records a backup transaction
and can be reverted with `rollback`. No cache format conversion occurs.

## 7. Health check and diagnostics

`python -m msfs_engine install-health` (no LLM) validates and reports JSON
components with three distinctions:

- **blocking** (`status: error`, exit code 1): missing/invalid installation
  manifest or central config, missing managed runtime/resources or immutable
  manifest file hash mismatch (runtime/agents/plugin), unreachable Python
  engine/interpreter, missing or invalid plugin/pointer, invalid agent
  frontmatter/mode/permissions, missing or invalid cache, configured SDK root
  missing, missing OpenCode CLI, runtime/plugin/agent permission-profile
  incoherence, or detected model/provider hardcoding. A valid feature-flag
  change in `engine.json` is not a blocking hash mismatch; an invalid config
  schema/coherence still fails closed as `config-invalid`.
- **partial** (`status: partial`, exit code 0, `ok: true`): SDK not configured,
  or configured SDK lacks local Documentation/Samples/`version.txt`; the
  product remains usable with explicit limits.
- **missing optional components** are listed under each component
  (`sdk.resources` etc.). The report also shows permission/capability
  consistency (`permissions`) and model-hardcoding checks (`hardcoding`).

Use `--opencode-config-dir` to inspect an isolated/sandbox installation.

## 8. Using OpenCode MSFS and structural consent

After installation, select the primary agent **OpenCode MSFS** in OpenCode.
It routes simple answers directly, consults the cache first, delegates targeted
research to Research/Scout, planning to `plan-msfs`, cache updates/dump
ingestion to the Cache Updater (which coordinates Research, Writer, Triage and
Scout), and bounded user-project implementation to built-in `general` (or
returns an explicit handoff to Build). The user-selected OpenCode model is
inherited; no model/provider/reasoning is configured by the repo.
For SDK version/current-release questions, the agents use the deterministic
`version_gate` service and its configured official endpoints before any manual
remote search; ordinary semantic research remains free for other technical
facts.

Cache ordinary updates need no extra approval once the user has authorized the
workflow. Structural cache operations require an explicit human confirmation
outside agent tools using the local interactive CLI on a real TTY:

```sh
python3 -m msfs_engine consent approve --config <engine-config> --pending-id <pendingId>
```

`--auto`, non-interactive stdin, chat text or model-provided references never
satisfy structural consent.

## 9. Manual TUI/Desktop verification procedure (isolated)

1. Create a temporary directory such as `/tmp/opencode/m8-tui-manual` and
   separate XDG config/data/cache/state trees inside it. Never point at the
   operational cache or global OpenCode profile.
2. Use a copy of the knowledge cache and a synthetic project. Run the installer
   against the temporary config dir (with `--opencode-cli <real CLI>` and a
   temp SDK if desired); do not install into your real global config for this
   test.
3. Launch OpenCode TUI/Desktop with those temporary XDG directories and the
   synthetic project as workspace. Verify:
   - `OpenCode MSFS` appears as the custom primary agent;
   - the six specialists are subagent-mode and reachable only through the
     approved delegation graph/mentions;
   - `plugins/msfs-cache` loads without setup errors (check the isolated log);
   - a cache-only question answers from the cache without remote research;
   - a bounded synthetic edit delegated to `general` runs in the synthetic
     project only; cache tools remain denied/guarded;
   - a structural cache request shows the pending summary/digest, rejects
     `--auto` and non-interactive runs, and applies once only after the exact
     TTY confirmation (or reports the documented TTY fallback if the UI dialog
     is unavailable).
4. Record sanitized screenshots/logs (no credentials/conversation secrets),
   then delete the sandbox and its temporary credentials.

## 10. Current limitations

- Real Windows execution (paths, plugin loading, locking/fsync) is **UNVERIFIED**
  in M8; only POSIX tests and cross-platform Python path logic were run.
- TUI/Desktop selector, mentions, interactive approval dialog and UI hiding
  remain **UNVERIFIED**; the local TTY consent fallback is the verified path.
- No SDK/Download/installer automation is included (future standalone SDK
  Manager).
- Standard mode deploys a minimal self-contained runtime copy (engine package +
  required normative/shaping resources) and has no dependency on the source
  checkout after installation; `--mode development` intentionally keeps the
  checkout linked for development.
- Existing user data is preserved by default (including external `--cache`
  paths); use explicit `--component data` only when you intend to remove it.
- Runtime updates are coherent, backed up and rollback-able; standard uninstall
  removes installed runtime/agents/plugin/config but never external caches or
  transactional state.
