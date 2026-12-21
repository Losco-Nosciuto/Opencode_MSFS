import assert from "node:assert/strict"
import { execFile } from "node:child_process"
import { randomUUID } from "node:crypto"
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import path from "node:path"
import { test } from "node:test"
import { fileURLToPath, pathToFileURL } from "node:url"
import { promisify } from "node:util"

import {
  NATIVE_EXTRA_DENY_ACTIONS,
  PRODUCT_AGENT_IDS,
  TRIAGE_AGENT_ID,
  applyAgentExposureTightening,
  applyRuntimeExposureTightening,
  createExposureGuard,
  createFilesystemGuard,
  evaluateFilesystemTarget,
  executeTool,
  exposureDenyActionsForAgent,
  handleHookEvent,
  isWithinPath,
  loadConfiguredRoots,
  loadInstalledRuntime,
  loadManifest,
  resolveEngineRoot,
  resolvePython,
  roleFilesystemRoots,
  runEngineProcess,
  safeRealpathSync,
  toolSpecByName,
  triageMsfsActions,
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
  for (const requiredName of ["cache_lookup", "result_submit", "cache_apply_ordinary", "cache_apply_structural", "ingest_recover", "root_search"]) {
    assert.ok(names.has(requiredName), requiredName)
  }
  for (const removedName of ["validate_payload", "validate_preconditions"]) {
    assert.ok(!names.has(removedName), removedName)
    assert.ok(!MANIFEST.policy[`msfs_${removedName}`], `policy ${removedName}`)
  }
  for (const action of ["msfs_cache_lookup", "msfs_result_submit", "msfs_cache_apply_ordinary", "msfs_cache_apply_structural", "msfs_ingest_recover"]) {
    assert.ok(MANIFEST.policy[action], action)
  }
  const submitSpec = MANIFEST.tools.find((tool) => tool.name === "result_submit")
  const submitDraft = submitSpec.inputSchema.properties.draft
  assert.ok(Array.isArray(submitDraft.anyOf) && submitDraft.anyOf.length === 2)
  const researchSchema = submitDraft.anyOf.find((variant) => variant.properties?.contract?.const === "research-result")
  assert.ok(researchSchema)
  for (const field of ["contract", "draftVersion", "requestRef", "findings", "contradictions", "cacheObservations", "limitations"]) {
    assert.ok(researchSchema.properties[field], `research-result.${field}`)
    assert.ok(researchSchema.required.includes(field), `research-result required ${field}`)
  }
  const observation = researchSchema.properties.cacheObservations.items
  assert.deepEqual(observation.required, ["entryId"])
  for (const field of ["entryId", "title", "match", "relation", "notes"]) {
    assert.ok(observation.properties[field], `cacheObservation.${field}`)
  }
  const ordinarySpec = MANIFEST.tools.find((tool) => tool.name === "cache_apply_ordinary")
  const operations = ordinarySpec.inputSchema.properties.operations
  assert.ok(operations.items.anyOf.length >= 6)
  assert.ok(operations.items.anyOf.every((variant) => variant.type === "object" && variant.properties?.type?.const))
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
  assert.equal(updaterRules.msfs_ingest_recover, "allow")
  assert.equal(updaterRules.msfs_root_search, "deny")
  assert.equal(researchRules.msfs_root_search, "allow")
  assert.equal(
    Object.fromEntries(PERMISSION_PROFILES.roles.scout.permissionRules.map((rule) => [rule.action, rule.effect])).msfs_root_search,
    "allow",
  )
  assert.equal(
    Object.fromEntries(PERMISSION_PROFILES.roles.planner.permissionRules.map((rule) => [rule.action, rule.effect])).msfs_root_search,
    "allow",
  )
  assert.deepEqual(MANIFEST.policy.msfs_root_search.allowedRoles, ["research", "scout", "planner"])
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

test("configured roots and filesystem guard enforce exact workspace and external roots", async () => {
  let captured = null
  const roots = await loadConfiguredRoots({
    engineRoot: "/engine",
    python: "/python",
    env: {},
    deps: {
      runEngineProcess: async (options) => {
        captured = options
        return {
          code: 0,
          stdout: JSON.stringify({
            ok: true,
            result: { sdk: "/tmp/sdk root", documentation: "/tmp/docs", samples: null, staging: "/tmp/staging" },
          }),
          stderr: "",
          timedOut: false,
          cancelled: false,
          error: null,
          durationMs: 5,
        }
      },
    },
  })
  assert.deepEqual(captured.args, ["config", "roots"])
  assert.equal(roots.sdk, path.resolve("/tmp/sdk root"))
  assert.equal(roots.staging, path.resolve("/tmp/staging"))
  assert.equal(roots.samples, null)
  assert.deepEqual(
    roleFilesystemRoots("research", { engineRoot: "/engine", configuredRoots: roots }),
    [path.resolve("/tmp/sdk root"), path.resolve("/tmp/docs")],
  )
  assert.deepEqual(
    roleFilesystemRoots("updater", { engineRoot: "/engine", configuredRoots: roots }),
    [path.resolve("/engine"), path.resolve("/tmp/staging")],
  )
  assert.deepEqual(roleFilesystemRoots("orchestrator", { engineRoot: "/engine", configuredRoots: roots }), [])

  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-fs-guard-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace")
    const sdk = path.join(workspace, "SDK")
    const repo = path.join(workspace, "repo")
    const staging = path.join(workspace, "staging")
    const docs = path.join(tmp, "external Docs O'Brien ü")
    const secret = path.join(tmp, "secret")
    for (const dir of [home, path.join(sdk, "Schematics"), path.join(repo, "src"), path.join(staging, "extracts"), path.join(docs, "public"), secret]) {
      mkdirSync(dir, { recursive: true })
    }
    const sdkFile = path.join(sdk, "Schematics", "foo.h")
    const docsFile = path.join(docs, "public", "index.md")
    const secretFile = path.join(secret, "secret.txt")
    const repoFile = path.join(repo, "src", "file.txt")
    const stagingFile = path.join(staging, "extracts", "$'extract ü.txt")
    const workspaceOther = path.join(workspace, "other", "file.txt")
    const sameNamed = path.join(workspace, "other", "SDK", "Schematics", "foo.h")
    mkdirSync(path.dirname(workspaceOther), { recursive: true })
    mkdirSync(path.dirname(sameNamed), { recursive: true })
    writeFileSync(sdkFile, "sdk\n", "utf8")
    writeFileSync(docsFile, "docs\n", "utf8")
    writeFileSync(secretFile, "secret\n", "utf8")
    writeFileSync(repoFile, "repo\n", "utf8")
    writeFileSync(stagingFile, "staging\n", "utf8")
    writeFileSync(workspaceOther, "other\n", "utf8")
    writeFileSync(sameNamed, "unrelated same-named path\n", "utf8")
    const escapeLink = path.join(sdk, "escape.txt")
    symlinkSync(secretFile, escapeLink)

    const configuredRoots = {
      sdk,
      documentation: docs,
      samples: null,
      staging,
    }
    assert.equal(isWithinPath(sdkFile, sdk), true)
    assert.equal(isWithinPath(path.join(sdk, "..", "other"), sdk), false)
    assert.equal(safeRealpathSync(escapeLink), path.resolve(secretFile))

    const sessions = new Map([
      ["s_research", { id: "s_research", location: { directory: workspace }, permissions: [], metadata: {} }],
    ])
    const updates = []
    const ctx = {
      session: {
        async get({ sessionID }) {
          const session = sessions.get(sessionID)
          if (!session) throw new Error("session not found")
          return {
            ...session,
            permissions: [...(session.permissions || [])],
            metadata: { ...(session.metadata || {}) },
          }
        },
        async update({ sessionID, permissions, metadata }) {
          const session = sessions.get(sessionID)
          if (Array.isArray(permissions)) session.permissions = [...permissions]
          if (metadata !== undefined) session.metadata = { ...metadata }
          updates.push({ permissions, metadata })
          return { id: sessionID, permissions: [...session.permissions] }
        },
      },
    }
    const guard = createFilesystemGuard({
      ctx,
      manifest: MANIFEST,
      engineRoot: repo,
      configuredRoots,
      home,
    })
    const researchBase = {
      tool: "read",
      agent: "MSFS-Research-SubAgent",
      sessionID: "s_research",
      input: { path: path.relative(workspace, sdkFile) },
      id: "call_read_sdk",
    }
    await guard.before(researchBase)
    assert.deepEqual(sessions.get("s_research").permissions, [
      { action: "read", resource: "SDK/Schematics/foo.h", effect: "allow" },
    ])
    await guard.after(researchBase)
    assert.deepEqual(sessions.get("s_research").permissions, [])
    const updatesAfterCleanup = updates.length

    // Absolute paths inside a workspace-contained root also normalize to an
    // exact workspace-relative read grant; unrelated workspace paths and
    // symlink escapes are rejected by the guard before permission assert.
    await guard.before({ ...researchBase, id: "call_read_abs", input: { path: sdkFile } })
    assert.deepEqual(sessions.get("s_research").permissions, [
      { action: "read", resource: "SDK/Schematics/foo.h", effect: "allow" },
    ])
    await guard.after({ ...researchBase, id: "call_read_abs" })
    // One grant and one revoke each use two ordered writes: ledger metadata
    // first on grant, permission removal first on revoke.
    assert.equal(updates.length, updatesAfterCleanup + 4)
    assert.deepEqual(sessions.get("s_research").permissions, [])

    await assert.rejects(
      () => guard.before({ ...researchBase, id: "call_other", input: { path: workspaceOther } }),
      /E_FS_SCOPE/,
    )
    await assert.rejects(
      () => guard.before({ ...researchBase, id: "call_same_named", input: { path: sameNamed } }),
      /E_FS_SCOPE/,
    )
    await assert.rejects(
      () => guard.before({ ...researchBase, id: "call_escape", input: { path: "SDK/escape.txt" } }),
      /E_FS_SCOPE/,
    )
    await assert.rejects(
      () => guard.before({ ...researchBase, id: "call_host", input: { path: "/etc/passwd" } }),
      /E_FS_SCOPE/,
    )
    // External configured root works for read without a session grant.
    const externalRead = { ...researchBase, id: "call_external", input: { path: docsFile } }
    await guard.before(externalRead)
    await guard.after(externalRead)
    assert.deepEqual(sessions.get("s_research").permissions, [])
    // Research/Scout glob/grep never receive session grants; built-in
    // permissions remain final-deny while root_search handles scoped discovery.
    await guard.before({ ...researchBase, tool: "glob", id: "call_glob", input: { path: sdk, pattern: "*.h" } })
    await guard.after({ ...researchBase, tool: "glob", id: "call_glob", input: { path: sdk, pattern: "*.h" } })
    assert.deepEqual(sessions.get("s_research").permissions, [])
    await assert.rejects(
      () => guard.before({ ...researchBase, tool: "grep", id: "call_grep", input: { path: workspaceOther, pattern: "x" } }),
      /E_FS_SCOPE/,
    )

    // Updater workspace-contained REPO/STAGING uses exact read grants; Planner
    // and Orchestrator keep workspace access without any session grant.
    for (const [sessionID, agent] of [
      ["s_updater", "msfs-cache-updater"],
      ["s_planner", "plan-msfs"],
      ["s_orchestrator", "OpenCode MSFS"],
    ]) {
      sessions.set(sessionID, {
        id: sessionID,
        location: { directory: workspace },
        permissions: [],
        metadata: {},
      })
    }
    const updaterEvent = {
      tool: "read",
      agent: "msfs-cache-updater",
      sessionID: "s_updater",
      id: "call_updater",
      input: { path: stagingFile },
    }
    await guard.before(updaterEvent)
    assert.deepEqual(sessions.get("s_updater").permissions, [
      { action: "read", resource: "staging/extracts/$'extract ü.txt", effect: "allow" },
    ])
    await guard.after(updaterEvent)
    assert.deepEqual(sessions.get("s_updater").permissions, [])
    await guard.before({ ...updaterEvent, id: "call_repo", input: { path: repoFile } })
    assert.deepEqual(sessions.get("s_updater").permissions, [
      { action: "read", resource: "repo/src/file.txt", effect: "allow" },
    ])
    await guard.after({ ...updaterEvent, id: "call_repo" })
    await assert.rejects(
      () => guard.before({ ...updaterEvent, id: "call_updater_other", input: { path: workspaceOther } }),
      /E_FS_SCOPE/,
    )

    for (const [sessionID, agent] of [
      ["s_planner", "plan-msfs"],
      ["s_orchestrator", "OpenCode MSFS"],
    ]) {
      const event = {
        tool: "read",
        agent,
        sessionID,
        id: `call_${sessionID}`,
        input: { path: workspaceOther },
      }
      await guard.before(event)
      await guard.after(event)
      assert.deepEqual(sessions.get(sessionID).permissions, [])
      await assert.rejects(
        () => guard.before({ ...event, id: `host_${sessionID}`, input: { path: secretFile } }),
        /E_FS_SCOPE/,
      )
    }
    const plannerEval = evaluateFilesystemTarget({
      role: "planner",
      tool: "glob",
      rawPath: ".",
      workspace,
      engineRoot: repo,
      configuredRoots,
      home,
    })
    assert.equal(plannerEval.allowed, true)
    assert.equal(plannerEval.requiresReadGrant, false)
    const researchEval = evaluateFilesystemTarget({
      role: "research",
      tool: "read",
      rawPath: path.relative(workspace, sdkFile),
      workspace,
      engineRoot: repo,
      configuredRoots,
      home,
    })
    assert.equal(researchEval.allowed, true)
    assert.equal(researchEval.requiresReadGrant, true)
    assert.equal(researchEval.resource, "SDK/Schematics/foo.h")
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

function makeFilesystemGuardFixture({
  workspace,
  home,
  configuredRoots,
  sessions = {},
  updateHook = null,
  listHook = null,
  ...guardOptions
} = {}) {
  const sessionMap = new Map()
  const updates = []
  let currentUpdateHook = updateHook
  let currentListHook = listHook
  const clone = (row) => structuredClone(row)
  const applyUpdate = (session, payload) => {
    if (Array.isArray(payload.permissions)) {
      session.permissions = payload.permissions.map((rule) => ({ ...rule }))
    }
    if (payload.metadata !== undefined) session.metadata = { ...payload.metadata }
  }
  const getRaw = (sessionID) => {
    const session = sessionMap.get(sessionID)
    if (!session) throw new Error(`session not found: ${sessionID}`)
    return session
  }
  const ctx = {
    session: {
      async get({ sessionID }) {
        return clone(getRaw(sessionID))
      },
      async update(payload) {
        const session = getRaw(payload.sessionID)
        updates.push(clone(payload))
        if (currentUpdateHook) await currentUpdateHook(payload, session, applyUpdate)
        else applyUpdate(session, payload)
        return clone(session)
      },
      async list(query = {}) {
        if (currentListHook) await currentListHook(query)
        const rows = [...sessionMap.values()].filter((session) =>
          query.archived ? session.archived === true : session.archived !== true,
        )
        return { data: rows.map(clone), cursor: { previous: null, next: null } }
      },
    },
  }
  const setSession = (id, extra = {}) => {
    sessionMap.set(id, {
      id,
      location: { directory: workspace },
      permissions: [],
      metadata: {},
      ...extra,
    })
  }
  for (const [id, extra] of Object.entries(sessions)) setSession(id, extra)
  const guard = createFilesystemGuard({
    ctx,
    manifest: MANIFEST,
    engineRoot: ENGINE_ROOT,
    configuredRoots: configuredRoots || null,
    home,
    ...guardOptions,
  })
  const readRules = (id = "s_research") =>
    sessionMap
      .get(id)
      .permissions.filter((rule) => rule.action === "read" && rule.effect === "allow")
      .map((rule) => rule.resource)
      .sort()
  return {
    sessionMap,
    ctx,
    updates,
    guard,
    setSession,
    getRaw,
    readRules,
    applyUpdate,
    setUpdateHook: (hook) => {
      currentUpdateHook = hook
    },
    setListHook: (hook) => {
      currentListHook = hook
    },
  }
}

test("filesystem grants use ordered writes and stay transactional across partial failures and concurrency", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-fs-txn-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace")
    const sdk = path.join(workspace, "SDK")
    mkdirSync(path.join(sdk, "Schematics"), { recursive: true })
    mkdirSync(home, { recursive: true })
    writeFileSync(path.join(sdk, "Schematics", "foo.h"), "foo\n", "utf8")
    writeFileSync(path.join(sdk, "Schematics", "bar.h"), "bar\n", "utf8")
    const userRule = { action: "read", resource: "USER.md", effect: "allow" }
    const fooRule = { action: "read", resource: "SDK/Schematics/foo.h", effect: "allow" }
    const barRule = { action: "read", resource: "SDK/Schematics/bar.h", effect: "allow" }
    const fx = makeFilesystemGuardFixture({
      workspace,
      home,
      configuredRoots: { sdk, documentation: null, samples: null, staging: null },
      sessions: {
        s_research: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...userRule }],
          metadata: { user: "keep" },
        },
      },
    })
    const { guard, sessionMap, updates, readRules, setUpdateHook } = fx
    const base = {
      tool: "read",
      agent: "MSFS-Research-SubAgent",
      sessionID: "s_research",
      input: { path: "SDK/Schematics/foo.h" },
    }

    // Outright metadata rejection leaves no ledger or rule.
    setUpdateHook(async () => {
      throw new Error("grant metadata rejected")
    })
    await assert.rejects(
      () => guard.before({ ...base, id: "call_grant_rejected" }),
      /E_FS_SCOPE: filesystem read grant failed: grant metadata rejected/,
    )
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.deepEqual(guard.pendingState().pendingSessions, ["s_research"])
    assert.match(guard.pendingState().errors.s_research, /grant metadata rejected/)

    // Durable metadata-only success followed by permissions rejection: the
    // ledger persists with NO permission rule (never untracked authority).
    setUpdateHook(async (payload, session, apply) => {
      if (payload.metadata !== undefined && payload.permissions === undefined) {
        apply(session, payload)
        return
      }
      throw new Error("permission write rejected")
    })
    await assert.rejects(
      () => guard.before({ ...base, id: "call_grant_permission_fail" }),
      /E_FS_SCOPE: filesystem read grant failed: permission write rejected/,
    )
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, {
      user: "keep",
      "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"],
    })

    // While cleanup still fails, permission evaluation retries and denies.
    setUpdateHook(async () => {
      throw new Error("cleanup rejected")
    })
    const evalPending = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalPending)
    assert.equal(evalPending.effect, "deny")
    assert.match(evalPending.message, /cleanup failed/)
    assert.deepEqual(readRules(), ["USER.md"])

    // After failure clears, stale ledger cleanup removes metadata and denies
    // the current read instead of allowing it after cleanup.
    setUpdateHook(null)
    const evalStale = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalStale)
    assert.equal(evalStale.effect, "deny")
    assert.match(evalStale.message, /Stale filesystem read grant removed/)
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.deepEqual(guard.pendingState().pendingSessions, [])

    // Explicit ordering: grant writes metadata first (no permissions field),
    // then permissions without metadata.
    const grantStart = updates.length
    await guard.before({ ...base, id: "call_ordered_grant", input: { path: "SDK/Schematics/bar.h" } })
    const grantWrites = updates.slice(grantStart)
    assert.equal(grantWrites.length, 2)
    assert.equal("permissions" in grantWrites[0], false)
    assert.equal(grantWrites[0].metadata["msfs-cache.fsReadGrants"].includes("SDK/Schematics/bar.h"), true)
    assert.equal("metadata" in grantWrites[1], false)
    assert.deepEqual(grantWrites[1].permissions, [userRule, barRule])
    assert.deepEqual(readRules(), ["SDK/Schematics/bar.h", "USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, {
      user: "keep",
      "msfs-cache.fsReadGrants": ["SDK/Schematics/bar.h"],
    })
    const evalActive = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/bar.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalActive)
    assert.equal(evalActive.effect, "allow")
    assert.deepEqual(readRules(), ["SDK/Schematics/bar.h", "USER.md"])

    // Revocation ordering: permission rule removed first while ledger remains,
    // then ledger metadata removed without a permissions field.
    const revokeStart = updates.length
    await guard.after({ ...base, id: "call_ordered_grant", input: { path: "SDK/Schematics/bar.h" } })
    const revokeWrites = updates.slice(revokeStart)
    assert.equal(revokeWrites.length, 2)
    assert.equal("metadata" in revokeWrites[0], false)
    assert.deepEqual(revokeWrites[0].permissions, [userRule])
    assert.equal("permissions" in revokeWrites[1], false)
    assert.deepEqual(revokeWrites[1].metadata, { user: "keep" })
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })

    // Partial revocation success: permission rule removed, metadata write
    // rejected. Pending state blocks new grants until metadata cleanup retries.
    await guard.before({ ...base, id: "call_revoke_metadata" })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h", "USER.md"])
    setUpdateHook(async (payload, session, apply) => {
      if (payload.permissions !== undefined) {
        apply(session, payload)
        return
      }
      throw new Error("revoke metadata rejected")
    })
    await assert.rejects(
      () => guard.after({ ...base, id: "call_revoke_metadata" }),
      /revoke metadata rejected/,
    )
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, {
      user: "keep",
      "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"],
    })
    assert.deepEqual(guard.pendingState().pendingSessions, ["s_research"])
    await assert.rejects(
      () => guard.before({ ...base, id: "call_blocked", input: { path: "SDK/Schematics/bar.h" } }),
      /E_FS_SCOPE: pending filesystem grant cleanup failed: revoke metadata rejected/,
    )
    assert.equal(guard._grants.has("s_research:call_blocked"), false)
    const evalRevokeMeta = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalRevokeMeta)
    assert.equal(evalRevokeMeta.effect, "deny")
    assert.match(evalRevokeMeta.message, /cleanup failed/)

    setUpdateHook(null)
    const evalRecovered = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalRecovered)
    assert.equal(evalRecovered.effect, "deny")
    assert.match(evalRecovered.message, /Stale filesystem read grant removed/)
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.deepEqual(guard.pendingState().pendingSessions, [])

    // Partial revocation failure on permissions: rule and ledger both remain
    // until a later retry removes rule first, then metadata.
    await guard.before({ ...base, id: "call_revoke_permissions" })
    setUpdateHook(async (payload) => {
      if (payload.permissions !== undefined) throw new Error("revoke permission rejected")
      throw new Error("unexpected metadata write")
    })
    await assert.rejects(
      () => guard.after({ ...base, id: "call_revoke_permissions" }),
      /revoke permission rejected/,
    )
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h", "USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, {
      user: "keep",
      "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"],
    })
    setUpdateHook(null)
    const evalRecoveredPermissions = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalRecoveredPermissions)
    assert.equal(evalRecoveredPermissions.effect, "deny")
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })

    // If metadata is unexpectedly lost after a permission write, the grant
    // path detects it and rolls back the rule so no stale rule exists without
    // ledger ownership.
    let clearMetadataOnPermission = true
    setUpdateHook(async (payload, session, apply) => {
      if (
        clearMetadataOnPermission &&
        payload.permissions !== undefined &&
        payload.metadata === undefined &&
        payload.permissions.some((rule) => rule.resource === "SDK/Schematics/foo.h")
      ) {
        clearMetadataOnPermission = false
        apply(session, payload)
        session.metadata = { user: "keep" }
        return
      }
      apply(session, payload)
    })
    await assert.rejects(
      () => guard.before({ ...base, id: "call_lost_ledger" }),
      /grant ledger metadata missing after permission write/,
    )
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    setUpdateHook(null)

    // Concurrent grants share ownership correctly and only remove the rule when
    // the final call for that exact resource releases.
    await guard.before({ ...base, id: "call_a" })
    await guard.before({ ...base, id: "call_b", input: { path: "SDK/Schematics/bar.h" } })
    await guard.before({ ...base, id: "call_c" })
    assert.deepEqual(readRules(), [
      "SDK/Schematics/bar.h",
      "SDK/Schematics/foo.h",
      "USER.md",
    ])
    await guard.after({ ...base, id: "call_a" })
    assert.deepEqual(readRules(), [
      "SDK/Schematics/bar.h",
      "SDK/Schematics/foo.h",
      "USER.md",
    ])
    await guard.after({ ...base, id: "call_b", input: { path: "SDK/Schematics/bar.h" } })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h", "USER.md"])
    await guard.after({ ...base, id: "call_c" })
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.equal(guard.pendingState().grants.length, 0)
    guard.shutdown()
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

test("filesystem grants recover from missed execute.after, TTL expiry, crash and restart reconciliation", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-fs-recover-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace")
    const sdk = path.join(workspace, "SDK")
    mkdirSync(path.join(sdk, "Schematics"), { recursive: true })
    mkdirSync(home, { recursive: true })
    writeFileSync(path.join(sdk, "Schematics", "foo.h"), "foo\n", "utf8")
    writeFileSync(path.join(sdk, "Schematics", "bar.h"), "bar\n", "utf8")
    let clock = 1000
    const fx = makeFilesystemGuardFixture({
      workspace,
      home,
      configuredRoots: { sdk, documentation: null, samples: null, staging: null },
      sessions: { s_research: { agent: "MSFS-Research-SubAgent" } },
      grantTtlMs: 50,
      now: () => clock,
    })
    const { guard, sessionMap, readRules, setUpdateHook } = fx
    const base = {
      tool: "read",
      agent: "MSFS-Research-SubAgent",
      sessionID: "s_research",
      input: { path: "SDK/Schematics/foo.h" },
    }

    // Missed execute.after is released by the tool success event.
    await guard.before({ ...base, id: "call_missed_after" })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h"])
    assert.deepEqual(sessionMap.get("s_research").metadata, {
      "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"],
    })
    await guard.onRuntimeEvent({
      type: "session.tool.success",
      data: { sessionID: "s_research", id: "call_missed_after" },
    })
    assert.deepEqual(readRules(), [])
    assert.deepEqual(sessionMap.get("s_research").metadata, {})
    assert.equal(guard.pendingState().grants.length, 0)

    // Missed execute.after and missed tool event are released on session idle.
    await guard.before({ ...base, id: "call_idle" })
    await guard.onRuntimeEvent({ type: "session.idle", data: { sessionID: "s_research" } })
    assert.deepEqual(readRules(), [])
    assert.deepEqual(sessionMap.get("s_research").metadata, {})
    assert.equal(guard.pendingState().grants.length, 0)

    // Without after or events, the TTL forces cleanup before the next call.
    await guard.before({ ...base, id: "call_stale" })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h"])
    clock += 100
    await guard.before({ ...base, id: "call_after_ttl", input: { path: "SDK/Schematics/bar.h" } })
    assert.deepEqual(readRules(), ["SDK/Schematics/bar.h"])
    await guard.after({ ...base, id: "call_after_ttl", input: { path: "SDK/Schematics/bar.h" } })
    assert.deepEqual(readRules(), [])
    guard.shutdown()

    // Restart reconciliation handles states on either side of each ordered
    // write boundary and preserves unrelated rules and metadata.
    const staleRule = { action: "read", resource: "SDK/Schematics/foo.h", effect: "allow" }
    const unrelatedRule = { action: "read", resource: "USER.md", effect: "allow" }
    const restartFx = makeFilesystemGuardFixture({
      workspace,
      home,
      configuredRoots: { sdk, documentation: null, samples: null, staging: null },
      sessions: {
        s_stale_archived: {
          archived: true,
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...staleRule }, { ...unrelatedRule }],
          metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
        },
        s_metadata_only_crash: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...unrelatedRule }],
          metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
        },
        s_unowned: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...staleRule }, { ...unrelatedRule }],
          metadata: { user: "keep" },
        },
      },
    })
    const restarted = restartFx.guard
    restartFx.setUpdateHook(async () => {
      throw new Error("startup cleanup rejected")
    })
    const failedStart = await restarted.reconcileAll({ releaseAll: true })
    assert.deepEqual(
      failedStart.failed.map((item) => item.sessionID).sort(),
      ["s_metadata_only_crash", "s_stale_archived"],
    )
    assert.deepEqual(restartFx.readRules("s_stale_archived"), ["SDK/Schematics/foo.h", "USER.md"])
    assert.match(restarted.pendingState().errors.s_stale_archived, /startup cleanup rejected/)

    restartFx.setUpdateHook(null)
    const evalRestart = {
      action: "read",
      sessionID: "s_stale_archived",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await restarted.onPermissionEvaluate(evalRestart)
    assert.equal(evalRestart.effect, "deny")
    assert.match(evalRestart.message, /Stale filesystem read grant removed/)
    assert.deepEqual(restartFx.readRules("s_stale_archived"), ["USER.md"])
    assert.deepEqual(restartFx.sessionMap.get("s_stale_archived").metadata, { user: "keep" })
    const evalMetadataOnly = {
      action: "read",
      sessionID: "s_metadata_only_crash",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await restarted.onPermissionEvaluate(evalMetadataOnly)
    assert.equal(evalMetadataOnly.effect, "deny")
    assert.deepEqual(restartFx.readRules("s_metadata_only_crash"), ["USER.md"])
    assert.deepEqual(restartFx.sessionMap.get("s_metadata_only_crash").metadata, { user: "keep" })
    assert.deepEqual(restartFx.readRules("s_unowned"), ["SDK/Schematics/foo.h", "USER.md"])
    assert.deepEqual(restartFx.sessionMap.get("s_unowned").metadata, { user: "keep" })

    const settled = await restarted.reconcileAll({ releaseAll: true })
    assert.deepEqual(settled.failed, [])
    assert.deepEqual(settled.cleaned, [])
    assert.deepEqual(restartFx.readRules("s_stale_archived"), ["USER.md"])
    assert.deepEqual(restartFx.readRules("s_unowned"), ["SDK/Schematics/foo.h", "USER.md"])

    // Graceful runtime shutdown also reconciles ledger-owned leftovers and
    // clears the scheduled timer.
    restartFx.setSession("s_shutdown", {
      agent: "MSFS-Research-SubAgent",
      permissions: [{ ...staleRule }, { ...unrelatedRule }],
      metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
    })
    await restarted.onRuntimeEvent({ type: "location.shutdown", data: {} })
    assert.deepEqual(restartFx.readRules("s_shutdown"), ["USER.md"])
    assert.deepEqual(restartFx.sessionMap.get("s_shutdown").metadata, { user: "keep" })
    assert.equal(restarted.pendingState().timerScheduled, false)
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

test("TTL expiry, timers, agent switch, and unscoped roles cannot reuse stale grants", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-fs-scope-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace")
    const sdk = path.join(workspace, "SDK")
    mkdirSync(path.join(sdk, "Schematics"), { recursive: true })
    mkdirSync(path.join(home), { recursive: true })
    writeFileSync(path.join(sdk, "Schematics", "foo.h"), "foo\n", "utf8")
    let clock = 5000
    let scheduled = null
    let timerClearCount = 0
    const timerSet = (fn, ms) => {
      const handle = {
        fn,
        ms,
        unrefCalled: false,
        unref() {
          this.unrefCalled = true
        },
      }
      scheduled = handle
      return handle
    }
    const timerClear = (handle) => {
      timerClearCount += 1
      if (scheduled === handle) scheduled = null
    }
    const unrelatedRule = { action: "read", resource: "USER.md", effect: "allow" }
    const fx = makeFilesystemGuardFixture({
      workspace,
      home,
      configuredRoots: { sdk, documentation: null, samples: null, staging: null },
      sessions: {
        s_research: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...unrelatedRule }],
          metadata: { user: "keep" },
        },
        s_agent: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...unrelatedRule }],
          metadata: { user: "keep" },
        },
      },
      grantTtlMs: 100,
      retryDelayMs: 25,
      now: () => clock,
      timerSet,
      timerClear,
    })
    const { guard, sessionMap, readRules } = fx
    const base = {
      tool: "read",
      agent: "MSFS-Research-SubAgent",
      sessionID: "s_research",
      input: { path: "SDK/Schematics/foo.h" },
    }

    // TTL expiry is detected in permission evaluation before pending state
    // exists; cleanup removes the rule and denies the current evaluation.
    await guard.before({ ...base, id: "call_ttl_eval" })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h", "USER.md"])
    assert.equal(scheduled?.ms, 100)
    assert.equal(scheduled?.unrefCalled, true)
    clock += 100
    const evalExpired = {
      action: "read",
      sessionID: "s_research",
      agent: "MSFS-Research-SubAgent",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalExpired)
    assert.equal(evalExpired.effect, "deny")
    assert.match(evalExpired.message, /Stale filesystem read grant removed/)
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.equal(guard.pendingState().grants.length, 0)
    assert.deepEqual(guard.pendingState().pendingSessions, [])

    // The scheduled TTL timer performs cleanup without any hook/pending state.
    await guard.before({ ...base, id: "call_ttl_timer" })
    assert.deepEqual(readRules(), ["SDK/Schematics/foo.h", "USER.md"])
    const expiryHandle = scheduled
    assert.equal(expiryHandle?.ms, 100)
    clock += 100
    await expiryHandle.fn()
    assert.deepEqual(readRules(), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_research").metadata, { user: "keep" })
    assert.equal(guard.pendingState().grants.length, 0)
    assert.equal(guard.pendingState().timerScheduled, false)

    // Agent switch without a delivered runtime event is detected by permission
    // evaluation: an unscoped role cannot reuse the research grant.
    const agentBase = {
      tool: "read",
      agent: "MSFS-Research-SubAgent",
      sessionID: "s_agent",
      input: { path: "SDK/Schematics/foo.h" },
    }
    await guard.before({ ...agentBase, id: "call_agent_switch_missed" })
    assert.deepEqual(readRules("s_agent"), ["SDK/Schematics/foo.h", "USER.md"])
    const evalSwitched = {
      action: "read",
      sessionID: "s_agent",
      agent: "build",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalSwitched)
    assert.equal(evalSwitched.effect, "deny")
    assert.match(evalSwitched.message, /Stale filesystem read grant removed/)
    assert.deepEqual(readRules("s_agent"), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_agent").metadata, { user: "keep" })
    assert.equal(guard.pendingState().grants.some((grant) => grant.sessionID === "s_agent"), false)

    // Delivered agent-selected event releases all plugin grants for the session.
    await guard.before({ ...agentBase, id: "call_agent_switch_event" })
    assert.deepEqual(readRules("s_agent"), ["SDK/Schematics/foo.h", "USER.md"])
    sessionMap.get("s_agent").agent = "build"
    await guard.onRuntimeEvent({
      type: "session.agent.selected",
      data: { sessionID: "s_agent", agent: "build", previous: "MSFS-Research-SubAgent" },
    })
    assert.deepEqual(readRules("s_agent"), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_agent").metadata, { user: "keep" })
    assert.equal(guard.pendingState().grants.some((grant) => grant.sessionID === "s_agent"), false)

    // Shutdown clears the active timer.
    sessionMap.get("s_agent").agent = "MSFS-Research-SubAgent"
    await guard.before({ ...agentBase, id: "call_before_shutdown" })
    assert.equal(guard.pendingState().timerScheduled, true)
    const beforeShutdownClear = timerClearCount
    guard.shutdown()
    assert.equal(guard.pendingState().timerScheduled, false)
    assert.equal(timerClearCount, beforeShutdownClear + 1)
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

test("startup list failures remain visible and retry through permission hooks, events, and timers", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-fs-list-retry-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace")
    const sdk = path.join(workspace, "SDK")
    mkdirSync(path.join(sdk, "Schematics"), { recursive: true })
    mkdirSync(home, { recursive: true })
    writeFileSync(path.join(sdk, "Schematics", "foo.h"), "foo\n", "utf8")
    let failList = true
    let clock = 10000
    let scheduled = null
    let timerClearCount = 0
    const timerSet = (fn, ms) => {
      const handle = { fn, ms, unref() {} }
      scheduled = handle
      return handle
    }
    const timerClear = (handle) => {
      timerClearCount += 1
      if (scheduled === handle) scheduled = null
    }
    const staleRule = { action: "read", resource: "SDK/Schematics/foo.h", effect: "allow" }
    const unrelatedRule = { action: "read", resource: "USER.md", effect: "allow" }
    const fx = makeFilesystemGuardFixture({
      workspace,
      home,
      configuredRoots: { sdk, documentation: null, samples: null, staging: null },
      sessions: {
        s_stale_hook: {
          agent: "MSFS-Research-SubAgent",
          permissions: [{ ...staleRule }, { ...unrelatedRule }],
          metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
        },
      },
      retryDelayMs: 25,
      now: () => clock,
      timerSet,
      timerClear,
      listHook: async () => {
        if (failList) throw new Error("session list unavailable")
      },
    })
    const { guard, sessionMap, readRules } = fx

    // Hook retry: list failure is visible, hook retries list, cleans, denies
    // stale target in the current evaluation.
    const failedList = await guard.reconcileAll({ releaseAll: true })
    assert.deepEqual(failedList.failed, [{ sessionID: "__list__", error: "session list unavailable" }])
    assert.equal(guard.pendingState().listPending, true)
    assert.match(guard.pendingState().listError, /session list unavailable/)
    assert.deepEqual(readRules("s_stale_hook"), ["SDK/Schematics/foo.h", "USER.md"])
    assert.equal(scheduled?.ms, 25)
    failList = false
    const evalHook = {
      action: "read",
      sessionID: "s_stale_hook",
      agent: "build",
      resources: ["SDK/Schematics/foo.h"],
      effect: "allow",
    }
    await guard.onPermissionEvaluate(evalHook)
    assert.equal(evalHook.effect, "deny")
    assert.equal(guard.pendingState().listPending, false)
    assert.equal(guard.pendingState().listError, null)
    assert.deepEqual(readRules("s_stale_hook"), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_stale_hook").metadata, { user: "keep" })

    // Event retry.
    fx.setSession("s_stale_event", {
      agent: "MSFS-Research-SubAgent",
      permissions: [{ ...staleRule }, { ...unrelatedRule }],
      metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
    })
    failList = true
    await guard.reconcileAll({ releaseAll: true })
    assert.equal(guard.pendingState().listPending, true)
    assert.deepEqual(readRules("s_stale_event"), ["SDK/Schematics/foo.h", "USER.md"])
    failList = false
    await guard.onRuntimeEvent({ type: "session.idle", data: { sessionID: "s_stale_event" } })
    assert.equal(guard.pendingState().listPending, false)
    assert.deepEqual(readRules("s_stale_event"), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_stale_event").metadata, { user: "keep" })

    // Timer retry.
    fx.setSession("s_stale_timer", {
      agent: "MSFS-Research-SubAgent",
      permissions: [{ ...staleRule }, { ...unrelatedRule }],
      metadata: { user: "keep", "msfs-cache.fsReadGrants": ["SDK/Schematics/foo.h"] },
    })
    failList = true
    await guard.reconcileAll({ releaseAll: true })
    assert.equal(guard.pendingState().listPending, true)
    assert.deepEqual(readRules("s_stale_timer"), ["SDK/Schematics/foo.h", "USER.md"])
    const retryHandle = scheduled
    assert.equal(retryHandle?.ms, 25)
    failList = false
    await retryHandle.fn()
    assert.equal(guard.pendingState().listPending, false)
    assert.equal(guard.pendingState().listError, null)
    assert.deepEqual(readRules("s_stale_timer"), ["USER.md"])
    assert.deepEqual(sessionMap.get("s_stale_timer").metadata, { user: "keep" })
    assert.equal(guard.pendingState().timerScheduled, false)
    guard.shutdown()
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})

test("root_search match paths are directly authorized for read across workspace-contained and external roots", async () => {
  const tmp = mkdtempSync(path.join(tmpdir(), "msfs-root-search-read-"))
  try {
    const home = path.join(tmp, "home")
    const workspace = path.join(tmp, "workspace Späce ü")
    mkdirSync(home, { recursive: true })
    mkdirSync(workspace, { recursive: true })
    const baseline = BASELINE
    const runConfig = (name, roots) => {
      const dir = path.join(tmp, name)
      mkdirSync(dir, { recursive: true })
      const cache = path.join(dir, "MSFS2024_informations.json")
      copyFileSync(baseline, cache)
      const configPath = path.join(dir, "config.json")
      const staging = path.join(dir, "staging")
      const state = path.join(dir, "state")
      const journal = path.join(dir, "journal")
      const backup = path.join(dir, "backup")
      const artifact = path.join(dir, "artifact")
      const log = path.join(dir, "log")
      writeFileSync(
        configPath,
        JSON.stringify(
          {
            paths: { cache, staging, state, journal, backup, artifact, log },
            sdk: {
              root: roots.sdk,
              documentation_root: roots.docs,
              samples_root: roots.samples,
            },
            features: { cache_apply_ordinary: true, cache_apply_structural: true },
          },
          null,
          2,
        ),
        "utf8",
      )
      return { name, configPath, cache, staging, ...roots }
    }
    const exercise = async (name, roots) => {
      const cfg = runConfig(name, roots)
      const env = { ...process.env, MSFS_ENGINE_CONFIG: cfg.configPath }
      const marker = `RootSearchMarker ${name}`
      for (const [rootName, filePath, content] of roots.cases) {
        mkdirSync(path.dirname(filePath), { recursive: true })
        writeFileSync(filePath, content.replace("{marker}", marker), "utf8")
      }
      const outcome = await invoke({
        env,
        agentChain: ["MSFS-Research-SubAgent"],
        toolName: "root_search",
        input: { pattern: marker },
      })
      assert.equal(outcome.parsed.ok, true, outcome.raw.content)
      const matches = outcome.parsed.result.matches
      assert.equal(matches.length, roots.cases.length)
      const configuredRoots = {
        sdk: path.resolve(roots.sdk),
        documentation: path.resolve(roots.docs),
        samples: path.resolve(roots.samples),
        staging: path.resolve(cfg.staging),
      }
      const sessions = new Map([
        [
          "s_root_search",
          { id: "s_root_search", location: { directory: workspace }, permissions: [], metadata: {} },
        ],
      ])
      const ctx = {
        session: {
          async get({ sessionID }) {
            const session = sessions.get(sessionID)
            if (!session) throw new Error(`session not found: ${sessionID}`)
            return structuredClone(session)
          },
          async update({ sessionID, permissions, metadata }) {
            const session = sessions.get(sessionID)
            if (Array.isArray(permissions)) session.permissions = permissions.map((rule) => ({ ...rule }))
            if (metadata !== undefined) session.metadata = { ...metadata }
            return structuredClone(session)
          },
        },
      }
      const guard = createFilesystemGuard({
        ctx,
        manifest: MANIFEST,
        engineRoot: ENGINE_ROOT,
        configuredRoots,
        home,
      })
      const seen = new Map()
      for (const [index, match] of matches.entries()) {
        const matchPath = match.path
        assert.equal(path.isAbsolute(matchPath), true, matchPath)
        const expected = roots.cases.find(([rootName, filePath]) => rootName === match.root)?.[1]
        assert.ok(expected, match.root)
        assert.equal(matchPath, path.resolve(expected))
        const content = readFileSync(matchPath, "utf8")
        assert.ok(content.includes(`RootSearchMarker ${name}`))
        seen.set(matchPath, content)
        const event = {
          tool: "read",
          agent: "MSFS-Research-SubAgent",
          sessionID: "s_root_search",
          id: `read_${name}_${index}`,
          input: { path: matchPath },
        }
        await guard.before(event)
        const current = sessions.get("s_root_search")
        const lexicalInsideWorkspace = isWithinPath(matchPath, workspace)
        if (lexicalInsideWorkspace) {
          const relative = path.relative(workspace, path.resolve(matchPath)).split(path.sep).join("/")
          assert.deepEqual(current.permissions, [{ action: "read", resource: relative, effect: "allow" }])
          assert.deepEqual(current.metadata["msfs-cache.fsReadGrants"], [relative])
        } else {
          assert.deepEqual(current.permissions, [])
        }
        assert.equal(readFileSync(matchPath, "utf8"), seen.get(matchPath))
        await guard.after(event)
        assert.deepEqual(sessions.get("s_root_search").permissions, [])
        assert.deepEqual(sessions.get("s_root_search").metadata, {})
      }
      assert.equal(seen.size, roots.cases.length)
    }

    const containedSdk = path.join(workspace, "SDK Späce ü")
    const containedDocs = path.join(workspace, "Docs O'Brien ü")
    const containedSamples = path.join(workspace, "Samples ü")
    await exercise("contained", {
      sdk: containedSdk,
      docs: containedDocs,
      samples: containedSamples,
      cases: [
        ["sdk", path.join(containedSdk, "Schematics", "foo header.h"), "// {marker}\nSdkContained\n"],
        ["docs", path.join(containedDocs, "public", "index guide.md"), "# {marker}\nDocsContained\n"],
        ["samples", path.join(containedSamples, "README ü.txt"), "{marker}\nSamplesContained\n"],
      ],
    })

    const externalRoot = path.join(tmp, "External roots Späce ü")
    const externalSdk = path.join(externalRoot, "SDK'ext")
    const externalDocs = path.join(externalRoot, "Docs separate")
    const externalSamples = path.join(externalRoot, "Samples separate")
    await exercise("external", {
      sdk: externalSdk,
      docs: externalDocs,
      samples: externalSamples,
      cases: [
        ["sdk", path.join(externalSdk, "header stress.h"), "// {marker}\nSdkExternal\n"],
        ["docs", path.join(externalDocs, "public", "index.md"), "# {marker}\nDocsExternal\n"],
        ["samples", path.join(externalSamples, "README extern ü.txt"), "{marker}\nSamplesExternal\n"],
      ],
    })

    // A configured root that is itself a symlink resolves consistently to the
    // same real target in root_search output and in guard containment checks.
    const realTarget = path.join(tmp, "Linked targets Späce ü")
    const realSdk = path.join(realTarget, "SDK target")
    const realDocs = path.join(realTarget, "Docs target")
    const realSamples = path.join(realTarget, "Samples target")
    for (const dir of [realSdk, path.join(realDocs, "public"), realSamples]) {
      mkdirSync(dir, { recursive: true })
    }
    const linkBase = path.join(tmp, "Linked roots alias ü")
    mkdirSync(linkBase, { recursive: true })
    const linkedSdk = path.join(linkBase, "sdk link")
    const linkedDocs = path.join(linkBase, "docs link")
    const linkedSamples = path.join(linkBase, "samples link")
    symlinkSync(realSdk, linkedSdk, "dir")
    symlinkSync(realDocs, linkedDocs, "dir")
    symlinkSync(realSamples, linkedSamples, "dir")
    await exercise("symlinked", {
      sdk: linkedSdk,
      docs: linkedDocs,
      samples: linkedSamples,
      cases: [
        ["sdk", path.join(realSdk, "linked header.h"), "// {marker}\nSdkLinked\n"],
        ["docs", path.join(realDocs, "public", "linked.md"), "# {marker}\nDocsLinked\n"],
        ["samples", path.join(realSamples, "linked sample.txt"), "{marker}\nSamplesLinked\n"],
      ],
    })
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
})


const PRODUCT_AGENT_FILES = {
  "OpenCode MSFS": "OpenCode MSFS.md",
  "msfs-cache-updater": "msfs-cache-updater.md",
  "MSFS-Research-SubAgent": "MSFS-Research-SubAgent.md",
  "MSFS-Source-Scout": "MSFS-Source-Scout.md",
  "MSFS-Cache-Writer-Subagent": "MSFS-Cache-Writer-Subagent.md",
  "plan-msfs": "plan-msfs.md",
  "triage-dump": "triage-dump.md",
}

const EXPECTED_PRODUCT_TOOLS = {
  "OpenCode MSFS": [
    "authority_get", "cache_lookup", "cache_status", "entry_get", "evidence_get", "evidence_mark",
    "glob", "grep", "question", "read", "result_get", "schema_summary", "skill", "subagent", "version_gate",
  ],
  "MSFS-Research-SubAgent": [
    "cache_lookup", "cache_status", "entry_get", "evidence_get", "evidence_mark", "evidence_register",
    "read", "result_get", "result_submit", "root_search", "schema_summary", "skill", "subagent", "version_gate",
    "webfetch", "websearch",
  ],
  "MSFS-Source-Scout": [
    "cache_lookup", "cache_status", "entry_get", "evidence_get", "evidence_register", "read",
    "result_get", "result_submit", "root_search", "schema_summary", "skill", "version_gate",
    "webfetch", "websearch",
  ],
  "msfs-cache-updater": [
    "authority_get", "authority_register", "cache_apply_structural", "cache_lookup", "cache_recover",
    "cache_status", "entry_get", "evidence_get", "evidence_mark", "glob", "grep", "ingest_recover",
    "question", "read", "result_get", "schema_summary", "skill", "subagent", "version_gate",
  ],
  "MSFS-Cache-Writer-Subagent": [
    "authority_get", "cache_apply_ordinary", "cache_lookup", "cache_status", "entry_get", "evidence_get",
    "result_get", "schema_summary", "skill", "version_gate",
  ],
  "plan-msfs": [
    "cache_lookup", "cache_status", "edit", "entry_get", "evidence_get", "glob", "grep",
    "opencode_worktree_remove", "question", "read", "result_get", "root_search", "schema_summary",
    "shell", "skill", "subagent", "version_gate", "webfetch", "websearch", "write",
  ],
  "triage-dump": ["glob", "grep", "question", "read", "skill"],
}

const PRODUCT_CORE_TOOLS = {
  "OpenCode MSFS": ["glob", "grep", "question", "read", "skill", "subagent"],
  "msfs-cache-updater": ["glob", "grep", "question", "read", "skill", "subagent"],
  "MSFS-Research-SubAgent": ["read", "skill", "subagent", "webfetch", "websearch"],
  "MSFS-Source-Scout": ["read", "skill", "webfetch", "websearch"],
  "MSFS-Cache-Writer-Subagent": ["skill"],
  "plan-msfs": ["edit", "glob", "grep", "question", "read", "shell", "skill", "subagent", "webfetch", "websearch", "write"],
  "triage-dump": ["execute", "glob", "grep", "question", "read", "skill", "subagent"],
}

function unquoteScalar(value) {
  const trimmed = value.trim()
  if (
    (trimmed.startsWith('"') && trimmed.endsWith('"')) ||
    (trimmed.startsWith("'") && trimmed.endsWith("'"))
  ) {
    return trimmed.slice(1, -1)
  }
  return trimmed
}

function loadFrontmatterPermissions(agentId) {
  const text = readFileSync(path.join(ENGINE_ROOT, "custom agent", PRODUCT_AGENT_FILES[agentId]), "utf8")
  const end = text.indexOf("\n---\n", 4)
  assert.ok(end > 0, `frontmatter ${agentId}`)
  const lines = text.slice(4, end).split("\n")
  const rules = []
  let inPermissions = false
  let current = null
  for (const rawLine of lines) {
    const line = rawLine.replace(/\s+$/, "")
    if (!inPermissions) {
      if (line.trim() === "permissions:") inPermissions = true
      continue
    }
    if (!line.trim() || line.trim().startsWith("#")) continue
    if (line.startsWith("  - ")) {
      if (current) rules.push(current)
      current = {}
      const content = line.slice(4)
      const separator = content.indexOf(":")
      assert.ok(separator > 0, `permission item ${agentId}: ${line}`)
      current[content.slice(0, separator).trim()] = unquoteScalar(content.slice(separator + 1))
      continue
    }
    if (line.startsWith("    ") && current) {
      const content = line.trim()
      const separator = content.indexOf(":")
      assert.ok(separator > 0, `permission field ${agentId}: ${line}`)
      current[content.slice(0, separator).trim()] = unquoteScalar(content.slice(separator + 1))
      continue
    }
    if (!line.startsWith(" ")) {
      if (current) rules.push(current)
      current = null
      inPermissions = false
    }
  }
  if (current) rules.push(current)
  return rules.filter((rule) => rule && rule.action && rule.resource && rule.effect)
}

function globToRegExp(pattern) {
  const escaped = String(pattern)
    .replace(/[.+^${}()|[\]\\]/g, "\\$&")
    .replace(/\*/g, ".*")
    .replace(/\?/g, ".")
  return new RegExp(`^${escaped}$`)
}

function ruleMatchesAction(ruleAction, action) {
  try {
    return globToRegExp(ruleAction).test(action)
  } catch {
    return false
  }
}

function lastPermissionEffect(permissions, action, resource = "*") {
  let effect = "allow"
  for (const rule of permissions) {
    if (!rule || typeof rule !== "object") continue
    if (!ruleMatchesAction(rule.action, action)) continue
    if (!ruleMatchesAction(rule.resource, resource)) continue
    effect = rule.effect
  }
  return effect
}

function actionHidden(permissions, action) {
  const matching = permissions.filter((rule) => rule && ruleMatchesAction(rule.action, action))
  if (matching.length === 0) return false
  return matching.every((rule) => rule.effect === "deny")
}

function syntheticProductAgents(extraAgents = []) {
  const agents = PRODUCT_AGENT_IDS.map((id) => ({
    id,
    name: id,
    permissions: loadFrontmatterPermissions(id).map((rule) => ({ ...rule })),
  }))
  return [...agents, ...extraAgents]
}

function visibleToolsForAgent(agentId, permissions) {
  const tools = []
  for (const spec of MANIFEST.tools) tools.push({ name: spec.name, action: spec.action })
  for (const action of NATIVE_EXTRA_DENY_ACTIONS) tools.push({ name: action, action })
  for (const name of PRODUCT_CORE_TOOLS[agentId]) tools.push({ name, action: name })
  if (agentId === "plan-msfs") tools.push({ name: "opencode_worktree_remove", action: "edit" })
  return tools
    .filter((tool) => !actionHidden(permissions, tool.action))
    .map((tool) => tool.name)
    .sort()
}

test("plugin registration passes permission metadata for every tool and shared actions", () => {
  const source = readFileSync(path.join(PLUGIN_DIR, "index.ts"), "utf8")
  assert.match(source, /options:\s*\{\s*permission:\s*spec\.action\s*\}/)
  assert.equal(MANIFEST.tools.length, 17)
  const actions = new Set(MANIFEST.tools.map((spec) => spec.action))
  assert.equal(actions.size, 15)
  for (const spec of MANIFEST.tools) {
    assert.ok(MANIFEST.policy[spec.action], `policy for ${spec.action}`)
    assert.ok(actions.has(spec.action))
  }
  const byName = Object.fromEntries(MANIFEST.tools.map((spec) => [spec.name, spec.action]))
  assert.equal(byName.cache_lookup, "msfs_cache_lookup")
  assert.equal(byName.entry_get, "msfs_cache_lookup")
  assert.equal(byName.result_get, "msfs_registry_read")
  assert.equal(byName.evidence_get, "msfs_registry_read")
  // The registration loop must apply the manifest action for every tool,
  // including tools that share an action.
  assert.match(source, /for \(const registeredSpec of manifest\.tools\)/)
  const exposureCall = source.indexOf("applyRuntimeExposureTightening(ctx, manifest)")
  const toolTransform = source.indexOf("ctx.tool.transform")
  assert.ok(exposureCall > 0 && toolTransform > exposureCall, "agent exposure tightening must run before tool exposure")
  assert.ok(source.indexOf("createExposureGuard({ manifest })") > 0)
})

test("runtime agent exposure transform targets exactly product agents and is idempotent", () => {
  const untouched = [
    { id: "build", permissions: [{ action: "*", resource: "*", effect: "allow" }] },
    { id: "plan", permissions: [{ action: "edit", resource: "*", effect: "deny" }, { action: "edit", resource: "~/.opencode/plan/**", effect: "allow" }] },
    { id: "general", permissions: [{ action: "*", resource: "*", effect: "allow" }] },
    { id: "explore", permissions: [{ action: "*", resource: "*", effect: "deny" }, { action: "read", resource: "*", effect: "allow" }] },
    { id: "architect", permissions: [{ action: "subagent", resource: "developer", effect: "allow" }] },
    { id: "OpenCode MSFS-extra", permissions: [] },
    { id: "triage-dump-copy", permissions: [] },
  ]
  const beforeUntouched = JSON.parse(JSON.stringify(untouched))
  const agents = syntheticProductAgents(untouched)
  // Existing later allow must be followed by a last-match deny on the next pass.
  const research = agents.find((agent) => agent.id === "MSFS-Research-SubAgent")
  research.permissions.push({ action: "opencode_session_prompt", resource: "*", effect: "allow" })
  const editor = { list: () => agents }
  const first = applyAgentExposureTightening(editor, MANIFEST)
  assert.deepEqual(first.targeted, [...PRODUCT_AGENT_IDS])
  assert.equal(first.appendedRules > 0, true)
  assert.equal(lastPermissionEffect(research.permissions, "subagent", "MSFS-Source-Scout"), "allow")
  for (const deniedTarget of ["OpenCode MSFS", "msfs-cache-updater", "MSFS-Research-SubAgent", "MSFS-Cache-Writer-Subagent", "plan-msfs", "triage-dump", "general", "*"]) {
    assert.equal(lastPermissionEffect(research.permissions, "subagent", deniedTarget), "deny", `research subagent ${deniedTarget}`)
  }
  const rootAgent = agents.find((agent) => agent.id === "OpenCode MSFS")
  for (const deniedTarget of ["MSFS-Source-Scout", "MSFS-Cache-Writer-Subagent", "triage-dump", "build"]) {
    assert.equal(lastPermissionEffect(rootAgent.permissions, "subagent", deniedTarget), "deny", `root subagent ${deniedTarget}`)
  }
  for (const allowedTarget of ["msfs-cache-updater", "plan-msfs", "MSFS-Research-SubAgent", "general"]) {
    assert.equal(lastPermissionEffect(rootAgent.permissions, "subagent", allowedTarget), "allow", `root subagent ${allowedTarget}`)
  }
  for (const id of PRODUCT_AGENT_IDS) {
    const agent = agents.find((item) => item.id === id)
    const rules = agent.permissions
    for (const action of NATIVE_EXTRA_DENY_ACTIONS) {
      assert.equal(lastPermissionEffect(rules, action), "deny", `${id}:${action}`)
      const exact = rules.filter((rule) => rule.action === action && rule.resource === "*" && rule.effect === "deny")
      assert.equal(exact.length, 1, `${id}: duplicate ${action}`)
    }
    if (id === TRIAGE_AGENT_ID) {
      for (const action of triageMsfsActions(MANIFEST)) {
        assert.equal(lastPermissionEffect(rules, action), "deny", `triage:${action}`)
      }
      assert.equal(lastPermissionEffect(rules, "execute"), "deny")
      assert.equal(lastPermissionEffect(rules, "subagent"), "deny")
      for (const action of ["read", "glob", "grep", "question", "skill"]) {
        assert.notEqual(lastPermissionEffect(rules, action), "deny", `triage allowed ${action}`)
      }
    } else {
      assert.equal(exposureDenyActionsForAgent(id, MANIFEST).includes("execute"), false)
    }
  }
  const snapshotAfterFirst = JSON.parse(JSON.stringify(agents))
  const second = applyAgentExposureTightening(editor, MANIFEST)
  assert.equal(second.appendedRules, 0)
  assert.deepEqual(agents, snapshotAfterFirst)
  // Reload path: fresh agent objects rebuilt from frontmatter get the same rules.
  const reloadedAgents = syntheticProductAgents()
  const reloadSummary = applyAgentExposureTightening({ list: () => reloadedAgents }, MANIFEST)
  assert.equal(reloadSummary.appendedRules, first.appendedRules)
  for (const decoy of untouched) {
    const after = agents.find((agent) => agent.id === decoy.id)
    assert.deepEqual(after.permissions, beforeUntouched.find((agent) => agent.id === decoy.id).permissions, decoy.id)
  }
})

test("runtime agent exposure transform fails closed when API or shape is unavailable", async () => {
  await assert.rejects(() => applyRuntimeExposureTightening({}, MANIFEST), /E_PLUGIN_EXPOSURE/)
  await assert.rejects(
    () => applyRuntimeExposureTightening({ agent: { transform: "no" } }, MANIFEST),
    /E_PLUGIN_EXPOSURE/,
  )
  await assert.rejects(
    () => applyRuntimeExposureTightening({ agent: { transform: async () => { throw new Error("E_PLUGIN_EXPOSURE: transform failed") } } }, MANIFEST),
    /E_PLUGIN_EXPOSURE/,
  )
  await assert.rejects(
    () =>
      applyRuntimeExposureTightening(
        { agent: { transform: async (callback) => callback({}) } },
        MANIFEST,
      ),
    /E_PLUGIN_EXPOSURE/,
  )
  await assert.rejects(
    () =>
      applyRuntimeExposureTightening(
        { agent: { transform: async (callback) => callback({ list: () => "bad" }) } },
        MANIFEST,
      ),
    /E_PLUGIN_EXPOSURE/,
  )
  const missingOne = syntheticProductAgents().filter((agent) => agent.id !== TRIAGE_AGENT_ID)
  await assert.rejects(
    () =>
      applyRuntimeExposureTightening(
        { agent: { transform: async (callback) => callback({ list: () => missingOne }) } },
        MANIFEST,
      ),
    /E_PLUGIN_EXPOSURE/,
  )
  // OpenCode 2.6.5 invokes local plugin transforms before the config agent
  // plugin adds custom agents: missing scoped agents are created through the
  // supported editor.update shape and still receive the deny rules.
  const earlyAgents = [{ id: "build", permissions: [{ action: "*", resource: "*", effect: "allow" }] }]
  let updateCalls = 0
  const earlyEditor = {
    list: () => earlyAgents,
    update(id, mutate) {
      updateCalls += 1
      let agent = earlyAgents.find((item) => item.id === id)
      if (!agent) {
        agent = { id, permissions: [{ action: "*", resource: "*", effect: "allow" }] }
        earlyAgents.push(agent)
      }
      mutate(agent)
      agent.id = id
    },
  }
  const earlySummary = await applyRuntimeExposureTightening(
    { agent: { transform: async (callback) => callback(earlyEditor) } },
    MANIFEST,
  )
  assert.equal(updateCalls, PRODUCT_AGENT_IDS.length)
  assert.deepEqual(earlySummary.created, [...PRODUCT_AGENT_IDS])
  assert.equal(earlyAgents.find((agent) => agent.id === "build").permissions.length, 1)
  for (const id of PRODUCT_AGENT_IDS) {
    const agent = earlyAgents.find((item) => item.id === id)
    assert.ok(agent.permissions.some((rule) => rule.action === "opencode_session_prompt" && rule.effect === "deny"))
  }
  const earlyTriage = earlyAgents.find((agent) => agent.id === TRIAGE_AGENT_ID)
  assert.equal(lastPermissionEffect(earlyTriage.permissions, "execute"), "deny")
  assert.equal(lastPermissionEffect(earlyTriage.permissions, "subagent"), "deny")
  assert.ok(earlyTriage.permissions.some((rule) => rule.action === "msfs_root_search" && rule.effect === "deny"))
  const earlySnapshot = JSON.parse(JSON.stringify(earlyAgents))
  const earlyRepeat = applyAgentExposureTightening(earlyEditor, MANIFEST)
  assert.equal(earlyRepeat.appendedRules, 0)
  assert.deepEqual(earlyRepeat.created, [])
  assert.deepEqual(earlyAgents, earlySnapshot)
  const missingPermissions = syntheticProductAgents().map((agent) =>
    agent.id === "plan-msfs" ? { ...agent, permissions: null } : agent,
  )
  await assert.rejects(
    () =>
      applyRuntimeExposureTightening(
        { agent: { transform: async (callback) => callback({ list: () => missingPermissions }) } },
        MANIFEST,
      ),
    /E_PLUGIN_EXPOSURE/,
  )
  assert.throws(() => triageMsfsActions({ tools: "bad" }), /E_PLUGIN_EXPOSURE/)
  // Valid supported transform applies the rules; a deferred callback shape
  // (OpenCode 2.6.5 behavior) still reports scheduling without pretending the
  // callback already ran, while invalid callback shapes throw.
  const agents = syntheticProductAgents()
  const summary = await applyRuntimeExposureTightening(
    { agent: { transform: async (callback) => callback({ list: () => agents }) } },
    MANIFEST,
  )
  assert.deepEqual(summary.targeted, [...PRODUCT_AGENT_IDS])
  assert.equal(Object.keys(summary.agents).sort().join("|"), [...PRODUCT_AGENT_IDS].sort().join("|"))
  const deferred = await applyRuntimeExposureTightening(
    { agent: { transform: async () => ({}) } },
    MANIFEST,
  )
  assert.equal(deferred.scheduled, true)
  assert.equal(deferred.applied, undefined)
  await assert.rejects(
    () =>
      applyRuntimeExposureTightening(
        { agent: { transform: async (callback) => callback({ list: () => [] }) } },
        MANIFEST,
      ),
    /E_PLUGIN_EXPOSURE/,
  )
})

test("exposure transform yields expected per-role tool isolation and preserves allowed plugin tools", () => {
  const agents = syntheticProductAgents()
  applyAgentExposureTightening({ list: () => agents }, MANIFEST)
  for (const id of PRODUCT_AGENT_IDS) {
    const agent = agents.find((item) => item.id === id)
    const visible = visibleToolsForAgent(id, agent.permissions)
    assert.deepEqual(visible, [...EXPECTED_PRODUCT_TOOLS[id]].sort(), id)
    for (const hiddenAction of NATIVE_EXTRA_DENY_ACTIONS) {
      assert.equal(visible.includes(hiddenAction), false, `${id}:${hiddenAction}`)
    }
  }
  // Shared plugin action mapping: allowed shared-action tools remain, denied
  // shared-action tools disappear together.
  const research = agents.find((agent) => agent.id === "MSFS-Research-SubAgent")
  const researchVisible = visibleToolsForAgent(research.id, research.permissions)
  for (const allowed of ["schema_summary", "cache_lookup", "entry_get", "result_get", "evidence_get", "result_submit", "evidence_register", "root_search"]) {
    assert.ok(researchVisible.includes(allowed), `research allowed ${allowed}`)
  }
  for (const denied of ["authority_get", "cache_apply_ordinary", "cache_apply_structural", "cache_recover", "ingest_recover"]) {
    assert.equal(researchVisible.includes(denied), false, `research denied ${denied}`)
  }
  const writer = agents.find((agent) => agent.id === "MSFS-Cache-Writer-Subagent")
  const writerVisible = visibleToolsForAgent(writer.id, writer.permissions)
  assert.ok(writerVisible.includes("cache_apply_ordinary"))
  assert.ok(writerVisible.includes("result_get"))
  assert.equal(writerVisible.includes("root_search"), false)
  const scout = agents.find((agent) => agent.id === "MSFS-Source-Scout")
  const scoutVisible = visibleToolsForAgent(scout.id, scout.permissions)
  assert.ok(scoutVisible.includes("evidence_register"))
  assert.equal(scoutVisible.includes("evidence_mark"), false)
  const triage = agents.find((agent) => agent.id === "triage-dump")
  const triageVisible = visibleToolsForAgent(triage.id, triage.permissions)
  assert.deepEqual(triageVisible, ["glob", "grep", "question", "read", "skill"])
  const planner = agents.find((agent) => agent.id === "plan-msfs")
  const plannerVisible = visibleToolsForAgent(planner.id, planner.permissions)
  assert.ok(plannerVisible.includes("opencode_worktree_remove"))
  assert.ok(plannerVisible.includes("edit"))
})

test("defense-in-depth execution guard blocks hidden extras and Triage escalations only", async () => {
  const guard = createExposureGuard({ manifest: MANIFEST })
  const allowedByRole = {
    "OpenCode MSFS": ["read", "glob", "grep", "question", "skill", "subagent", "cache_lookup", "schema_summary", "result_get"],
    "MSFS-Research-SubAgent": ["read", "skill", "subagent", "webfetch", "websearch", "root_search", "cache_lookup", "result_submit", "result_get", "evidence_register", "schema_summary"],
    "MSFS-Source-Scout": ["read", "skill", "webfetch", "websearch", "root_search", "result_submit", "evidence_register"],
    "msfs-cache-updater": ["read", "glob", "grep", "question", "skill", "subagent", "cache_apply_structural", "authority_register", "ingest_recover"],
    "MSFS-Cache-Writer-Subagent": ["skill", "cache_apply_ordinary", "result_get", "schema_summary"],
    "plan-msfs": ["read", "edit", "write", "shell", "websearch", "subagent", "opencode_worktree_remove"],
    "triage-dump": ["read", "glob", "grep", "question", "skill"],
  }
  const callableInfo = (tool) => ({ id: tool, name: tool, description: "probe", input: {}, execute: async () => ({}) })
  for (const agent of PRODUCT_AGENT_IDS) {
    for (const tool of NATIVE_EXTRA_DENY_ACTIONS) {
      await assert.rejects(
        () => guard.before({ agent, tool, info: callableInfo(tool) }),
        /E_TOOL_EXPOSURE/,
        `${agent}:${tool}`,
      )
      // Unavailable tools (no resolved tool definition) are delegated to the
      // runtime's normal "No tool named" error path.
      await guard.before({ agent, tool })
    }
    for (const tool of allowedByRole[agent]) {
      await guard.before({ agent, tool, info: callableInfo(tool) })
    }
  }
  for (const tool of [...triageMsfsActions(MANIFEST), "execute", "subagent", "cache_lookup", "schema_summary", "msfs.cache_lookup", "msfs_cache_lookup"]) {
    await assert.rejects(
      () => guard.before({ agent: "triage-dump", tool, info: callableInfo(tool) }),
      /E_TOOL_EXPOSURE/,
      `triage:${tool}`,
    )
    await guard.before({ agent: "triage-dump", tool })
  }
  // Non-scoped agents are untouched by the product guard.
  for (const [agent, tool] of [
    ["build", "opencode_session_prompt"],
    ["build", "execute"],
    ["plan", "generate_image"],
    ["general", "automation_create"],
    ["explore", "classify"],
    ["architect", "opencode_session_create"],
  ]) {
    await guard.before({ agent, tool, info: callableInfo(tool) })
  }
})

test("allowed plugin tools remain executable while denied profiles remain enforced", async () => {
  const env = makeEnv()
  try {
    const summary = await invoke({
      env,
      agentChain: ["MSFS-Research-SubAgent", "msfs-cache-updater", "msfs-orchestrator"],
      toolName: "schema_summary",
      input: {},
    })
    assert.equal(summary.parsed.ok, true, summary.raw.content)
    assert.equal(summary.parsed.action, "msfs_schema_summary")
    await assert.rejects(
      () =>
        invoke({
          env,
          agentChain: ["MSFS-Research-SubAgent", "msfs-cache-updater", "msfs-orchestrator"],
          toolName: "authority_get",
          input: { authorityRef: "auth_missing" },
        }),
      /Permission denied: msfs_authority_get/,
    )
    const triage = await invoke({
      env,
      agentChain: ["triage-dump"],
      toolName: "schema_summary",
      input: {},
      permissionMode: "allowAll",
    })
    assert.equal(triage.parsed.ok, false)
    assert.equal(triage.parsed.code, "E_CALLER_ROLE")
  } finally {
    rmSync(env.tmp, { recursive: true, force: true })
  }
})

test("result_submit schema exposes structured statusValues enum and optional legacy status", () => {
  const submitSpec = MANIFEST.tools.find((tool) => tool.name === "result_submit")
  assert.ok(submitSpec)
  for (const contract of ["research-result", "scout-result"]) {
    const variant = submitSpec.inputSchema.properties.draft.anyOf.find(
      (entry) => entry.properties?.contract?.const === contract,
    )
    assert.ok(variant, contract)
    const finding = variant.properties.findings.items
    assert.ok(!finding.required.includes("status"), `${contract} status must be optional`)
    assert.ok(finding.required.includes("statusValues"), `${contract} statusValues must be required`)
    assert.ok(finding.properties.statusValues.items.enum.includes("unknown"))
    assert.match(finding.properties.statusValues.description, /Preferred structured ordered status enum/i)
    assert.match(finding.properties.status.description, /Optional legacy explicit Markdown status/i)
  }
})

test("runtime recognizes repeated identical status validation failures without skipping validation", async () => {
  const fixturePath = path.join(ENGINE_ROOT, "tests", "fixtures", "m9_16_02_failed_result_submits.json")
  const failedPayloads = JSON.parse(readFileSync(fixturePath, "utf8"))
  assert.equal(failedPayloads.length, 35)
  const runtime = makeRuntime(["MSFS-Research-SubAgent"])
  const spec = toolSpecByName(MANIFEST, "result_submit")
  assert.ok(spec)
  const observed = []
  const fakeRunEngine = async (options) => {
    const args = options.stdin.arguments
    observed.push(structuredClone(args))
    const status = args?.draft?.findings?.[0]?.status
    if (status === "`unknown`") {
      return {
        code: 0,
        stdout: JSON.stringify({
          ok: true,
          tool: "result_submit",
          action: "msfs_result_submit",
          result: { ok: true, resultId: "res_mock", created: true, alreadyKnownRef: false },
        }),
        stderr: "",
        timedOut: false,
        cancelled: false,
        error: null,
        durationMs: 1,
      }
    }
    return {
      code: 1,
      stdout: "",
      stderr: JSON.stringify({
        error: {
          code: "E_CONTRACT_INVALID",
          message: "result draft validation failed",
          details: {
            errors: [
              {
                code: "E_STATUS_MISMATCH",
                path: "$.findings[0].status",
                message: "status must contain at least one backticked allowed status value",
              },
            ],
          },
        },
      }),
      timedOut: false,
      cancelled: false,
      error: null,
      durationMs: 1,
    }
  }
  const run = async (input) => {
    const result = await executeTool({
      ctx: runtime.ctx,
      manifest: MANIFEST,
      spec,
      input,
      context: runtime.context,
      engineRoot: ENGINE_ROOT,
      python: PYTHON,
      env: {},
      timeoutMs: 10000,
      deps: { runEngineProcess: fakeRunEngine, recordLedger: async () => ({ ok: true }) },
    })
    return JSON.parse(result.content)
  }

  // Reproduce all 35 M9.16.02 payloads: every payload reaches the engine/validator.
  for (let index = 0; index < failedPayloads.length; index += 1) {
    const parsed = await run(failedPayloads[index])
    assert.equal(observed.length, index + 1)
    assert.equal(observed.at(-1).draft.findings[0].status, "`")
    if (index === 0) {
      assert.equal(parsed.code, "E_CONTRACT_INVALID")
      assert.equal(parsed.underlyingCode, undefined)
    } else {
      assert.equal(parsed.code, "E_RESULT_SUBMIT_REPEATED_INVALID")
      assert.equal(parsed.underlyingCode, "E_CONTRACT_INVALID")
      assert.equal(parsed.details.repeatedError.repeatCount, index + 1)
      assert.equal(parsed.details.repeatedError.path, "$.findings[0].status")
      assert.equal(parsed.details.errors[0].code, "E_STATUS_MISMATCH")
    }
  }

  // A valid correction is still accepted and clears prior failure state.
  const fixed = structuredClone(failedPayloads[0])
  fixed.draft.findings[0].status = "`unknown`"
  const accepted = await run(fixed)
  assert.equal(observed.length, 36)
  assert.equal(observed.at(-1).draft.findings[0].status, "`unknown`")
  assert.equal(accepted.ok, true)
  // Same invalid payload after success starts a fresh count (not carried over).
  const fresh = await run(failedPayloads[0])
  assert.equal(observed.length, 37)
  assert.equal(fresh.code, "E_CONTRACT_INVALID")

  // Unrelated edits while the offending status value is unchanged are recognized as repeats.
  const changedElsewhere = structuredClone(failedPayloads[0])
  changedElsewhere.draft.findings[0].notes = "unrelated changed note"
  const repeated = await run(changedElsewhere)
  assert.equal(observed.length, 38)
  assert.equal(observed.at(-1).draft.findings[0].notes, "unrelated changed note")
  assert.equal(repeated.code, "E_RESULT_SUBMIT_REPEATED_INVALID")
  assert.equal(repeated.details.repeatedError.repeatCount, 2)

  // A new correction attempt of the offending field is validated as a fresh error, then repeated if unchanged.
  const correctedAttempt = structuredClone(failedPayloads[0])
  correctedAttempt.draft.findings[0].status = "`bogus"
  const freshAttempt = await run(correctedAttempt)
  assert.equal(observed.length, 39)
  assert.equal(observed.at(-1).draft.findings[0].status, "`bogus")
  assert.equal(freshAttempt.code, "E_CONTRACT_INVALID")
  assert.equal(freshAttempt.underlyingCode, undefined)
  const repeatedAttempt = await run(correctedAttempt)
  assert.equal(observed.length, 40)
  assert.equal(repeatedAttempt.code, "E_RESULT_SUBMIT_REPEATED_INVALID")
  assert.equal(repeatedAttempt.details.repeatedError.repeatCount, 2)
})
