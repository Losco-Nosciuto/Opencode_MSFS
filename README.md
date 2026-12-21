<a name="top"></a>

# MSFS 2024 OpenCode Workspace

OpenCode agents plus a distilled, verified **MSFS 2024 development knowledge cache** — built to serve both you and the aviation-dev community. The workspace ships the primary **OpenCode MSFS** orchestrator and six specialist subagents (cache updater, planner, dump triage, research, cache writer, source scout), a thin OpenCode V2 plugin over a deterministic Python engine, and a growing reference cache, with a cross-platform installer so a fresh machine is minutes away from running.

- The knowledge cache: [`MSFS2024_informations.json`](MSFS2024_informations.json) (schema guide: [`utilities/MSFS2024_informations.guide.json`](utilities/MSFS2024_informations.guide.json); the old `.md` is history-only)
- The primary orchestrator: [`OpenCode MSFS.md`](custom%20agent/OpenCode%20MSFS.md)
- Six specialist subagents under [`custom agent/`](custom%20agent/): cache maintainer [`msfs-cache-updater.md`](custom%20agent/msfs-cache-updater.md), planner [`plan-msfs.md`](custom%20agent/plan-msfs.md), dump triage [`triage-dump.md`](custom%20agent/triage-dump.md), research [`MSFS-Research-SubAgent.md`](custom%20agent/MSFS-Research-SubAgent.md), cache writer [`MSFS-Cache-Writer-Subagent.md`](custom%20agent/MSFS-Cache-Writer-Subagent.md), source scout [`MSFS-Source-Scout.md`](custom%20agent/MSFS-Source-Scout.md)
- The installer CLI (inside the engine): `python -m msfs_engine install`; legacy-compatible wrapper: [`utilities/install_agents.py`](utilities/install_agents.py)
- The thin V2 plugin: [`plugin/msfs-cache/`](plugin/msfs-cache/)
- The DeClogger for Discord Chats (import and filter whole discord channels, **2024-only by default** — pre-`01/08/2024` removed): [`utilities/declog_chat.py`](utilities/declog_chat.py); manual 2020-recovery full-history variant: [`utilities/declogger_FS2020_manualonly.py`](utilities/declogger_FS2020_manualonly.py)
- The cache integrity gate + id helper: [`utilities/validate_cache.py`](utilities/validate_cache.py), [`utilities/get_entry_id.py`](utilities/get_entry_id.py), and the ready-file viewer [`utilities/show_ready.py`](utilities/show_ready.py)
---

## Table of Contents

1. [Installation](#installation)
2. [What's the Cache Updater Agent in Short](#whats-the-cache-updater-agent-in-short)
3. [What's the Planner Agent in Short](#whats-the-planner-agent-in-short)
4. [License](#license)

---

## Installation

**Prerequisites:** [OpenCode](https://opencode.ai) V2 CLI (on Linux the desktop launcher may be a separate executable from the actual `opencode-cli`), Python **3.10+**, and optionally the [MSFS 2024 SDK](https://docs.flightsimulator.com/msfs2024) (Core, local `Documentation` and `Samples`; separate paths and Wine/Proton prefixes are supported). The installer can configure SDK paths later or run partially without an SDK (cache-only/online paths remain available).

**Quick path (recommended, canonical CLI):** the installer validates the environment, previews changes, backs up every file it touches, installs the seven agents, plugin, central engine configuration and normative resources, and is idempotent:

```sh
python -m msfs_engine install --dry-run --sdk "/path/to/MSFS 2024 SDK"
python -m msfs_engine install --yes --sdk "/path/to/MSFS 2024 SDK"
python -m msfs_engine install --interactive   # simple text setup UI
python -m msfs_engine install-health          # deterministic diagnostics (no LLM)
```

The legacy wrapper remains available and delegates to the same implementation:

```sh
python utilities/install_agents.py --dry-run
python utilities/install_agents.py --yes --sdk "/path/to/MSFS 2024 SDK"
```

In standard mode the installer deploys a self-contained managed copy of the Python runtime and its required normative resources under `msfs-cache/runtime/`, so the installed agents/plugin no longer depend on the source checkout (the checkout can be moved or removed after installation). `--mode development` explicitly links the checkout for development. The installer keeps unrelated agents (for example Architect/Developer/Auditor), plugins, providers, MCP servers and JSONC comments intact. It never overwrites an existing user knowledge cache with the distributed one and preserves transactional cache state. Feature flags keep conservative defaults; authorized changes such as `python -m msfs_engine config set-feature cache_apply_ordinary on --config <opencode-config>/msfs-cache/engine.json` update the mutable configuration atomically without reinstalling while `install-health` continues to verify immutable runtime hashes and config coherence. Headless clients/harnesses can run the read-only Web Search readiness preflight (`python -m msfs_engine config websearch-readiness --opencode-config-dir <dir> --directory <project> --headless`) before runs, and deterministic dump-ingestion workflow/recovery/safe cleanup via `python -m msfs_engine ingest prepare|consolidate|sync|resolve|record-receipt|recover ...` (also exposed to the Updater as the single `ingest_recover` tool with typed operations); see `INSTALL.md` for the distinction between product checks and harness responsibilities and the no-provider/no-cleanup limitations. The full guide — Windows/Linux paths, Wine/Proton, separate Documentation/Samples, migration from legacy installs, runtime updates/rollback, selective uninstall and the isolated TUI/Desktop verification procedure — is in [`INSTALL.md`](INSTALL.md).

**Knowledge reference:** this repo's [`opencode.jsonc`](opencode.jsonc) wires the [`msfs2024-knowledge`](MSFS2024_informations.json) reference automatically via a relative path when you open the checkout; the installed central configuration points the engine/plugin to your user cache.

---

## What's the OpenCode MSFS Orchestrator in Short

**[OpenCode MSFS](custom%20agent/OpenCode%20MSFS.md)** is the single primary entry point. It understands intent, chooses the shortest compatible route (direct answer, cache consultation, targeted research, planning, cache update, dump ingestion, implementation via delegated `general`, or a composite workflow), coordinates only necessary subagents, and returns a concise outcome. It never writes the cache or project and never duplicates specialist work. Cache-first hits answer directly; normal technical questions do not trigger cache updates unless you explicitly request one. The OpenCode model selected in the session is inherited by subagents — there is no hardcoded model/provider.

---

## What's the Cache Updater Agent in Short

**The [MSFS Cache Updater](custom%20agent/msfs-cache-updater.md)** maintains the knowledge cache — distilled, verified MSFS 2024 development facts organized into canonical categories (the file's live `categories` array defines count/order/titles — currently 18; additions and reorders are maintainer-confirmed structural editions). Think of it as a community-grade knowledge base with a strict quality gate.

What it does:

- **Three input contracts** — user-typed facts (taken as authoritative, always enriched with research), external files (Discord dumps / `.txt`, every claim verified), and on-demand research requests.
- **Verification fallback chain** — cache first, then the local [MSFS 2024 SDK](https://docs.flightsimulator.com/msfs2024) (sources **+ local `Documentation`** preferred over online when they match — version-gated — **+ real `Samples`**, incl. Wwise), then official docs ([docs.flightsimulator.com/msfs2024](https://docs.flightsimulator.com/msfs2024)), then community sources; everything labelled `fact (cited)` / `fact (memory)` / `empirical` / `inferred` / `unknown`.
- **Anti-bloat, anti-loss, anti-search-loop rules** — canonical categories, one fact per entry, mandatory metadata, de-dup before insert, entryId-based cross-references, and a structural-edition protocol that never silently renumbers.
- **Engine-managed dump ingestion (Fase 0–3)** — the Updater uses the deterministic `ingest_recover` service (`prepare`/`consolidate`/`sync`/`resolve`/`record_receipt`/`recover`): the engine runs the canonical shaping utilities, resolves effective paths, maintains the single staged inventory atomically, generates stable item IDs/`requestRef`s and reuseable cache-candidate snapshots with a `viewRef`, and reconciles artifacts/journal/receipts on resume. Parallel **`MSFS-Research-SubAgent`** verifications reuse supplied candidates (targeted lookups when stale/needed); each compatible ready batch spawns **one `MSFS-Cache-Writer-Subagent`** that applies one semantic change-set. Terminal DROP/no-mutation decisions are explicit and traceable through `resolve` (never inferred by the engine from unknown/silent/incomplete/experimental findings), and cleanup is removed by the engine only after verified completion.
- **Transactional and staging-scoped** — mutable transient extracts/inventory live under the configured `paths.staging` (default user staging, not the runtime); cache mutations occur only through the atomic engine apply/journal/backup flow, while raw dumps and result artifacts are preserved. The raw-dump sanitizer lives in [`utilities/declog_chat.py`](utilities/declog_chat.py) and is invoked by the engine workflow.

[▲ Back to top](#top)

---

## What's the Planner Agent in Short

**The [plan-msfs agent](custom%20agent/plan-msfs.md)** is a read-only, **project-agnostic** planning partner for MSFS / MSFS 2024 development and Blender add-on development. It was originally built for an in-house Blender add-on project, but ships standalone: it plans for whatever project you open it in, reading that project's own layout and conventions instead of assuming any particular one — risk-tiered research and build-ready plans, never implementation.

What it does:

- **Plans, never implements** — read-only except `~/.opencode/plan`; produces a structured plan (goal, constraints, research summary, architecture, phased steps) that a build agent can execute step-by-step without re-researching.
- **Project-agnostic by design** — the target is the project the session is opened in; its own files and conventions drive the plan. The knowledge cache supplies domain facts, never project identity or structure.
- **Same verification discipline, cache-first by default** — the knowledge cache is distilled research: a cache hit with a research-derived status (`fact (cited)` / `empirical` / `inferred` / `user-typed (authoritative)`) answers the question without sub-agents or fallback. Deeper verification (local SDK → official docs → community, ~5-consultation budget, snippet-only) runs only for cache-absent or `unknown`-status items — or on your explicit request.
- **Status-ladder honesty** — every claim labelled `fact (cited)` / `fact (memory)` / `inferred` / `unknown`; uncertainties and SDK gotchas called out explicitly.
- **Durable on request** — writes the plan to `~/.opencode/plan/` when you ask, and summarizes before handing off to build mode.

[▲ Back to top](#top)

---

## License

Split by content type, so both the code and the knowledge stay reusable:

- **Code** — the Python utilities in [`utilities/`](utilities/) and the OpenCode config ([`opencode.jsonc`](opencode.jsonc)) are under the [MIT License](LICENSE).
- **Content** — docs, agent prompts ([`custom agent/`](custom%20agent/)) and the knowledge cache ([`MSFS2024_informations.json`](MSFS2024_informations.json)) are under [CC BY 4.0](CC-BY-4.0.md): fork, remix and reuse freely, including commercially, as long as you credit the project and link the license.

Cache facts are distilled from the MSFS SDK and community sources recorded per entry; the license covers the compilation, not the source material. Microsoft / Asobo marks stay with their owners.

[▲ Back to top](#top)

---

*Small verified cache beats a big noisy one — [back to top](#top).*
