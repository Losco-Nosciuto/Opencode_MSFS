import assert from "node:assert/strict"
import { execFile } from "node:child_process"
import { randomUUID } from "node:crypto"
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { test } from "node:test"
import { fileURLToPath, pathToFileURL } from "node:url"
import { promisify } from "node:util"

import {
  executeTool,
  handleHookEvent,
  loadInstalledRuntime,
  loadManifest,
  resolveEngineRoot,
  resolvePython,
  runEngineProcess,
  toolSpecByName,
} from "../runtime.mjs"

const execFileAsync = promisify(execFile)
const HERE = path.dirname(fileURLToPath(import.meta.url))
const PLUGIN_DIR = path.resolve(HERE, "..")
const ENGINE_ROOT = resolveEngineRoot(import.meta.url, {})
const PYTHON = resolvePython(process.env)
const BASELINE = path.join(ENGINE_ROOT, "tests", "fixtures", "baseline", "MSFS2024_informations.json")
const PERMISSION_PROFILES = JSON.parse(readFileSync(path.join(PLUGIN_DIR, "permission-profiles.json"), "utf8"))
const MANIFEST = await loadManifest({ engineRoot: ENGINE_ROOT, python: PYTHON, env: process.env })

let runtimeCounter = 0

function makeEnv() {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-m5-plugin-"))
  const cache = path.join(tmp, "MSFS2024_informations.json")
  copyFileSync(BASELINE, cache)
  const configPath = path.join(tmp, "config.json")
  const paths = {
    cache,
    staging: path.join(tmp, "staging"),
    state: path.join(tmp, "state"),
    journal: path.join(tmp, "journal"),
    backup: path.join(tmp, "backup"),
    artifact: path.join(tmp, "artifact"),
    log: path.join(tmp, "log"),
  }
  writeFileSync(
    configPath,
    JSON.stringify(
      {
        paths,
        runtime: { lock_timeout_seconds: 10, approval_ttl_seconds: 300 },
        features: { cache_apply_ordinary: true, cache_apply_structural: true },
      },
      null,
      2,
    ),
    "utf8",
  )
  const env = { ...process.env, MSFS_ENGINE_CONFIG: configPath }
  return { tmp, cache, configPath, ...env }
}

function roleForAgent(agent) {
  const lowered = String(agent || "").trim().toLowerCase()
  for (const [role, data] of Object.entries(MANIFEST.roles)) {
    if ((data.aliases || []).some((alias) => String(alias).toLowerCase() === lowered)) return role
  }
  return null
}

function makeRuntime(agentChain, { permissionMode = "profiles", deniedActions = [] } = {}) {
  const suffix = String(++runtimeCounter).padStart(3, "0")
  const n = agentChain.length
  const ids = agentChain.map((_, index) => `ses_${suffix}_${n - 1 - index}`)
  const sessions = {}
  for (let i = 0; i < n; i += 1) {
    sessions[ids[i]] = {
      id: ids[i],
      agent: agentChain[i],
      parentID: i === n - 1 ? null : ids[i + 1],
    }
  }
  const context = {
    sessionID: ids[0],
    agent: agentChain[0],
    messageID: `msg_${suffix}`,
    id: `tool_${suffix}`,
  }
  const denied = new Set(deniedActions)
  const ctx = {
    permission: {
      async assert(op) {
        if (denied.has(op.action)) throw new Error(`Permission denied: ${op.action}`)
        if (permissionMode === "allowAll") return
        const role = roleForAgent(op.agent)
        const profile = PERMISSION_PROFILES.roles[role]
        const rule = profile?.permissionRules?.find((item) => item.action === op.action)
        if (rule && rule.effect === "deny") throw new Error(`Permission denied: ${op.action}`)
      },
    },
    session: {
      async get({ sessionID }) {
        if (!sessions[sessionID]) throw new Error(`session not found: ${sessionID}`)
        return sessions[sessionID]
      },
    },
  }
  return { ctx, context, sessions }
}

async function invoke({ env, agentChain, toolName, input, permissionMode = "profiles", deniedActions = [], deps = {}, timeoutMs = undefined }) {
  const spec = toolSpecByName(MANIFEST, toolName)
  assert.ok(spec, `manifest tool ${toolName}`)
  const runtime = makeRuntime(agentChain, { permissionMode, deniedActions })
  const result = await executeTool({
    ctx: runtime.ctx,
    manifest: MANIFEST,
    spec,
    input,
    context: runtime.context,
    engineRoot: ENGINE_ROOT,
    python: PYTHON,
    env,
    timeoutMs,
    deps,
  })
  return { ...runtime, raw: result, parsed: JSON.parse(result.content) }
}

async function ledgerSummary(env) {
  const proc = await runEngineProcess({
    engineRoot: ENGINE_ROOT,
    python: PYTHON,
    args: ["ledger", "summary", "--events"],
    stdin: {},
    timeoutMs: 10000,
    env,
  })
  assert.equal(proc.code, 0, proc.stderr)
  return JSON.parse(proc.stdout).result
}

async function pythonProgram(env, code, args = []) {
  const proc = await new Promise((resolve) => {
    execFile(
      PYTHON,
      ["-B", "-c", code, ...args],
      { cwd: ENGINE_ROOT, env, encoding: "utf8", timeout: 20000 },
      (error, stdout, stderr) => resolve({ code: error?.code ?? 0, stdout, stderr }),
    )
  })
  return proc
}

function entryDraft(title) {
  return {
    title,
    kind: "entry",
    claim: `Synthetic M5 claim for ${title}.`,
    status: "`inferred`",
    statusValues: ["inferred"],
    confidence: null,
    sources: ["synthetic M5 source"],
    user: null,
    added: "2026-12-19",
    updated: null,
    resolved: null,
    supersedes: [],
    related: [],
    tags: ["m5"],
    _notes: null,
  }
}

function changeSetDraft(viewRef, title = "M5 plugin inserted entry") {
  return {
    contract: "change-set",
    draftVersion: 1,
    sourceContracts: ["C"],
    viewRef,
    date: "2026-12-19",
    editionTrail: [{ date: "2026-12-19", summary: "M5 plugin test edition." }],
    operations: [
      {
        type: "entry.insert",
        category: "Scenery Objects",
        insertAfterId: null,
        entry: entryDraft(title),
      },
    ],
    decisions: [{ operation: "entry.insert", reason: "M5 plugin integration test." }],
    authorityRef: [],
    approvalRef: [],
  }
}

function structuralDraft(viewRef, title) {
  return {
    contract: "structural-request",
    draftVersion: 1,
    approvalRef: "placeholder",
    editionTrail: [{ date: "2026-12-19", summary: "M5 plugin structural test." }],
    operations: [{ type: "category.add", title, afterCategory: "Scenery Objects", reserved: null }],
  }
}

test("installed plugin pointer supplies engine/config/python and environment overrides it", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-m8-pointer-"))
  try {
    const pluginDir = path.join(tmp, "plugins", "msfs-cache")
    const engineRoot = path.join(tmp, "engine root ü")
    const otherRoot = path.join(tmp, "other engine")
    mkdirSync(path.join(engineRoot, "msfs_engine"), { recursive: true })
    mkdirSync(path.join(otherRoot, "msfs_engine"), { recursive: true })
    writeFileSync(path.join(engineRoot, "msfs_engine", "__init__.py"), "", "utf8")
    writeFileSync(path.join(otherRoot, "msfs_engine", "__init__.py"), "", "utf8")
    mkdirSync(pluginDir, { recursive: true })
    const engineConfig = path.join(tmp, "engine config.json")
    writeFileSync(engineConfig, "{}", "utf8")
    writeFileSync(
      path.join(pluginDir, "install.json"),
      JSON.stringify({ engineRoot, engineConfig, python: "/custom/python" }),
      "utf8",
    )
    const pluginUrl = pathToFileURL(path.join(pluginDir, "index.ts")).href
    const resolved = loadInstalledRuntime(pluginUrl, {})
    assert.equal(resolved.engineRoot, engineRoot)
    assert.equal(resolved.configPath, engineConfig)
    assert.equal(resolved.python, "/custom/python")
    assert.equal(resolved.source, "install.json")
    const overrideConfig = path.join(tmp, "override config.json")
    writeFileSync(overrideConfig, "{}", "utf8")
    const overridden = loadInstalledRuntime(pluginUrl, {
      MSFS_ENGINE_ROOT: otherRoot,
      MSFS_ENGINE_CONFIG: overrideConfig,
      MSFS_ENGINE_PYTHON: "/override/python",
    })
    assert.equal(overridden.engineRoot, otherRoot)
    assert.equal(overridden.configPath, overrideConfig)
    assert.equal(overridden.python, "/override/python")
    assert.equal(overridden.source, "environment")
    writeFileSync(path.join(pluginDir, "install.json"), "{bad", "utf8")
    assert.throws(() => loadInstalledRuntime(pluginUrl, {}), /E_PLUGIN_INSTALL_CONFIG/)
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

test("manifest and permission profiles expose the complete single-source catalog", () => {
  assert.equal(MANIFEST.manifestVersion, 1)
  assert.equal(MANIFEST.tools.length, 17)
  const names = new Set(MANIFEST.tools.map((tool) => tool.name))
  for (const requiredName of ["cache_lookup", "result_submit", "cache_apply_ordinary", "cache_apply_structural"]) {
    assert.ok(names.has(requiredName), requiredName)
  }
  for (const action of ["msfs_cache_lookup", "msfs_result_submit", "msfs_cache_apply_ordinary", "msfs_cache_apply_structural"]) {
    assert.ok(MANIFEST.policy[action], action)
  }
  assert.equal(PERMISSION_PROFILES.profilesVersion, 1)
  assert.deepEqual(Object.keys(PERMISSION_PROFILES.roles).sort(), Object.keys(MANIFEST.roles).sort())
  assert.ok(MANIFEST.roles.orchestrator.aliases.includes("OpenCode MSFS"))
  assert.ok(PERMISSION_PROFILES.roles.orchestrator.aliases.includes("OpenCode MSFS"))
  const researchRules = Object.fromEntries(
    PERMISSION_PROFILES.roles.research.permissionRules.map((rule) => [rule.action, rule.effect]),
  )
  assert.equal(researchRules.msfs_cache_lookup, "allow")
  assert.equal(researchRules.msfs_result_submit, "allow")
  assert.equal(researchRules.msfs_cache_apply_ordinary, "deny")
  assert.equal(researchRules.msfs_cache_apply_structural, "deny")
  assert.equal(researchRules.msfs_authority_register, "deny")
  const writerRules = Object.fromEntries(
    PERMISSION_PROFILES.roles.writer.permissionRules.map((rule) => [rule.action, rule.effect]),
  )
  assert.equal(writerRules.msfs_cache_apply_ordinary, "allow")
  assert.equal(writerRules.msfs_cache_apply_structural, "deny")
  const updaterRules = Object.fromEntries(
    PERMISSION_PROFILES.roles.updater.permissionRules.map((rule) => [rule.action, rule.effect]),
  )
  assert.equal(updaterRules.msfs_cache_apply_structural, "allow")
  assert.equal(updaterRules.msfs_authority_register, "allow")
  const generalRules = Object.fromEntries(
    PERMISSION_PROFILES.roles.general.permissionRules.map((rule) => [rule.action, rule.effect]),
  )
  assert.ok(Object.values(generalRules).every((effect) => effect === "deny"))
})

test("lookup executes through the Python engine, validates schema, and returns concise receipts", async () => {
  const env = makeEnv()
  try {
    const lookup = await invoke({
      env,
      agentChain: ["MSFS-Research-SubAgent", "msfs-cache-updater", "msfs-orchestrator"],
      toolName: "cache_lookup",
      input: { query: "vegetation", limit: 2 },
    })
    assert.equal(lookup.parsed.ok, true)
    assert.ok(lookup.parsed.result.results.length <= 2)
    assert.ok(lookup.parsed.result.viewRef.startsWith("view_"))

    const invalid = await invoke({
      env,
      agentChain: ["msfs-cache-updater", "msfs-orchestrator"],
      toolName: "cache_lookup",
      input: { query: "vegetation", unexpectedField: true },
    })
    assert.equal(invalid.parsed.ok, false)
    assert.equal(invalid.parsed.code, "E_TOOL_ARGUMENT")
    const ledger = await ledgerSummary(env)
    assert.equal(ledger.counters.attempts, 2)
    assert.equal(ledger.counters.executed, 1)
    assert.equal(ledger.counters.failed, 1)
    assert.equal(ledger.byTool.cache_lookup.attempts, 2)
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("permission profiles deny unauthorized roles before the engine runs", async () => {
  const env = makeEnv()
  try {
    await assert.rejects(
      () =>
        invoke({
          env,
          agentChain: ["msfs-research"],
          toolName: "cache_apply_ordinary",
          input: changeSetDraft("view_missing"),
        }),
      /Permission denied: msfs_cache_apply_ordinary/,
    )
    await assert.rejects(
      () =>
        invoke({
          env,
          agentChain: ["msfs-triage"],
          toolName: "cache_lookup",
          input: { query: "x" },
        }),
      /Permission denied: msfs_cache_lookup/,
    )
    await assert.rejects(
      () =>
        invoke({
          env,
          agentChain: ["general", "msfs-orchestrator"],
          toolName: "cache_lookup",
          input: { query: "x" },
        }),
      /Permission denied: msfs_cache_lookup/,
    )
    const ledger = await ledgerSummary(env)
    assert.equal(ledger.counters.attempts, 3)
    assert.equal(ledger.counters.permissionDenied, 3)
    assert.equal(ledger.counters.executed, 0)
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("guard enforces runtime role/chain, ignores spoof fields, and does not double-count hook events", async () => {
  const env = makeEnv()
  try {
    const lookup = await invoke({
      env,
      agentChain: ["MSFS-Research-SubAgent", "msfs-cache-updater", "msfs-orchestrator"],
      toolName: "cache_lookup",
      input: { query: "scenery" },
    })
    const viewRef = lookup.parsed.result.viewRef
    // Permission assertion is intentionally permissive to isolate the guard.
    const writerDirect = await invoke({
      env,
      agentChain: ["msfs-cache-writer"],
      toolName: "cache_apply_ordinary",
      input: changeSetDraft(viewRef),
      permissionMode: "allowAll",
    })
    assert.equal(writerDirect.parsed.ok, false)
    assert.equal(writerDirect.parsed.code, "E_CALLER_CHAIN")
    const updaterDirect = await invoke({
      env,
      agentChain: ["msfs-cache-updater"],
      toolName: "cache_apply_structural",
      input: structuralDraft(viewRef, "Guard Cat"),
      permissionMode: "allowAll",
    })
    assert.equal(updaterDirect.parsed.ok, false)
    assert.equal(updaterDirect.parsed.code, "E_CALLER_CHAIN")
    const orchestratorOrdinary = await invoke({
      env,
      agentChain: ["msfs-orchestrator"],
      toolName: "cache_apply_ordinary",
      input: changeSetDraft(viewRef),
      permissionMode: "allowAll",
    })
    assert.equal(orchestratorOrdinary.parsed.ok, false)
    assert.equal(orchestratorOrdinary.parsed.code, "E_CALLER_ROLE")
    // Spoofed model fields cannot alter runtime identity.
    const spoofed = await invoke({
      env,
      agentChain: ["msfs-cache-writer"],
      toolName: "cache_apply_ordinary",
      input: { ...changeSetDraft(viewRef), claimedAgent: "msfs-orchestrator", claimedParent: "msfs-orchestrator" },
      permissionMode: "allowAll",
    })
    assert.equal(spoofed.parsed.ok, false)
    assert.equal(spoofed.parsed.code, "E_CALLER_CHAIN")
    // Hook sees outer execute/builtin but nested plugin tool events are ignored.
    const outer = await handleHookEvent({
      manifest: MANIFEST,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env,
      event: { tool: "execute", sessionID: "s", agent: "msfs-cache-writer", messageID: "m" },
    })
    assert.equal(outer.ok, true)
    const nested = await handleHookEvent({
      manifest: MANIFEST,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env,
      event: { tool: "cache_lookup", sessionID: "s", agent: "msfs-cache-writer", messageID: "m" },
    })
    assert.equal(nested.ignored, true)
    const builtin = await handleHookEvent({
      manifest: MANIFEST,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env,
      event: { tool: "read", sessionID: "s", agent: "msfs-cache-writer", messageID: "m" },
    })
    assert.equal(builtin.recorded, "builtin")
    const ledger = await ledgerSummary(env)
    assert.equal(ledger.counters.guardDenied, 4)
    assert.equal(ledger.counters.outerExecuteIgnored, 1)
    assert.equal(ledger.counters.hookBuiltinObserved, 1)
    assert.equal(ledger.counters.attempts, 5) // lookup + 4 guard-denied plugin invocations
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("ordinary apply works only for the Writer<-Updater<-Orchestrator chain and concurrency is reconciled", async () => {
  const env = makeEnv()
  try {
    const chain = ["MSFS-Cache-Writer-Subagent", "msfs-cache-updater", "msfs-orchestrator"]
    const lookup = await invoke({ env, agentChain: chain, toolName: "cache_lookup", input: {} })
    const viewRef = lookup.parsed.result.viewRef
    const applied = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_apply_ordinary",
      input: changeSetDraft(viewRef, "M5 plugin ordinary entry"),
    })
    assert.equal(applied.parsed.ok, true)
    assert.equal(applied.parsed.result.state, "completed")
    assert.equal(applied.parsed.result.counts.entriesInserted, 1)

    // Two concurrent ordinary applies on the same base: one commits, one conflicts.
    const lookup2 = await invoke({ env, agentChain: chain, toolName: "cache_lookup", input: {} })
    const view2 = lookup2.parsed.result.viewRef
    const [a, b] = await Promise.all([
      invoke({
        env,
        agentChain: chain,
        toolName: "cache_apply_ordinary",
        input: changeSetDraft(view2, "M5 concurrent entry A"),
      }),
      invoke({
        env,
        agentChain: chain,
        toolName: "cache_apply_ordinary",
        input: changeSetDraft(view2, "M5 concurrent entry B"),
      }),
    ])
    const results = [a.parsed, b.parsed]
    assert.equal(results.filter((item) => item.ok === true).length, 1, JSON.stringify(results))
    assert.equal(results.filter((item) => item.ok === false && item.code === "E_BASE_CONFLICT").length, 1, JSON.stringify(results))
    const cacheData = JSON.parse(readFileSync(env.cache, "utf8"))
    const titles = cacheData.categories.flatMap((category) => category.entries.map((entry) => entry.title))
    assert.ok(titles.includes("M5 plugin ordinary entry"))
    assert.ok(titles.includes("M5 concurrent entry A") || titles.includes("M5 concurrent entry B"))
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("contract-A registration is restricted to Updater and authoritative apply preserves exact claim", async () => {
  const env = makeEnv()
  try {
    const exact = "Exact maintainer wording — M5: preserve ù and punctuation verbatim."
    const updateRequest = {
      contract: "update-request",
      draftVersion: 1,
      requestedContract: "A",
      scope: "Maintainer clarification",
      authority: {
        authorityRef: "auth-m5-001",
        exactClaim: exact,
        flaggedConflicts: ["research contradiction recorded"],
      },
    }
    const denied = await invoke({
      env,
      agentChain: ["msfs-research"],
      toolName: "authority_register",
      input: updateRequest,
      permissionMode: "allowAll",
    })
    assert.equal(denied.parsed.ok, false)
    assert.equal(denied.parsed.code, "E_CALLER_ROLE")
    const registered = await invoke({
      env,
      agentChain: ["msfs-cache-updater", "msfs-orchestrator"],
      toolName: "authority_register",
      input: updateRequest,
    })
    assert.equal(registered.parsed.ok, true)
    assert.equal(registered.parsed.result.exactClaim, exact)

    const writerChain = ["msfs-cache-writer", "msfs-cache-updater", "msfs-orchestrator"]
    const lookup = await invoke({
      env,
      agentChain: writerChain,
      toolName: "cache_lookup",
      input: {},
    })
    const viewRef = lookup.parsed.result.viewRef
    const entry = entryDraft("M5 authoritative entry")
    entry.claim = { fromAuthority: "auth-m5-001" }
    entry.status = "`user-typed (authoritative)`"
    entry.statusValues = ["user-typed (authoritative)"]
    entry.sources = ["maintainer statement"]
    const payload = {
      contract: "change-set",
      draftVersion: 1,
      sourceContracts: ["A", "C"],
      viewRef,
      date: "2026-12-19",
      editionTrail: [{ date: "2026-12-19", summary: "Contract-A insertion with flagged contradiction." }],
      operations: [
        {
          type: "entry.insert",
          category: "Scenery Objects",
          insertAfterId: null,
          authorityRef: "auth-m5-001",
          entry,
        },
      ],
      decisions: [{ operation: "entry.insert", reason: "Contract-A exact claim." }],
      authorityRef: ["auth-m5-001"],
      approvalRef: [],
    }
    const applied = await invoke({
      env,
      agentChain: writerChain,
      toolName: "cache_apply_ordinary",
      input: payload,
    })
    assert.equal(applied.parsed.ok, true)
    assert.ok((applied.parsed.result.flags || []).includes("authority-a"))
    const data = JSON.parse(readFileSync(env.cache, "utf8"))
    const entryOut = data.categories.flatMap((category) => category.entries).find((item) => item.title === "M5 authoritative entry")
    assert.equal(entryOut.claim, exact)
    assert.deepEqual(entryOut.statusValues, ["user-typed (authoritative)"])
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("structural apply requires exact human approval record and cannot use forged or missing approval", async () => {
  const env = makeEnv()
  try {
    const chain = ["msfs-cache-updater", "msfs-orchestrator"]
    const lookup = await invoke({ env, agentChain: chain, toolName: "cache_lookup", input: {} })
    const viewRef = lookup.parsed.result.viewRef
    const draft = structuralDraft(viewRef, "M5 Approved Structural Cat")
    const first = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_apply_structural",
      input: draft,
    })
    assert.equal(first.parsed.ok, false)
    assert.equal(first.parsed.code, "E_APPROVAL_REQUIRED")
    const pendingId = first.parsed.details.pendingId
    assert.ok(/^apr_[0-9a-f]{16}$/.test(pendingId))

    const forged = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_apply_structural",
      input: { ...draft, approvalRef: "apr_deadbeefdeadbeef" },
    })
    assert.equal(forged.parsed.ok, false)
    assert.equal(forged.parsed.code, "E_APPROVAL_NOT_FOUND")

    // Simulated out-of-band human approval helper via Python API (not an agent tool).
    const approve = await pythonProgram(
      env,
      "import json,sys; from msfs_engine.config import load_config; from msfs_engine import approval; c=load_config(); r=approval.LocalApprovalStore(c).approve(sys.argv[1], confirmed=True); print(r['status'])",
      [pendingId],
    )
    assert.equal(approve.code, 0, approve.stderr)
    assert.equal(approve.stdout.trim(), "approved")
    const approvedDraft = { ...draft, approvalRef: pendingId }
    const applied = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_apply_structural",
      input: approvedDraft,
    })
    assert.equal(applied.parsed.ok, true, JSON.stringify(applied.parsed))
    assert.equal(applied.parsed.result.state, "completed")
    assert.ok((applied.parsed.result.flags || []).includes("structural"))
    const data = JSON.parse(readFileSync(env.cache, "utf8"))
    assert.ok(data.categories.some((category) => category.title === "M5 Approved Structural Cat"))
    // Replaying exact approved payload returns same receipt without duplicating.
    const replay = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_apply_structural",
      input: approvedDraft,
    })
    assert.equal(replay.parsed.ok, true)
    assert.equal(replay.parsed.result.changeSetId, applied.parsed.result.changeSetId)
    const categories = JSON.parse(readFileSync(env.cache, "utf8")).categories
    assert.equal(categories.filter((category) => category.title === "M5 Approved Structural Cat").length, 1)
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("plugin recovers an interrupted transaction through cache_status/cache_recover without explicit --auto", async () => {
  const env = makeEnv()
  try {
    const setup = await pythonProgram(
      env,
      `
import os, sys
from pathlib import Path
from msfs_engine.config import load_config
from msfs_engine import apply, views
config = load_config()
cache = config.paths.cache
vr = views.build_cache_view(cache, config=config).view_ref
draft = {
  "contract": "change-set", "draftVersion": 1, "sourceContracts": ["C"], "viewRef": vr,
  "date": "2026-12-19", "editionTrail": [{"date": "2026-12-19", "summary": "Crash test."}],
  "operations": [{"type": "entry.insert", "category": "Scenery Objects", "insertAfterId": None,
    "entry": {"title": "M5 crash recovered entry", "kind": "entry", "claim": "Recovery claim.",
      "status": "\`inferred\`", "statusValues": ["inferred"], "confidence": None,
      "sources": ["synthetic"], "user": None, "added": "2026-12-19", "updated": None,
      "resolved": None, "supersedes": [], "related": [], "tags": ["m5"], "_notes": None}}],
  "decisions": [{"operation": "entry.insert", "reason": "crash recovery test."}],
  "authorityRef": [], "approvalRef": []
}
def hook(stage, _record):
    if stage == "after_journal_applied":
        raise RuntimeError("simulated crash")
try:
    apply.CacheApplyEngine(config, fault_hook=hook).apply(draft)
except RuntimeError:
    pass
`,
    )
    assert.equal(setup.code, 0, setup.stderr)
    const chain = ["msfs-cache-updater", "msfs-orchestrator"]
    const status = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_status",
      input: {},
    })
    assert.equal(status.parsed.ok, true)
    assert.equal(status.parsed.result.journalState, "applied")
    const recovered = await invoke({
      env,
      agentChain: chain,
      toolName: "cache_recover",
      input: {},
    })
    assert.equal(recovered.parsed.ok, true)
    assert.equal(recovered.parsed.result.state, "completed")
    const data = JSON.parse(readFileSync(env.cache, "utf8"))
    const titles = data.categories.flatMap((category) => category.entries.map((entry) => entry.title))
    assert.ok(titles.includes("M5 crash recovered entry"))
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("timeouts and cancellation kill child processes, return structured errors, and ledger outcomes", async () => {
  const env = makeEnv()
  try {
    const pidFile = path.join(env.tmp, "child.pid")
    const fakePython = path.join(env.tmp, "fake-python.sh")
    writeFileSync(fakePython, `#!/bin/sh\necho $$ >> "${pidFile}"\nsleep 30\n`, "utf8")
    chmodSync(fakePython, 0o755)
    const timed = await runEngineProcess({
      engineRoot: ENGINE_ROOT,
      python: fakePython,
      args: ["ignored"],
      stdin: {},
      timeoutMs: 150,
      env,
    })
    assert.equal(timed.timedOut, true)
    assert.equal(timed.code, null)
    const pids = readFileSync(pidFile, "utf8").trim().split(/\s+/).map(Number)
    await new Promise((resolve) => setTimeout(resolve, 50))
    for (const pid of pids) {
      assert.throws(() => process.kill(pid, 0), /ESRCH/)
    }

    const controller = new AbortController()
    const cancelPromise = runEngineProcess({
      engineRoot: ENGINE_ROOT,
      python: fakePython,
      args: ["ignored"],
      stdin: {},
      timeoutMs: 5000,
      signal: controller.signal,
      env,
    })
    await new Promise((resolve) => setTimeout(resolve, 150))
    controller.abort()
    const cancelled = await cancelPromise
    assert.equal(cancelled.cancelled, true)
    const allPids = readFileSync(pidFile, "utf8").trim().split(/\s+/).map(Number)
    await new Promise((resolve) => setTimeout(resolve, 50))
    for (const pid of allPids) {
      assert.throws(() => process.kill(pid, 0), /ESRCH/)
    }

    // executeTool normalizes timeout/cancel and records matching ledger outcomes.
    const recorded = []
    const spec = toolSpecByName(MANIFEST, "cache_lookup")
    const runtime = makeRuntime(["msfs-cache-updater", "msfs-orchestrator"])
    const timeoutTool = await executeTool({
      ctx: runtime.ctx,
      manifest: MANIFEST,
      spec,
      input: { query: "x" },
      context: runtime.context,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env,
      timeoutMs: 1000,
      deps: {
        runEngineProcess: async () => ({ code: null, stdout: "", stderr: "", timedOut: true, cancelled: false, error: null, durationMs: 1000 }),
        recordLedger: async (options) => {
          recorded.push(options.event)
          return { ok: true }
        },
      },
    })
    const timeoutParsed = JSON.parse(timeoutTool.content)
    assert.equal(timeoutParsed.ok, false)
    assert.equal(timeoutParsed.code, "E_ENGINE_TIMEOUT")
    assert.equal(recorded.at(-1).outcome, "failed")
    assert.equal(recorded.at(-1).code, "E_ENGINE_TIMEOUT")

    const cancelTool = await executeTool({
      ctx: runtime.ctx,
      manifest: MANIFEST,
      spec,
      input: { query: "x" },
      context: runtime.context,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env,
      timeoutMs: 1000,
      deps: {
        runEngineProcess: async () => ({ code: null, stdout: "", stderr: "", timedOut: false, cancelled: true, error: null, durationMs: 10 }),
        recordLedger: async (options) => {
          recorded.push(options.event)
          return { ok: true }
        },
      },
    })
    const cancelParsed = JSON.parse(cancelTool.content)
    assert.equal(cancelParsed.ok, false)
    assert.equal(cancelParsed.code, "E_CANCELLED")
    assert.equal(recorded.at(-1).outcome, "cancelled")
    assert.equal(recorded.at(-1).code, "E_CANCELLED")
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("ledger accounting distinguishes retries and deduplicates invocation ids", async () => {
  const env = makeEnv()
  try {
    const runtime = makeRuntime(["msfs-cache-updater", "msfs-orchestrator"])
    const runtimePayload = {
      sessionID: runtime.context.sessionID,
      agent: runtime.context.agent,
      messageID: runtime.context.messageID,
      toolID: runtime.context.id,
      chainAgents: ["msfs-cache-updater", "msfs-orchestrator"],
    }
    const run = async (event) => {
      const proc = await runEngineProcess({
        engineRoot: ENGINE_ROOT,
        python: PYTHON,
        args: ["ledger", "record"],
        stdin: event,
        timeoutMs: 10000,
        env,
      })
      assert.equal(proc.code, 0, proc.stderr)
      return JSON.parse(proc.stdout).result
    }
    const first = await run({
      tool: "cache_lookup",
      action: "msfs_cache_lookup",
      runtime: runtimePayload,
      outcome: "failed",
      code: "E_SIM_TEST",
      durationMs: 12,
      invocationId: "inv_fixed_1",
    })
    assert.equal(first.retry, false)
    const duplicate = await run({
      tool: "cache_lookup",
      action: "msfs_cache_lookup",
      runtime: runtimePayload,
      outcome: "failed",
      code: "E_SIM_TEST",
      durationMs: 12,
      invocationId: "inv_fixed_1",
    })
    assert.equal(duplicate.deduplicated, true)
    const retry = await run({
      tool: "cache_lookup",
      action: "msfs_cache_lookup",
      runtime: runtimePayload,
      outcome: "executed",
      durationMs: 8,
      invocationId: "inv_fixed_2",
    })
    assert.equal(retry.retry, true)
    const ledger = await ledgerSummary(env)
    assert.equal(ledger.counters.attempts, 2)
    assert.equal(ledger.counters.failed, 1)
    assert.equal(ledger.counters.executed, 1)
    assert.equal(ledger.counters.retries, 1)
    assert.equal(ledger.counters.durationMsTotal, 20)
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})
