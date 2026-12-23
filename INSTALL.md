<a name="top"></a>

# OpenCode MSFS V3 — Installation and Operations Guide

This guide installs and runs **OpenCode MSFS V3** on a fresh machine or alongside an existing OpenCode setup. It is written for two audiences:

- **Everyday users:** follow the [Quick start](#quick-start-everyday-users) and use the two or three commands you actually need.
- **Power users:** use the [Command reference](#command-reference) for project management, cache administration, updates, rollback and recovery.

V3 is local, file-based and opt-in. It installs a deterministic Python engine, a thin OpenCode plugin, shared documentation/template and an initial SQLite knowledge database. It does **not** install custom agents, edit `opencode.jsonc`, change providers/models, modify MCP configuration or touch your shell profile.

## Table of contents

1. [Requirements and platform status](#requirements-and-platform-status)
2. [What gets installed](#what-gets-installed)
3. [Quick start for everyday users](#quick-start-everyday-users)
4. [Activating a project in detail](#activating-a-project-in-detail)
5. [Using OpenCode MSFS V3](#using-opencode-msfs-v3)
6. [Knowledge proposals and administrative approval](#knowledge-proposals-and-administrative-approval)
7. [Command reference](#command-reference)
8. [Updating, rollback and uninstall](#updating-rollback-and-uninstall)
9. [From V1 JSON to V3 SQLite](#from-v1-json-to-v3-sqlite)
10. [Troubleshooting](#troubleshooting)
11. [Data safety, backups and boundaries](#data-safety-backups-and-boundaries)

---

## Requirements and platform status

### Required

- **[OpenCode](https://opencode.ai)** with plugin support. OpenCode loads the global `msfs-knowledge` plugin from its config directory.
- **Python 3.10 or newer** available as `python` or `python3` (on Windows, `py -3` is also fine). The installer records the resolved Python executable in the installed launcher and plugin pointer.
- **Git** only for obtaining and updating the repository checkout.

### Optional

- A local **Microsoft Flight Simulator 2024 SDK** (`Documentation` and/or `Samples`) if you want your OpenCode agents to consult local SDK files as part of their own research workflow. V3 itself does not require the SDK to install or run.

### Platform status

| Platform | Status |
|---|---|
| Linux | Implemented and tested |
| Windows | Code paths and `.cmd` launcher implemented; real Windows execution is **UNVERIFIED** |
| macOS | Not verified |

If you use a non-default OpenCode config directory, set `OPENCODE_CONFIG_DIR` or pass `--opencode-config-dir PATH` to installer/project commands. The default is:

- Linux/macOS: `~/.config/opencode`
- Windows: `%USERPROFILE%\.config\opencode`

V3 does not need an API key of its own and does not choose a model or provider: OpenCode uses whatever model/provider you already configured.

[▲ Back to top](#top)

---

## What gets installed

The global installer creates a self-contained managed directory under your OpenCode config directory. The default layout is:

```text
<opencode-config>/
├── plugins/
│   └── msfs-knowledge/
│       ├── index.ts
│       ├── rpc.ts
│       ├── runtime.mjs
│       ├── package.json
│       ├── install.json
│       └── gui/
│           ├── plugin.toml
│           ├── init.js
│           ├── icons/
│           └── locales/
│               ├── en.json
│               └── it.json
└── msfs-knowledge/
    ├── engine.json
    ├── installation.json
    ├── install-backups/
    ├── runtime/
    │   └── msfs_engine/
    ├── docs/
    │   └── KNOWLEDGE_GUIDE.md
    ├── templates/
    │   └── AGENTS.block.md
    ├── bin/
    │   ├── msfs-engine
    │   ├── msfs-engine.py
    │   └── msfs-engine.cmd
    └── user/
        ├── knowledge.sqlite
        └── backups/
```

Important points:

- `<opencode-config>/msfs-knowledge` is the **central directory**.
- `user/knowledge.sqlite` is your operational knowledge database. On first install it is created from the repository's V1-format JSON cache (`MSFS2024_informations.json`). An existing database is **never overwritten** by the installer.
- The `msfs-engine` launcher is self-contained: after installation it does not depend on the source checkout or the current working directory.
- The installer does **not** add the launcher to `PATH`. Use its full path, or add `<central>/bin` yourself if you prefer.
- `<opencode-config>/plugins/msfs-knowledge/install.json` is the plugin pointer to the installed launcher, engine config and Python executable.
- `installation.json` records managed file hashes for `install-health`, rollback and uninstall.
- The optional Desktop GUI part (`gui/`) is installed with the same plugin and contains only static scripts, icons and IT/EN locale catalogs; the server plugin remains usable without it.

[▲ Back to top](#top)

---

## Quick start for everyday users

### Step 1 — Get the repository

```sh
git clone <repository-url>
cd <checkout>
```

If you already have the checkout, open a terminal in its root.

### Step 2 — Preview and install V3

Use the Python module from the checkout for the very first installation:

```sh
python -m msfs_engine.v3 install --dry-run
python -m msfs_engine.v3 install --yes
```

On Windows, if `python` is not on `PATH`, use `py -3 -m msfs_engine.v3 ...`.

`--dry-run` prints what would change and writes nothing. Without `--yes`, an interactive terminal asks for confirmation; non-interactive runs require `--yes`.

If your OpenCode config directory is not in the default location, add:

```sh
python -m msfs_engine.v3 install --opencode-config-dir "/path/to/opencode-config" --yes
```

### Step 3 — Verify

```sh
python -m msfs_engine.v3 install-health
```

A healthy installation reports `healthy: true`, `pluginInstalled: true` and `pendingComponents: []`. Preview mode writes no files; failed or interrupted installs leave a recoverable transaction that is handled by the next install run.

### Step 4 — Activate your project

V3 does not activate itself globally for all projects. Activate the project where you want the MSFS tools:

```sh
# Linux/macOS (installed launcher)
~/.config/opencode/msfs-knowledge/bin/msfs-engine project activate "/path/to/your/project" --dry-run
~/.config/opencode/msfs-knowledge/bin/msfs-engine project activate "/path/to/your/project" --yes

# Windows (installed launcher)
%USERPROFILE%\.config\opencode\msfs-knowledge\bin\msfs-engine.cmd project activate "C:\path\to\your\project" --dry-run
%USERPROFILE%\.config\opencode\msfs-knowledge\bin\msfs-engine.cmd project activate "C:\path\to\your\project" --yes
```

From the source checkout you can use the module instead:

```sh
python -m msfs_engine.v3 project activate "/path/to/your/project" --yes
```

Activation creates:

- `.opencode/msfs-knowledge.json` in the project;
- a managed MSFS block in `AGENTS.md` (or in `CLAUDE.md` if that is the project's existing instruction file; otherwise it creates `AGENTS.md`).

Your existing instructions are preserved. You decide whether to commit the marker and instruction file.

### Step 5 — Open the project in OpenCode

Restart or reload OpenCode for that project if it was already open. With the activation marker present, the `msfs` tools are available to the standard agents. Try:

```text
Use knowledge_info to check the MSFS knowledge cache, then search it for the topic I am working on.
```

If you ask an agent to retrieve a complete entry, the tool schema is:

```ts
knowledge_get({ id: string }) // same id returned by knowledge_search results
```

The standard `plan` agent can read the cache with `knowledge_search`, `knowledge_get` and `knowledge_info`, but cannot use `knowledge_update`. `build` and your own agents can submit pending proposals when your OpenCode permissions allow it.

### Step 6 — Stop or remove

Deactivate a project without deleting your cache:

```sh
<central>/bin/msfs-engine project deactivate "/path/to/project" --dry-run
<central>/bin/msfs-engine project deactivate "/path/to/project" --yes
```

**On Windows** use `<opencode-config>\msfs-knowledge\bin\msfs-engine.cmd` instead of `<central>/bin/msfs-engine`.

Removing the global installation preserves your database and backups by default:

```sh
<central>/bin/msfs-engine uninstall --dry-run
<central>/bin/msfs-engine uninstall --yes
```

Use `--purge-data` only if you explicitly intend to remove the user database as well.

[▲ Back to top](#top)

---

## Activating a project in detail

### What activation changes

V3 activation is conservative and portable. It writes only files inside the selected project:

| File | What it contains |
|---|---|
| `.opencode/msfs-knowledge.json` | Activation marker (`schemaVersion`, product, activation id, instruction file, template hash) |
| Managed block in `AGENTS.md` or `CLAUDE.md` | MSFS knowledge instructions, delimited by `<!-- msfs-knowledge:begin v1 -->` and `<!-- msfs-knowledge:end -->` |

The marker contains no machine-specific paths. The project can be copied, cloned or used from another checkout; the marker does not restore a backup from a different root.

### Choosing the instruction file

- If `AGENTS.md` exists, V3 updates the managed block in it.
- If only `CLAUDE.md` exists, V3 uses `CLAUDE.md` (OpenCode's native fallback) and leaves `AGENTS.md` absent.
- If neither exists, V3 creates `AGENTS.md`.
- If both exist, `AGENTS.md` is the effective file; `CLAUDE.md` is left untouched and a warning is reported.
- Nested `AGENTS.md` / `CLAUDE.md` files are scanned and reported if they contain product tokens or managed blocks; they are never modified.

### Preservation and conflicts

Activation preserves existing file bytes, BOM, CRLF/LF line endings and whether the file ended with a newline. The managed block is appended with the exact separator recorded in the marker so deactivation can restore the previous bytes exactly.

Activation fails closed rather than overwriting ambiguous content:

- an unmarked instruction file that mentions V3 product tokens (`msfs-knowledge`, `KNOWLEDGE_GUIDE.md`, `msfs_engine`, `msfs-engine`);
- malformed or duplicate managed-block markers;
- a nested instruction file with a managed block or product tokens;
- an existing marker that is invalid or points to a missing/modified block;
- a project instruction path that is not writable or conflicts with a directory.

`project status` is read-only and reports `active`, `inactive` or `conflict`, plus `blockCurrent`, `templateOutdated`, conflicts and warnings.

### Updating the template in existing projects

The template is distributed inside the central installation as `templates/AGENTS.block.md`. When a newer global template is installed, an existing active project is not silently rewritten. `project status` reports `templateOutdated: true`; apply the update explicitly:

```sh
<central>/bin/msfs-engine project update "/path/to/project" --dry-run
<central>/bin/msfs-engine project update "/path/to/project" --yes
```

`project update` only succeeds if the managed block is unmodified and matches the previous template recorded in the marker. A modified or malformed block produces `E_BLOCK_CONFLICT` and leaves the file unchanged.

### Deactivation with an older template

A project activated with an older unmodified template can be deactivated after the central installation has been updated, even without running `project update` first. The marker records the template hash that was used, so V3 recognizes the old block as a known template, removes it, restores the original file bytes (or removes a file created by activation), and deletes the marker.

If the managed block was modified, deactivation still fails closed with `E_BLOCK_CONFLICT` and writes nothing. This protects user edits and is independent of whether the central template has changed.

### Explicit project backup/restore

Activation and updates record project backups under the central `install-backups/project-*` directory. Normal deactivation never reads or restores a global backup automatically. If you need an explicit restore, use:

```sh
<central>/bin/msfs-engine project restore "/path/to/project" --backup "/path/to/backup-dir" --dry-run
<central>/bin/msfs-engine project restore "/path/to/project" --backup "/path/to/backup-dir" --yes
```

The backup must belong to the same canonical project root; a backup from another checkout/worktree is refused with `E_BACKUP_PROJECT_MISMATCH`.

[▲ Back to top](#top)

---

## Using OpenCode MSFS V3

### Activation gate

The global plugin checks for `.opencode/msfs-knowledge.json` in the project root and verifies its schema fields:

- **No marker, or an invalid marker:** no MSFS tools, no permission hooks and no Python process are created. Other OpenCode features and agents continue normally.
- **Valid marker:** the plugin registers the four tools and calls the installed runtime through the launcher.
- **Broken installation:** the plugin fails closed (no tools) instead of destabilizing the OpenCode server.

The plugin does not depend on the checkout or on the current working directory. A project can be active in a different checkout from the central installation.

### Optional Desktop titlebar feedback (3.5.2)

On OpenCode Desktop (contract `1.22`, experimental GUI API) the plugin adds an accessory titlebar pill and native popover:

- the indicator is hidden without a current project;
- **green:** project active, instructions current, runtime probe successful and tools registered;
- **red:** project cleanly inactive and no residual tools registered;
- **yellow:** conflict, outdated instructions, runtime/install error, missing RPC, activation changed since plugin load, or residual tools after deactivation (reload required);
- clicking opens a native popover with status text, preview of installer dry-run changes and **Activate project / Deactivate project** actions;
- **Reload** appears only when required, asks for confirmation and calls the public `POST /api/location/reload` endpoint (it rebuilds all loaded locations and cancels pending permissions/forms); sessions continue at the next step boundary according to the API contract;
- every mutating action first previews and then revalidates marker/instructions/config/template preconditions under a per-project queue, so concurrent CLI or GUI changes invalidate the preview;
- before every new tool invocation the server plugin re-checks project activation fail-closed: all four residual tools are rejected before `permission.assert` and before any engine process after deactivation.

Desktop approval is required for the plugin and its GUI capabilities `server-rpc` and `server-write`. The GUI background is opaque, and all interface strings use OpenCode's native i18n catalogs (`locales/en.json`, `locales/it.json`) with automatic language selection and English fallback. Metadata shown in **Settings → Extensions → Plugins** are supplied by `gui/plugin.toml`; the native row reports the GUI component lifecycle, not project activation (the titlebar/popover is authoritative).

If the GUI part is absent, incompatible or fails, the server plugin, RPC and four tools remain operational. TUI, Web and remote-server GUI support are outside this release; Windows Desktop remains **UNVERIFIED** until real testing.

### The four tools

| Tool | Permission action | What it does |
|---|---|---|
| `knowledge_search` | `msfs_knowledge_search` | Deterministic read-only candidate search with optional query, category, tag, status, kind, limit, offset and snippet length. Results include the entry `id`, title, category, status, revision, tags and snippet. |
| `knowledge_get` | `msfs_knowledge_get` | Reads one complete entry by UUID in the required field **`id`**. Returns the entry, revision, content hash, category and cross-references. |
| `knowledge_info` | `msfs_knowledge_info` | Returns counts, schema/format metadata, integrity status, FTS availability, grant/receipt counts and the resolved path to `KNOWLEDGE_GUIDE.md`. |
| `knowledge_update` | `msfs_knowledge_update` | Submits an ordinary update proposal (`entry.insert` / `entry.update`) and returns a pending proposal. It does not apply, approve or directly edit entries. |

For `knowledge_get`, use the exact UUID returned as `results[].id` by `knowledge_search` or `entry.id` from a previous get. The input property is `id`, not `entryId`; the previous `entryId` spelling is rejected by the schema.

### Plan is read-only

For the standard `plan` agent:

- `knowledge_search`, `knowledge_get` and `knowledge_info` remain available;
- `knowledge_update` is denied by the plugin's runtime permission rules and a pre-engine guard (`E_PLAN_READ_ONLY`), and is not exposed as a Plan tool in OpenCode.

The plan guard is enforced before `permission.assert` and before any engine process starts. `build` and custom agents can submit pending proposals normally; approval is never an agent tool.

### Native Form approval in OpenCode Desktop (3.6.0)

When a `knowledge_update` proposal is staged, the Desktop plugin automatically creates one native Form in the originating session with approval choices in IT/EN:

- Approve the whole batch
- Decide by single entry
- Deny
- the native free-text box (Open Question, never an approval).

Approval is verified by the engine against session, project, proposal, digest, nonce and expiry. Selective decisions are collected for every operation before any mutation; only approved operations are applied in a single transaction with backup, receipt and Edition Trail. Unsatisfied dependencies are reported and rejected. Cancelled, expired, stale, reload-invalidated and duplicate answers never mutate the cache. The terminal commands remain available as the administrative fallback. OpenCode MSFS is not an OS security boundary against same-user shell/API processes; see [`docs/V3_6_APPROVAL_FORM.md`](docs/V3_6_APPROVAL_FORM.md).

### Normal research workflow

V3 is a knowledge cache, not an orchestrator. Your standard OpenCode workflow remains yours:

1. The agent searches the cache first (`knowledge_search`).
2. It opens relevant entries (`knowledge_get` with `id`).
3. When the cache is insufficient, it may use the local SDK, official documentation, samples or community sources according to its instructions.
4. If it finds useful missing/updated knowledge, it may submit an ordinary proposal through `knowledge_update` only when that is appropriate and allowed by your permissions.
5. Nothing changes in the cache until you explicitly approve the proposal from a terminal.

The shared semantic rules are in [`docs/KNOWLEDGE_GUIDE.md`](docs/KNOWLEDGE_GUIDE.md). Normal tasks can proceed without updating the cache; an `unknown`/`inferred` entry is uncertainty, not proof of impossibility.

[▲ Top](#top)

---

## Knowledge proposals and administrative approval

### What `knowledge_update` does

`knowledge_update` only creates a **pending proposal** in the database. It does not modify entries, the FTS index or the Edition Trail. The plugin sends a JSON payload on stdin to `knowledge submit`.

Ordinary proposal operations are:

- `entry.insert` — add an entry in an existing category; UUIDv5 is derived from the title;
- `entry.update` — update mutable fields of an existing entry with `expectedRevision`; identity, title, kind, added fields and unspecified fields are preserved.

Structural operations (category add/rename/reorder, entry retitle/merge) and all backup/restore/import/export commands are administrative CLI operations and are never exposed as agent tools.

### Review and approve

From a real terminal using the installed launcher:

```sh
MSFS="<central>/bin/msfs-engine"

$MSFS knowledge proposals
$MSFS knowledge review --id <proposal-id>
```

Then decide interactively:

```sh
$MSFS knowledge approve --id <proposal-id>
# Type exactly: APPROVE <first 12 chars of batchDigest>

$MSFS knowledge deny --id <proposal-id>
# Type exactly: DENY
```

On Windows use `<central>\bin\msfs-engine.cmd` (or `%USERPROFILE%\.config\opencode\msfs-knowledge\bin\msfs-engine.cmd` with default config).

Approval behavior:

- `approve` and `deny` require an interactive TTY. Pipes, redirected stdin, `/dev/null`, `--auto` and OpenCode permission grants cannot replace the confirmation.
- The confirmation phrase is tied to the proposal digest.
- Approval locks the database, rechecks the pending proposal, its digest, expiry, revisions and semantic contract, creates a pre-write backup, applies the exact batch atomically, updates FTS and the Edition Trail, stores a receipt, and consumes the grant in one transaction.
- Any error rolls the whole application back.
- Repeated approval of an already consumed proposal returns the existing receipt with `replayed: true`; no second mutation or backup is created.
- Idempotency: the same `idempotencyKey` with an identical payload returns the existing proposal; a different payload gives `E_IDEMPOTENCY_CONFLICT`.
- A token is a local administrative gate, not a cryptographic proof of a human; a same-user process with direct filesystem/PTY access remains outside this boundary. Use normal local account and filesystem protections.

Inspect the result:

```sh
$MSFS knowledge receipt --proposal <proposal-id>
# or:
$MSFS knowledge receipt --receipt <receipt-id>
```

### Expiry, deny and conflicts

- Pending proposals expire; expired proposals cannot be approved.
- Denied proposals become `revoked`; repeated deny is idempotent.
- A conflicting update on an entry fails closed; independent entries remain independent and the entire batch is atomic.
- Never edit `knowledge.sqlite` or cache JSON files directly while the system is installed. Use the administrative CLI.

[▲ Top](#top)

---

## Command reference

The installed launcher is:

- Linux/macOS: `<opencode-config>/msfs-knowledge/bin/msfs-engine`
- Windows: `<opencode-config>\msfs-knowledge\bin\msfs-engine.cmd`

All commands below work through the installed launcher and use the installed central configuration/database automatically. From the checkout, `python -m msfs_engine.v3 ...` works for development, but knowledge commands need `--db PATH` (or `MSFS_ENGINE_CONFIG` pointing to the installed `engine.json`).

### Global installation

```text
msfs-engine install [--opencode-config-dir PATH] [--source-root PATH]
                    [--python PATH] [--dry-run] [--yes]
msfs-engine install-health [--opencode-config-dir PATH]
msfs-engine rollback [--opencode-config-dir PATH] [--backup-id ID] [--dry-run]
msfs-engine uninstall [--opencode-config-dir PATH] [--dry-run] [--yes] [--purge-data]
```

- `--dry-run` previews changes without writing.
- `--yes` skips interactive confirmation for non-interactive use.
- `--source-root` lets a developer install from another checkout.
- `--python` records a specific Python executable in the launcher and plugin pointer.
- Re-running `install` updates managed files and creates a recoverable backup transaction; existing user databases are preserved.
- `rollback` restores the selected (or latest) install backup. Use `--dry-run` first if you want to inspect the backup id.

### Project activation

```text
msfs-engine project status [PATH] [--opencode-config-dir PATH]
msfs-engine project activate [PATH] [--dry-run] [--yes]
msfs-engine project update [PATH] [--dry-run] [--yes]
msfs-engine project deactivate [PATH] [--dry-run] [--yes]
msfs-engine project restore [PATH] --backup PATH [--dry-run] [--yes]
```

When `PATH` is omitted, the project root is discovered from the current directory. `project status` is read-only and works in inactive, active and conflict states.

### Knowledge administration

```text
msfs-engine knowledge info [--db PATH]
msfs-engine knowledge validate [--db PATH]
msfs-engine knowledge search [query] [--category N|TITLE] [--tag TAG]
                             [--status STATUS] [--kind KIND] [--limit N]
                             [--offset N] [--snippet-chars N] [--fallback]
msfs-engine knowledge get --id UUID [--db PATH]
msfs-engine knowledge export (--all | --category N|TITLE | --entry UUID)
                           [--db PATH] [--output PATH] [--compact]
msfs-engine knowledge import --json PATH --db PATH [--dry-run]
msfs-engine knowledge proposals [--status pending|consumed|revoked|expired]
msfs-engine knowledge review --id PROPOSAL_ID
msfs-engine knowledge submit --file PATH|- [--ttl-seconds N]
msfs-engine knowledge approve --id PROPOSAL_ID
msfs-engine knowledge deny --id PROPOSAL_ID [--reason TEXT]
msfs-engine knowledge receipt (--proposal PROPOSAL_ID | --receipt RECEIPT_ID)
msfs-engine knowledge backup [--output PATH]
msfs-engine knowledge restore --backup PATH
```

Examples for a power user:

```sh
MSFS="<central>/bin/msfs-engine"

# Read-only inspection
$MSFS knowledge info
$MSFS knowledge validate
$MSFS knowledge search "SimConnect" --limit 10
$MSFS knowledge get --id dcdda7d6-ccca-5f40-80f2-d800d3822e64

# Export a portable JSON snapshot
$MSFS knowledge export --all --output "$HOME/msfs-knowledge-backup.json"
$MSFS knowledge export --entry dcdda7d6-ccca-5f40-80f2-d800d3822e64 --output "$HOME/entry.json"

# Consistent database backup
$MSFS knowledge backup --output "$HOME/knowledge.sqlite.bak"

# Stage a proposal from a JSON file
$MSFS knowledge submit --file ./proposal.json
$MSFS knowledge proposals --status pending
$MSFS knowledge review --id <proposalId>
```

`export` writes JSON to stdout by default, or atomically to `--output PATH`. `backup` uses SQLite's consistent backup mechanism. `restore` is administrative and requires an interactive TTY with the exact restore phrase; it is not automatic and can discard later commits.

[▲ Top](#top)

---

## Updating, rollback and uninstall

### Updating the runtime and templates

From an updated checkout, run the installer again:

```sh
python -m msfs_engine.v3 install --dry-run
python -m msfs_engine.v3 install --yes
```

The installer compares managed files by hash, creates a transaction backup, updates changed files, removes obsolete managed files that were not modified by the user, and preserves modified user files. Existing `user/knowledge.sqlite` and `user/backups/` are preserved. Re-running the same version is idempotent.

If the central template changes, active projects report `templateOutdated: true`; update each project explicitly with `project update`. Projects using an older unmodified template remain deactivatable without update (see [Deactivation with an older template](#deactivation-with-an-older-template)).

Updating to 3.5.2 adds the accessory Desktop GUI/RPC files and locale catalogs (introduced in 3.5.1; 3.5.2 is a distribution consolidation release). If OpenCode Desktop has the plugin loaded, approve the updated plugin (file hash changed, capabilities `server-rpc`/`server-write`) and reload/restart the app if the titlebar indicator is not shown yet.

### Rollback an installation

Install backups are under `<central>/install-backups/<backup-id>/`. List them in the directory, or use `installation.json`'s `lastBackupId`:

```sh
<central>/bin/msfs-engine rollback --backup-id <backup-id> --dry-run
<central>/bin/msfs-engine rollback --backup-id <backup-id>
```

Interrupted installs leave a pending transaction; the next installer run recovers it automatically.

### Uninstall

```sh
<central>/bin/msfs-engine uninstall --dry-run
<central>/bin/msfs-engine uninstall --yes
```

Uninstall removes only managed files that still match their recorded hashes. It preserves:

- `user/knowledge.sqlite` and `user/backups/` by default;
- any modified managed file (reported as preserved);
- unrelated plugins, agents and configuration files.

`--purge-data` explicitly removes the user database directory as well. A project's activation files are not touched by global uninstall; remove them with `project deactivate` first if desired.

### Upgrading a project template

```sh
<central>/bin/msfs-engine project status "/path/to/project"
<central>/bin/msfs-engine project update "/path/to/project" --dry-run
<central>/bin/msfs-engine project update "/path/to/project" --yes
```

If the block was modified, update fails closed with `E_BLOCK_CONFLICT`. Restore the block or use an explicit backup restore only if you understand what user changes may be replaced.

[▲ Top](#top)

---

## From V1 JSON to V3 SQLite

V3 keeps the original V1 knowledge as its seed:

- The repository ships `MSFS2024_informations.json` in the original V1 JSON format.
- On a fresh V3 install, the installer validates that JSON and imports it into a new SQLite database at `<central>/user/knowledge.sqlite`.
- Existing databases are never overwritten by an install or update. For backup, export or migration, use the administrative CLI rather than editing the SQLite file.
- The original JSON file and V1 helper utilities remain in the repository for reference and standalone cache work; they are not required for normal V3 operation.

For advanced conversion of a V1-format JSON cache into a standalone SQLite file:

```sh
python -m msfs_engine.v3 knowledge import --json /path/to/cache.json --db /path/to/new-knowledge.sqlite --dry-run
python -m msfs_engine.v3 knowledge import --json /path/to/cache.json --db /path/to/new-knowledge.sqlite
```

Import creates a new database and refuses to overwrite an existing one. Export and import expose the complete reference document by category or entry; validation checks schema, references, statuses, hashes and integrity.

[▲ Top](#top)

---

## Troubleshooting

### `msfs-engine` is not found

The installer does not modify `PATH`. Use the full launcher path:

- Linux/macOS: `<opencode-config>/msfs-knowledge/bin/msfs-engine`
- Windows: `<opencode-config>\msfs-knowledge\bin\msfs-engine.cmd`

Or add `<central>/bin` to your `PATH` yourself. From the checkout, `python -m msfs_engine.v3 ...` works.

### The MSFS tools are missing in OpenCode

Check the project state and installation health:

```sh
<central>/bin/msfs-engine project status "/path/to/project"
<central>/bin/msfs-engine install-health
```

Common causes:

- the project is not activated (no `.opencode/msfs-knowledge.json`);
- OpenCode was already running before activation and needs a reload/restart;
- the marker is invalid or the activation is in `conflict`;
- a moved installation no longer matches the central config; rerun the installer and health check.

### `knowledge_get` reports a missing/invalid argument

The schema requires the field **`id`**, matching `results[].id` from `knowledge_search` and `entry.id` from a previous lookup. Using `entryId` is intentionally rejected. Ask the agent to use the tool catalog, or use the CLI form `knowledge get --id <UUID>`.

### A proposal cannot be approved

`approve` and `deny` require a real interactive terminal and an exact confirmation phrase. `--yes`, `--auto`, redirected stdin and OpenCode permission grants do not approve a proposal. Check `knowledge review --id <id>` and use the exact digest prefix shown by the command. If you are running through an IDE/agent terminal without a TTY, open a normal terminal for the approval command.

### Health check fails after editing installed files

Managed runtime, plugin, docs, template and config files are hash-checked. Edit source files in the repository, then reinstall; do not edit the installed copies under `<central>/runtime/` or `<opencode-config>/plugins/msfs-knowledge/` directly. Rollback or reinstall can restore known-good managed files. Healthy user data/databases are separate from managed hashes.

### Database validation fails

Run:

```sh
<central>/bin/msfs-engine knowledge validate
```

Use `knowledge backup` and check the database/disk before attempting any restore. If you need earlier committed knowledge, use `knowledge export` snapshots or an administrative backup; do not repair the SQLite file by hand.

### Titlebar indicator missing

On Desktop, confirm that the plugin is approved and that version 3.5.2 with `gui/plugin.toml` is installed under `<opencode-config>/plugins/msfs-knowledge/`; reload or restart OpenCode after an update. The indicator is intentionally hidden when no project is open. In multi-project sessions, RPC calls use the current route directory, so the status belongs to the project shown in the window. If the indicator is yellow, open the popover for the reason; a reload may be required after activation/deactivation.

### Windows

Windows installation and `.cmd` launcher paths are implemented, but real Windows execution is currently **UNVERIFIED**. If Windows testing finds a path or launcher issue, preserve the error output and report it rather than assuming POSIX assumptions apply.

[▲ Top](#top)

---

## Data safety, backups and boundaries

- **Operational database:** `<central>/user/knowledge.sqlite`. Never edit it directly.
- **Knowledge backups:** `<central>/user/backups/` and arbitrary files created with `knowledge backup`.
- **Install backups:** `<central>/install-backups/<backup-id>/`; recoverable transactions are managed by installer/rollback.
- **Project activation backups:** `<central>/install-backups/project-*`; restore only by explicit canonical-root-matched command.
- **No Git automation:** V3 never stages, commits, checks out or rewrites `.git` files. Project marker/instruction changes are ordinary project files that you decide whether to commit.
- **No global config takeover:** installer never edits `opencode.jsonc`, agents directory, provider settings, MCP servers or shell profiles.
- **No hidden background service:** there is no daemon; each tool call starts the installed runtime on demand with a timeout and cancellation support.
- **Plan read-only:** `knowledge_update` is blocked for the standard Plan agent by native permissions, a permission hook and a pre-engine guard. `knowledge_search`, `knowledge_get` and `knowledge_info` remain available.
- **Explicit approval boundary:** agents can submit ordinary proposals; only a human-operated TTY administrative CLI can approve/deny or apply structural operations.

[▲ Top](#top)

---

## License

Code and content are licensed separately:

- **Code** — the Python engine (`msfs_engine/`), plugin (`plugin/msfs-knowledge/`) and schema guide (`utilities/MSFS2024_informations.guide.json`) are under the [MIT License](LICENSE).
- **Content** — documentation (`docs/`), templates and the knowledge cache (`MSFS2024_informations.json`) are under [CC BY 4.0](CC-BY-4.0.md).

Cache facts are distilled from the MSFS SDK and community sources recorded per entry. Microsoft / Asobo marks remain with their owners.

[▲ Back to top](#top)
