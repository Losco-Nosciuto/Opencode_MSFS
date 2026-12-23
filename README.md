<a name="top"></a>

# OpenCode MSFS V3

<img src="docs/assets/opencode-msfs-logo-256.png" width="256" height="256" align="right" alt="OpenCode MSFS logo" />

**A deterministic, local knowledge workspace for Microsoft Flight Simulator 2024 development — built for OpenCode and designed to work with the agents you already use.**

OpenCode MSFS V3 gives your OpenCode sessions a curated MSFS 2024 knowledge cache backed by SQLite, exposed through four read/write-safe tools. It installs globally, activates per project, requires no custom agents, and never hardcodes a model or provider.

- **Simple path:** [Install V3](INSTALL.md) → activate your project → open it in OpenCode.
- **Power-user path:** inspect the [runtime engine](msfs_engine/v3/), the [plugin](plugin/msfs-knowledge/), the [installer](docs/V3_3_INSTALLER_DESIGN.md), and the [full command reference](INSTALL.md).
- **Knowledge guide:** [`docs/KNOWLEDGE_GUIDE.md`](docs/KNOWLEDGE_GUIDE.md)
- **Managed project instructions:** [`docs/AGENTS.block.md`](docs/AGENTS.block.md)
- **Architecture and roadmap:** [`V3_PLAN.md`](V3_PLAN.md)

---

## What is OpenCode MSFS V3?

OpenCode MSFS V3 is the third-generation knowledge system for MSFS 2024 development. It turns the project's curated knowledge cache into a local, transactional SQLite store and makes it available to standard OpenCode agents through four tools:

| Tool | What it does | Access |
|---|---|---|
| `knowledge_search` | Fast deterministic search with filters, snippets, categories, tags, status and revision | Read-only |
| `knowledge_get` | Retrieve one complete entry by its UUID, using the `id` field returned by `knowledge_search` | Read-only |
| `knowledge_info` | Show store metadata, counts, integrity, edition information and the path to the knowledge guide | Read-only |
| `knowledge_update` | Submit an ordinary `entry.insert` / `entry.update` proposal as a pending grant; it never applies changes | Proposal only |

The cache holds reusable, sourced MSFS 2024 technical facts: SDK and documentation findings, SimObjects, scenery, animation, tooling, APIs and platform behaviour. Every entry carries a status and evidence labels, including `fact (cited)`, `fact (memory)`, `empirical`, `inferred`, `unknown` and `user-typed (authoritative)`.

V3 is deliberately lightweight:

- **No custom agents are required.** It works with the stock OpenCode agents (`build`, `plan`, and any agent or provider you already configured).
- **No hardcoded model or provider.** Your OpenCode model selection is inherited normally.
- **No project configuration takeover.** The installer does not edit `opencode.jsonc`, agents, providers, MCP servers or your shell profile.
- **No silent writes.** Agents can only submit proposals; applying a proposal is a separate, explicit administrative operation from a real terminal.
- **No background daemon.** The engine runs locally on demand through the installed launcher.
- **Opt-in per project.** A project receives the MSFS knowledge tools only when it carries the activation marker and managed `AGENTS.md` block.

---

## From V1 to V3

The project started as a curated JSON knowledge cache with local helper utilities. V3 keeps that knowledge and its evidence discipline, but replaces manual JSON maintenance with a complete local knowledge workflow:

| | V1 (original workspace) | V3 (current product) |
|---|---|---|
| Knowledge storage | JSON cache file | SQLite database with FTS5, revisions and transactional writes |
| Access | Read the JSON file directly | Four OpenCode tools backed by the deterministic Python engine |
| Agent integration | Project-specific files and user-managed configuration | Thin global plugin with automatic per-project activation |
| Updates | Manual file editing and validation scripts | Validated proposals, explicit administrative approval, receipts and backups |
| Install | Copy files and resolve placeholders | One global installer with health checks, rollback and uninstall |
| Agents needed | Cache-specific custom agents | Standard OpenCode agents; your own agents are optional |

The original V1 cache remains the canonical seed: the V3 installer imports it into SQLite once on a fresh installation. The V1 JSON files and helper utilities remain in the repository for reference and standalone cache work, but they are not required for V3 operation.

---

## How V3 works

```text
OpenCode session (Build / Plan / your agents)
        │
        ├── reads project AGENTS.md (managed MSFS block)
        └── loads global plugin plugin/msfs-knowledge
                 │
                 ├── no project marker → no tools, no hooks, no Python process
                 │
                 └── project marker present → four tools
                          │
                          ▼
                 <opencode-config>/msfs-knowledge/
                   engine.json
                   runtime/msfs_engine/
                   user/knowledge.sqlite
                   docs/KNOWLEDGE_GUIDE.md
                   templates/AGENTS.block.md
                   install-backups/
```

The installed `msfs-engine` launcher is self-contained: after installation it does not depend on the source checkout or your current working directory.

### Plan stays read-only

The standard `plan` agent can use `knowledge_search`, `knowledge_get` and `knowledge_info`. It cannot use `knowledge_update`: V3 enforces this at the native permission layer and with a fail-closed runtime guard (`E_PLAN_READ_ONLY`) before the engine is called. `build` and any custom agents you configure can submit pending proposals according to your normal OpenCode permissions.

### Updates require explicit approval

`knowledge_update` only stages a proposal as a pending grant. It cannot edit the database or apply entries. In OpenCode Desktop a deterministic native Form appears automatically in the originating session:

1. An agent submits an ordinary proposal and receives a proposal ID and batch digest.
2. The native Form offers **Approve the whole batch**, **Decide by single entry**, **Deny** and a native free-text **Open Question** (never an approval).
3. Whole or selective approval is applied atomically with backup, receipt, revision checks and Edition Trail; unsatisfied dependencies are rejected, never auto-approved.
4. The interactive terminal (`knowledge approve` / `deny`) remains the administrative fallback. OpenCode `--auto` and permanent permissions cannot answer the Form.

See [`docs/V3_6_APPROVAL_FORM.md`](docs/V3_6_APPROVAL_FORM.md).

Structural changes (categories, retitling, merging) and backups/restores are administrator CLI operations and are never exposed as agent tools.

### Optional Desktop feedback (V3-5.1)

On OpenCode Desktop the plugin can also expose an optional native titlebar pill named **OpenCode MSFS**:

- **green / active:** project activated, runtime verified and tools operational;
- **red / disabled:** project not activated;
- **yellow / attention:** conflict, incomplete installation, runtime error or reload required.

The pill is hidden when no current project is available. Clicking it opens a native popover with concise status, preview of changes and **Activate project / Deactivate project** actions; **Reload** is offered only when required and requires confirmation. Activation uses the same installer guarantees (dry-run preview, stale-precondition checks, backups and conflict refusal). Tool calls re-check project activation fail-closed, so a residual registered tool cannot run after deactivation.

The GUI part is accessory: if the experimental Desktop GUI API is unavailable or fails, the server plugin and four tools continue to work. Interface strings use OpenCode's native i18n catalogs in Italian and English with English fallback; metadata are shown in OpenCode Settings → Extensions → Plugins. TUI, Web and remote-server GUI are outside the V3-5 scope.

---

## Quick start for everyone

> Full step-by-step instructions, platform notes, troubleshooting and advanced commands are in [`INSTALL.md`](INSTALL.md).

### 1. Requirements

- [OpenCode](https://opencode.ai) with plugin support
- Python **3.10+**
- Git, if you want to clone the repository
- Optional: a local MSFS 2024 SDK, if you also want your agents to consult local SDK files directly. V3 itself does not require the SDK to install or run.

### 2. Install V3 globally

From the repository checkout:

```sh
python -m msfs_engine.v3 install --dry-run   # preview, writes nothing
python -m msfs_engine.v3 install --yes       # install
```

The installer:

- copies the engine, launcher, plugin, guide, template and initial knowledge database into your OpenCode configuration directory;
- installs the `msfs-knowledge` plugin under `<opencode-config>/plugins/msfs-knowledge/`;
- creates `<opencode-config>/msfs-knowledge/` as the central installation directory;
- leaves your `opencode.jsonc`, agents, providers, MCP servers and existing user database untouched.

On OpenCode Desktop, approve the updated plugin and its GUI capabilities (`server-rpc`, `server-write`) when prompted; the titlebar indicator appears in the current project after approval/reload.

Check the installation:

```sh
python -m msfs_engine.v3 install-health
```

The installed launcher is:

- Linux/macOS: `<opencode-config>/msfs-knowledge/bin/msfs-engine`
- Windows: `<opencode-config>\msfs-knowledge\bin\msfs-engine.cmd`

The installer does not modify `PATH`; use the full launcher path or add it yourself.

### 3. Activate a project

Activation is per project and is intentionally opt-in:

```sh
<central>/bin/msfs-engine project activate "/path/to/your/project" --dry-run
<central>/bin/msfs-engine project activate "/path/to/your/project" --yes
```

On Windows use `<opencode-config>\msfs-knowledge\bin\msfs-engine.cmd` instead. From the source checkout, replace the launcher with `python -m msfs_engine.v3` and pass `--opencode-config-dir` if your OpenCode config is not in the default location.

Activation writes two portable project files:

- `.opencode/msfs-knowledge.json` — the activation marker;
- a managed block in `AGENTS.md` (or `CLAUDE.md` if that is the project's existing instruction file, or a new `AGENTS.md` if neither exists).

It preserves your existing instructions byte-for-byte and refuses ambiguous conflicts. You choose whether to commit those project files to your repository.

### 4. Use it in OpenCode

Open or restart your project in OpenCode. If the project is active, the `msfs` tools are available to your standard agents. A useful first prompt is simply:

```text
Use knowledge_info to check the MSFS knowledge cache, then search it for the topic I am working on.
```

If you want to verify the exact `knowledge_get` contract, ask the agent to inspect its tool catalog; the entry identifier is `id`, the same field returned in `knowledge_search` results.

### 5. Deactivate or remove

Remove V3 instructions from a project without deleting your data:

```sh
<central>/bin/msfs-engine project deactivate "/path/to/your/project" --dry-run
<central>/bin/msfs-engine project deactivate "/path/to/your/project" --yes
```

The deactivation restores your previous instruction file exactly. If the file was created by activation, it is removed. Your project marker is removed as well.

Remove the global installation while preserving your database and backups:

```sh
<central>/bin/msfs-engine uninstall --dry-run
<central>/bin/msfs-engine uninstall --yes
```

Use `--purge-data` only if you explicitly want to delete the user database too.

---

## For power users

### Administrative CLI at a glance

After installation, the launcher automatically selects the installed central configuration and database:

```sh
MSFS="<opencode-config>/msfs-knowledge/bin/msfs-engine"

$MSFS install-health
$MSFS project status "/path/to/project"
$MSFS project update "/path/to/project" --dry-run
$MSFS knowledge info
$MSFS knowledge search "SimConnect" --limit 10
$MSFS knowledge get --id <entry-uuid>
```

Knowledge maintenance commands:

```sh
$MSFS knowledge proposals
$MSFS knowledge review --id <proposal-id>
$MSFS knowledge approve --id <proposal-id>   # interactive TTY, exact phrase required
$MSFS knowledge deny --id <proposal-id>      # interactive TTY, DENY required
$MSFS knowledge receipt --proposal <proposal-id>
$MSFS knowledge backup --output /safe/path/knowledge.backup.sqlite
$MSFS knowledge restore --backup /safe/path/knowledge.backup.sqlite
$MSFS knowledge export --all --output /safe/path/cache.json
$MSFS knowledge validate
```

`approve`, `deny` and `restore` deliberately require an interactive terminal. They cannot be replaced with `--yes`, environment variables or OpenCode auto-approval. See [`INSTALL.md`](INSTALL.md) for exact confirmation phrases and all options.

### Updating and rolling back

To update an installed V3 runtime or template, run the installer again from the updated checkout:

```sh
python -m msfs_engine.v3 install --dry-run
python -m msfs_engine.v3 install --yes
```

Existing user databases are never overwritten. The installer records managed files in `installation.json` and stores recoverable transactions in `install-backups/`. Use:

```sh
<central>/bin/msfs-engine rollback --backup-id <backup-id>
```

After a template update, already active projects report `templateOutdated: true` until you explicitly run `project update`. If an existing project still uses the previous unmodified template, it can still be deactivated safely without running `project update`; a modified managed block always fails closed as a conflict.

### Engine and plugin layout

- **Engine:** `msfs_engine/v3/` — SQLite store, FTS5 search, import/export, proposals, transactional writes, installer and project activation.
- **Plugin:** `plugin/msfs-knowledge/` — thin OpenCode adapter, marker-gated activation, the four tools, optional RPC/Desktop GUI and IT/EN locale catalogs.
- **Installed runtime:** `<opencode-config>/msfs-knowledge/runtime/msfs_engine/` — self-contained copy of the engine.
- **Installed plugin pointer:** `<opencode-config>/plugins/msfs-knowledge/install.json`.
- **User data:** `<opencode-config>/msfs-knowledge/user/knowledge.sqlite` and `user/backups/`.

The plugin never talks to the database directly. Each tool call invokes the installed launcher with validated arguments; `knowledge_update` sends a JSON proposal on stdin to the administrative submit command and receives a pending grant.

### Historical V1 and V2 material

`main` contains only the V3 product and its effective dependencies. The original V1 helper scripts, V2 agents, legacy plugin, experiments and pre-V3 documentation are preserved in Git history and archive references (`v1.0.0-historical`, `legacy/v1`, `archive/pre-v3-slim`, `feature/architecture-v2`) rather than in the current tree.

The only V1-format files retained in `main` are the initial seed cache (`MSFS2024_informations.json`) and its schema guide (`utilities/MSFS2024_informations.guide.json`), because the V3 installer requires them for fresh installations.

---

## Repository map

| Path | Purpose |
|---|---|
| [`INSTALL.md`](INSTALL.md) | Complete installation, activation, usage, update, rollback and troubleshooting guide |
| [`MSFS2024_informations.json`](MSFS2024_informations.json) | V1 JSON cache; initial seed imported into SQLite on a fresh V3 install |
| [`utilities/MSFS2024_informations.guide.json`](utilities/MSFS2024_informations.guide.json) | Schema guide for the JSON cache format |
| [`msfs_engine/v3/`](msfs_engine/v3/) | V3 deterministic engine and administrative CLI |
| [`plugin/msfs-knowledge/`](plugin/msfs-knowledge/) | Thin OpenCode plugin exposing the four MSFS tools |
| [`docs/KNOWLEDGE_GUIDE.md`](docs/KNOWLEDGE_GUIDE.md) | Knowledge entry contract, status rules and update guidance |
| [`docs/AGENTS.block.md`](docs/AGENTS.block.md) | Managed instructions inserted into active projects |
| [`V3_PLAN.md`](V3_PLAN.md) | Architecture decisions, roadmap and implementation status |
| [`docs/V3_2_WRITE_DESIGN.md`](docs/V3_2_WRITE_DESIGN.md) | Proposal/approval and transactional write design |
| [`docs/V3_3_INSTALLER_DESIGN.md`](docs/V3_3_INSTALLER_DESIGN.md) | Installer, project activation and rollback design |
| [`docs/V3_4_PLUGIN_DESIGN.md`](docs/V3_4_PLUGIN_DESIGN.md) | Plugin, tools and Plan read-only design |
| [`docs/V3_5_GUI_FEEDBACK.md`](docs/V3_5_GUI_FEEDBACK.md) | Optional Desktop titlebar feedback, RPC, IT/EN localization and manual acceptance |
| [`docs/V3_6_APPROVAL_FORM.md`](docs/V3_6_APPROVAL_FORM.md) | Native Form approval flow, atomic selective batches and local security model |

---

## Platform status

- Linux: implemented and tested, including the V3-5.1 Desktop GUI manual acceptance (OpenCode 2.6.6).
- Windows: all Windows launcher and path code paths are implemented, but real Windows execution is currently marked **UNVERIFIED**. See [`INSTALL.md`](INSTALL.md) for the current verification boundary.
- macOS: not verified.
- TUI, Web and remote-server GUI: outside the V3-5.1 perimeter.

---

## License

Content and code are split so both the software and the knowledge remain reusable:

- **Code** — the Python engine, plugin and utilities, plus the OpenCode configuration, are under the [MIT License](LICENSE).
- **Content** — documentation, agent templates and the knowledge cache are under [CC BY 4.0](CC-BY-4.0.md): fork, remix and reuse freely, including commercially, as long as you credit the project and link the license.

Cache facts are distilled from the MSFS SDK and community sources recorded per entry; the license covers the compilation, not the source material. Microsoft / Asobo marks stay with their owners.

[▲ Back to top](#top)
