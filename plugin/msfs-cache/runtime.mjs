import { spawn } from "node:child_process"
import { randomUUID } from "node:crypto"
import { existsSync, readFileSync } from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"

export const PLUGIN_ID = "msfs-cache"
export const MANIFEST_VERSION = 1
export const DEFAULT_TIMEOUT_MS = 30000
export const DEFAULT_SETUP_TIMEOUT_MS = 10000
export const DEFAULT_LEDGER_TIMEOUT_MS = 5000
export const INSTALL_POINTER_FILE = "install.json"

export function resolveEngineRoot(pluginUrl = import.meta.url, env = process.env) {
  const configured = env?.MSFS_ENGINE_ROOT
  if (typeof configured === "string" && configured.trim()) {
    const root = path.resolve(configured)
    if (existsSync(path.join(root, "msfs_engine", "__init__.py"))) return root
    throw new Error(`E_PLUGIN_ENGINE_ROOT: configured MSFS_ENGINE_ROOT has no msfs_engine package: ${root}`)
  }
  let dir = path.dirname(fileURLToPath(pluginUrl))
  for (let i = 0; i < 8; i += 1) {
    if (existsSync(path.join(dir, "msfs_engine", "__init__.py"))) return dir
    const parent = path.dirname(dir)
    if (parent === dir) break
    dir = parent
  }
  throw new Error("E_PLUGIN_ENGINE_ROOT: cannot locate msfs_engine package; set MSFS_ENGINE_ROOT")
}

export function resolvePython(env = process.env) {
  if (typeof env?.MSFS_ENGINE_PYTHON === "string" && env.MSFS_ENGINE_PYTHON.trim()) {
    return env.MSFS_ENGINE_PYTHON
  }
  return process.platform === "win32" ? "python" : "python3"
}

export function loadInstalledRuntime(pluginUrl = import.meta.url, env = process.env) {
  const pluginDir = path.dirname(fileURLToPath(pluginUrl))
  const pointerPath = path.join(pluginDir, INSTALL_POINTER_FILE)
  let pointer = null
  if (existsSync(pointerPath)) {
    let parsed
    try {
      parsed = JSON.parse(readFileSync(pointerPath, "utf8"))
    } catch (err) {
      throw new Error(`E_PLUGIN_INSTALL_CONFIG: cannot read ${INSTALL_POINTER_FILE}: ${err?.message || String(err)}`)
    }
    if (
      !parsed ||
      typeof parsed !== "object" ||
      typeof parsed.engineRoot !== "string" ||
      !parsed.engineRoot.trim() ||
      typeof parsed.engineConfig !== "string" ||
      !parsed.engineConfig.trim() ||
      typeof parsed.python !== "string" ||
      !parsed.python.trim()
    ) {
      throw new Error(`E_PLUGIN_INSTALL_CONFIG: ${INSTALL_POINTER_FILE} requires engineRoot, engineConfig and python strings`)
    }
    pointer = parsed
  }
  const envRoot = typeof env?.MSFS_ENGINE_ROOT === "string" ? env.MSFS_ENGINE_ROOT.trim() : ""
  const envPython = typeof env?.MSFS_ENGINE_PYTHON === "string" ? env.MSFS_ENGINE_PYTHON.trim() : ""
  const envConfig = typeof env?.MSFS_ENGINE_CONFIG === "string" ? env.MSFS_ENGINE_CONFIG.trim() : ""
  let engineRoot
  if (envRoot) {
    engineRoot = path.resolve(envRoot)
    if (!existsSync(path.join(engineRoot, "msfs_engine", "__init__.py"))) {
      throw new Error(`E_PLUGIN_ENGINE_ROOT: configured MSFS_ENGINE_ROOT has no msfs_engine package: ${engineRoot}`)
    }
  } else if (pointer) {
    engineRoot = path.resolve(pointer.engineRoot)
    if (!existsSync(path.join(engineRoot, "msfs_engine", "__init__.py"))) {
      throw new Error(`E_PLUGIN_ENGINE_ROOT: installed engineRoot has no msfs_engine package: ${engineRoot}`)
    }
  } else {
    engineRoot = resolveEngineRoot(pluginUrl, env)
  }
  const python = envPython || pointer?.python || resolvePython(env)
  const configPath = envConfig || (pointer ? path.resolve(pointer.engineConfig) : null)
  if (configPath && !existsSync(configPath)) {
    throw new Error(`E_PLUGIN_INSTALL_CONFIG: configured engineConfig does not exist: ${configPath}`)
  }
  return {
    engineRoot,
    python,
    configPath,
    pointerPath: pointer ? pointerPath : null,
    source: envRoot || envPython || envConfig ? "environment" : pointer ? "install.json" : "discovery",
  }
}


export function timeoutFromEnv(env, name, fallbackMs) {
  const raw = env?.[name]
  if (raw === undefined || raw === null || String(raw).trim() === "") return fallbackMs
  const parsed = Number(raw)
  if (!Number.isFinite(parsed) || parsed <= 0) {
    throw new Error(`E_PLUGIN_CONFIG: ${name} must be a positive number of milliseconds`)
  }
  return Math.floor(parsed)
}

export function runEngineProcess({
  engineRoot,
  python,
  args,
  stdin,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  signal,
  env,
}) {
  return new Promise((resolve) => {
    const started = Date.now()
    let child
    let stdout = ""
    let stderr = ""
    let settled = false
    let timedOut = false
    let cancelled = false
    let spawnError = null
    let killTimer = null
    let timeoutTimer = null

    const finish = (code, exitSignal) => {
      if (settled) return
      settled = true
      if (timeoutTimer) clearTimeout(timeoutTimer)
      if (killTimer) clearTimeout(killTimer)
      if (signal && abortHandler) {
        try {
          signal.removeEventListener("abort", abortHandler)
        } catch {}
      }
      resolve({
        code,
        signal: exitSignal,
        stdout,
        stderr,
        timedOut,
        cancelled,
        error: spawnError,
        durationMs: Date.now() - started,
      })
    }

    const terminate = (gracefulSignal = "SIGTERM") => {
      if (!child || settled) return
      try {
        if (process.platform !== "win32" && child.pid) {
          process.kill(-child.pid, gracefulSignal)
        } else {
          child.kill(gracefulSignal)
        }
      } catch {
        try {
          child.kill(gracefulSignal)
        } catch {}
      }
      if (!killTimer) {
        killTimer = setTimeout(() => {
          try {
            if (child && !settled) {
              if (process.platform !== "win32" && child.pid) process.kill(-child.pid, "SIGKILL")
              else child.kill("SIGKILL")
            }
          } catch {}
        }, 250)
        killTimer.unref?.()
      }
    }

    const abortHandler = () => {
      if (settled) return
      cancelled = true
      terminate()
    }

    if (signal && signal.aborted) {
      cancelled = true
      finish(null, null)
      return
    }

    try {
      const childEnv = { ...process.env }
      for (const [key, value] of Object.entries(env || {})) {
        if (typeof value === "string") childEnv[key] = value
      }
      child = spawn(python, ["-B", "-m", "msfs_engine", ...args], {
        cwd: engineRoot,
        env: childEnv,
        shell: false,
        windowsHide: true,
        detached: process.platform !== "win32",
        stdio: ["pipe", "pipe", "pipe"],
      })
    } catch (err) {
      spawnError = err
      finish(null, null)
      return
    }

    child.on("error", (err) => {
      spawnError = err
      terminate()
      finish(null, null)
    })
    child.stdout?.setEncoding("utf8")
    child.stderr?.setEncoding("utf8")
    child.stdout?.on("data", (chunk) => {
      stdout += chunk
    })
    child.stderr?.on("data", (chunk) => {
      stderr += chunk
    })
    child.on("close", (code, exitSignal) => finish(code, exitSignal))

    if (timeoutMs > 0) {
      timeoutTimer = setTimeout(() => {
        if (settled) return
        timedOut = true
        terminate()
      }, timeoutMs)
      timeoutTimer.unref?.()
    }
    if (signal && typeof signal.addEventListener === "function") {
      try {
        signal.addEventListener("abort", abortHandler, { once: true })
      } catch {}
    }
    try {
      const payload = JSON.stringify(stdin ?? {})
      child.stdin?.on("error", () => {})
      child.stdin?.end(payload)
    } catch (err) {
      spawnError = err
      terminate()
    }
  })
}

export async function loadManifest({ engineRoot, python, env = process.env, timeoutMs, deps = {} }) {
  const runner = deps.runEngineProcess || runEngineProcess
  const setupTimeout = timeoutMs ?? timeoutFromEnv(env, "MSFS_ENGINE_SETUP_TIMEOUT_MS", DEFAULT_SETUP_TIMEOUT_MS)
  const proc = await runner({
    engineRoot,
    python,
    args: ["schema", "tools"],
    stdin: {},
    timeoutMs: setupTimeout,
    env,
  })
  if (proc.error) {
    throw new Error(`E_PLUGIN_MANIFEST: engine spawn failed: ${proc.error.message}`)
  }
  if (proc.timedOut) throw new Error("E_PLUGIN_MANIFEST: engine manifest query timed out")
  if (proc.code !== 0) {
    const detail = (proc.stderr || proc.stdout || "").trim().slice(0, 500)
    throw new Error(`E_PLUGIN_MANIFEST: engine exited ${proc.code}: ${detail}`)
  }
  let parsed
  try {
    parsed = JSON.parse((proc.stdout || "").trim())
  } catch (err) {
    throw new Error(`E_PLUGIN_MANIFEST: invalid JSON from engine: ${err.message}`)
  }
  if (!parsed || parsed.ok !== true || !parsed.manifest || parsed.manifest.manifestVersion !== MANIFEST_VERSION) {
    throw new Error("E_PLUGIN_MANIFEST: unsupported or malformed engine tool manifest")
  }
  const manifest = parsed.manifest
  if (!Array.isArray(manifest.tools) || !manifest.roles || !manifest.policy) {
    throw new Error("E_PLUGIN_MANIFEST: manifest missing tools/roles/policy")
  }
  return manifest
}

export function buildRoleResolver(manifest) {
  const map = new Map()
  for (const [role, data] of Object.entries(manifest.roles || {})) {
    for (const alias of data?.aliases || []) {
      if (typeof alias === "string") map.set(alias.trim().toLowerCase(), role)
    }
  }
  return (agent) => {
    if (typeof agent !== "string" || !agent.trim()) return null
    return map.get(agent.trim().toLowerCase()) || null
  }
}

export async function fetchRuntimeChain(ctx, sessionID, maxDepth = 8) {
  const chain = []
  let current = sessionID
  const seen = new Set()
  for (let i = 0; i < maxDepth; i += 1) {
    if (typeof current !== "string" || !current || seen.has(current)) {
      throw new Error("invalid or cyclic session ancestry")
    }
    seen.add(current)
    let session
    try {
      session = await ctx.session.get({ sessionID: current })
    } catch (err) {
      throw new Error(`ctx.session.get failed: ${err?.message || String(err)}`)
    }
    if (!session || typeof session !== "object") throw new Error("session not found")
    const id = session.id ?? current
    const agent = session.agent ?? session.agentID
    if (typeof id !== "string" || !id || typeof agent !== "string" || !agent) {
      throw new Error("session runtime metadata is incomplete")
    }
    const parentID = session.parentID ?? session.parent_id ?? null
    chain.push({ id, agent, parentID })
    if (parentID === null || parentID === undefined || parentID === "") return chain
    current = String(parentID)
  }
  throw new Error("session ancestry exceeded maximum depth")
}

export function getByPath(value, segments) {
  let current = value
  for (const key of segments || []) {
    if (current === null || current === undefined || typeof current !== "object") return undefined
    current = current[key]
  }
  return current
}

export function toolSpecByName(manifest, name) {
  return (manifest.tools || []).find((tool) => tool?.name === name) || null
}

export function evaluateGuard({ manifest, spec, input, context, chain }) {
  const resolveRole = buildRoleResolver(manifest)
  const policy = manifest.policy?.[spec.action]
  if (!policy) {
    return { ok: false, code: "E_TOOL_UNKNOWN", message: `no capability policy for action ${spec.action}` }
  }
  const role = resolveRole(context?.agent)
  if (!role || !Array.isArray(policy.allowedRoles) || !policy.allowedRoles.includes(role)) {
    return {
      ok: false,
      code: "E_CALLER_ROLE",
      message: "caller role is not authorized for this capability",
      details: { agent: context?.agent ?? null, role, action: spec.action, tool: spec.name },
    }
  }
  if (!Array.isArray(chain) || chain.length === 0) {
    return {
      ok: false,
      code: "E_CALLER_CHAIN",
      message: "runtime caller chain is unavailable",
      details: { agent: context?.agent ?? null, role, tool: spec.name },
    }
  }
  if (chain[0].id !== context.sessionID || chain[0].agent !== context.agent) {
    return {
      ok: false,
      code: "E_CALLER_CHAIN",
      message: "runtime session metadata does not match the calling context",
      details: { agent: context?.agent ?? null, role, tool: spec.name },
    }
  }
  const chainRoles = chain.map((item) => resolveRole(item.agent))
  if (chainRoles.some((item) => item === null)) {
    return {
      ok: false,
      code: "E_CALLER_CHAIN",
      message: "runtime caller chain contains an unknown role",
      details: {
        agent: context.agent,
        role,
        chainAgents: chain.map((item) => item.agent),
        chainRoles,
        tool: spec.name,
      },
    }
  }
  if (Array.isArray(policy.allowedChains)) {
    const allowed = policy.allowedChains.some(
      (candidate) => Array.isArray(candidate) && candidate.length === chainRoles.length && candidate.every((r, i) => r === chainRoles[i]),
    )
    if (!allowed) {
      return {
        ok: false,
        code: "E_CALLER_CHAIN",
        message: "runtime caller chain is not authorized for this capability",
        details: {
          agent: context.agent,
          role,
          chainAgents: chain.map((item) => item.agent),
          chainRoles,
          allowedChains: policy.allowedChains,
          tool: spec.name,
          action: spec.action,
        },
      }
    }
  }
  if (policy.roleContracts && typeof policy.roleContracts === "object" && role in policy.roleContracts) {
    const expected = policy.roleContracts[role]
    const actual = getByPath(input, spec.contractPath || ["contract"])
    if (actual !== expected) {
      return {
        ok: false,
        code: "E_CALLER_CONTRACT",
        message: "tool payload contract does not match the caller role",
        details: { agent: context.agent, role, expectedContract: expected, actualContract: actual, tool: spec.name },
      }
    }
  }
  return { ok: true, role, action: spec.action }
}

function parseJsonMaybe(text) {
  const trimmed = String(text || "").trim()
  if (!trimmed) return null
  try {
    return JSON.parse(trimmed)
  } catch {
    return null
  }
}

export function normalizeProcessResult(proc, spec) {
  if (proc.cancelled) {
    return {
      ok: false,
      tool: spec.name,
      action: spec.action,
      code: "E_CANCELLED",
      message: "engine invocation was cancelled",
    }
  }
  if (proc.timedOut) {
    return {
      ok: false,
      tool: spec.name,
      action: spec.action,
      code: "E_ENGINE_TIMEOUT",
      message: "engine invocation timed out",
    }
  }
  if (proc.error) {
    return {
      ok: false,
      tool: spec.name,
      action: spec.action,
      code: "E_ENGINE_SPAWN",
      message: `engine spawn failed: ${proc.error.message}`,
    }
  }
  if (proc.code === 0) {
    const parsed = parseJsonMaybe(proc.stdout)
    if (!parsed || typeof parsed !== "object" || parsed.ok !== true) {
      return {
        ok: false,
        tool: spec.name,
        action: spec.action,
        code: "E_ENGINE_PROTOCOL",
        message: "engine returned malformed success output",
      }
    }
    return parsed
  }
  const errorEnvelope = parseJsonMaybe(proc.stderr) || parseJsonMaybe(proc.stdout)
  if (errorEnvelope && errorEnvelope.error && typeof errorEnvelope.error === "object") {
    return {
      ok: false,
      tool: spec.name,
      action: spec.action,
      code: errorEnvelope.error.code || "E_ENGINE_FAILED",
      message: errorEnvelope.error.message || "engine call failed",
      details: errorEnvelope.error.details || {},
      exitCode: proc.code,
    }
  }
  return {
    ok: false,
    tool: spec.name,
    action: spec.action,
    code: "E_ENGINE_FAILED",
    message: "engine call failed",
    exitCode: proc.code,
  }
}

async function recordLedgerViaEngine({ engineRoot, python, env, timeoutMs, event, deps = {} }) {
  const runner = deps.runEngineProcess || runEngineProcess
  const proc = await runner({
    engineRoot,
    python,
    args: ["ledger", "record"],
    stdin: event,
    timeoutMs: timeoutMs ?? timeoutFromEnv(env, "MSFS_ENGINE_LEDGER_TIMEOUT_MS", DEFAULT_LEDGER_TIMEOUT_MS),
    env,
  })
  if (proc.code === 0) return parseJsonMaybe(proc.stdout)
  return null
}

async function safeLedger(options) {
  try {
    const recorder = options.deps?.recordLedger || recordLedgerViaEngine
    await recorder({
      engineRoot: options.engineRoot,
      python: options.python,
      env: options.env,
      timeoutMs: options.ledgerTimeoutMs,
      event: options.event,
      deps: options.deps,
    })
  } catch {
    // Accounting failures must never turn a denied/authorized permission result
    // into an authorization bypass; denial/error propagation remains explicit.
  }
}

export async function executeTool({
  ctx,
  manifest,
  spec,
  input,
  context,
  engineRoot,
  python,
  env = process.env,
  timeoutMs,
  ledgerTimeoutMs,
  signal,
  deps = {},
}) {
  const started = Date.now()
  const invocationId = deps.randomUUID ? deps.randomUUID() : randomUUID()
  const effectiveTimeout = timeoutMs ?? timeoutFromEnv(env, "MSFS_ENGINE_TIMEOUT_MS", DEFAULT_TIMEOUT_MS)
  const effectiveLedgerTimeout = ledgerTimeoutMs ?? timeoutFromEnv(env, "MSFS_ENGINE_LEDGER_TIMEOUT_MS", DEFAULT_LEDGER_TIMEOUT_MS)
  const effectiveSignal = signal ?? context?.signal ?? context?.abortSignal ?? ctx?.signal
  const baseRuntime = {
    sessionID: context?.sessionID ?? null,
    agent: context?.agent ?? null,
    messageID: context?.messageID ?? null,
    toolID: context?.id ?? null,
  }

  if (effectiveSignal && effectiveSignal.aborted) {
    await safeLedger({
      engineRoot,
      python,
      env,
      ledgerTimeoutMs: effectiveLedgerTimeout,
      deps,
      event: {
        tool: spec.name,
        action: spec.action,
        runtime: { ...baseRuntime, chainAgents: [] },
        outcome: "cancelled",
        code: "E_CANCELLED",
        durationMs: Date.now() - started,
        invocationId,
      },
    })
    return {
      content: JSON.stringify({
        ok: false,
        tool: spec.name,
        action: spec.action,
        code: "E_CANCELLED",
        message: "tool invocation was cancelled before execution",
      }),
    }
  }

  try {
    if (!ctx?.permission?.assert) throw new Error("runtime permission.assert unavailable")
    await ctx.permission.assert({
      sessionID: context?.sessionID,
      agent: context?.agent,
      source: { type: "tool", messageID: context?.messageID, id: context?.id },
      action: spec.action,
      resources: ["*"],
    })
  } catch (err) {
    await safeLedger({
      engineRoot,
      python,
      env,
      ledgerTimeoutMs: effectiveLedgerTimeout,
      deps,
      event: {
        tool: spec.name,
        action: spec.action,
        runtime: { ...baseRuntime, chainAgents: [] },
        outcome: "permission_denied",
        code: "E_PERMISSION_DENIED",
        durationMs: Date.now() - started,
        invocationId,
      },
    })
    throw err
  }

  let chain = []
  let chainError = null
  try {
    if (!context || typeof context.sessionID !== "string" || !context.sessionID) {
      throw new Error("runtime context missing sessionID")
    }
    if (typeof context.agent !== "string" || !context.agent) {
      throw new Error("runtime context missing agent")
    }
    const fetchChain = deps.fetchRuntimeChain || fetchRuntimeChain
    chain = await fetchChain(ctx, context.sessionID)
  } catch (err) {
    chainError = err
  }

  if (chainError) {
    const denied = {
      ok: false,
      code: "E_CALLER_CHAIN",
      message: "runtime caller chain is unavailable",
      details: { agent: context?.agent ?? null, tool: spec.name, reason: chainError?.message || String(chainError) },
    }
    await safeLedger({
      engineRoot,
      python,
      env,
      ledgerTimeoutMs: effectiveLedgerTimeout,
      deps,
      event: {
        tool: spec.name,
        action: spec.action,
        runtime: { ...baseRuntime, chainAgents: [] },
        outcome: "guard_denied",
        code: denied.code,
        durationMs: Date.now() - started,
        invocationId,
      },
    })
    return { content: JSON.stringify(denied) }
  }

  const guard = evaluateGuard({ manifest, spec, input, context, chain })
  if (!guard.ok) {
    await safeLedger({
      engineRoot,
      python,
      env,
      ledgerTimeoutMs: effectiveLedgerTimeout,
      deps,
      event: {
        tool: spec.name,
        action: spec.action,
        runtime: { ...baseRuntime, chainAgents: chain.map((item) => item.agent) },
        outcome: "guard_denied",
        code: guard.code,
        durationMs: Date.now() - started,
        invocationId,
        result: guard.details || {},
      },
    })
    return { content: JSON.stringify({ ...guard, agent: context?.agent ?? null }) }
  }

  const envelope = {
    arguments: input,
    runtime: {
      ...baseRuntime,
      chainAgents: chain.map((item) => item.agent),
      chain: chain.map((item) => ({ id: item.id, agent: item.agent, parentID: item.parentID })),
    },
    invocationId,
    startedAtEpochMs: started,
  }
  const runner = deps.runEngineProcess || runEngineProcess
  const proc = await runner({
    engineRoot,
    python,
    args: ["tool-call", spec.name],
    stdin: envelope,
    timeoutMs: effectiveTimeout,
    signal: effectiveSignal,
    env,
  })
  const normalized = normalizeProcessResult(proc, spec)
  if (!normalized.ok) {
    const outcome = normalized.code === "E_CANCELLED" ? "cancelled" : "failed"
    await safeLedger({
      engineRoot,
      python,
      env,
      ledgerTimeoutMs: effectiveLedgerTimeout,
      deps,
      event: {
        tool: spec.name,
        action: spec.action,
        runtime: {
          ...baseRuntime,
          chainAgents: chain.map((item) => item.agent),
        },
        outcome,
        code: normalized.code,
        durationMs: Date.now() - started,
        invocationId,
        result: normalized.details || {},
      },
    })
  }
  return { content: JSON.stringify(normalized) }
}

export async function handleHookEvent({
  manifest,
  engineRoot,
  python,
  env = process.env,
  event,
  deps = {},
}) {
  const toolName = event?.tool || event?.name || event?.input?.tool || "unknown"
  if (toolName === "execute") {
    const payload = {
      tool: toolName,
      runtime: {
        sessionID: event?.sessionID ?? null,
        agent: event?.agent ?? null,
        messageID: event?.messageID ?? null,
        toolID: event?.id ?? null,
      },
      kind: "outer_execute",
    }
    try {
      const runner = deps.runEngineProcess || runEngineProcess
      const proc = await runner({
        engineRoot,
        python,
        args: ["ledger", "hook"],
        stdin: payload,
        timeoutMs: timeoutFromEnv(env, "MSFS_ENGINE_LEDGER_TIMEOUT_MS", DEFAULT_LEDGER_TIMEOUT_MS),
        env,
      })
      return { ok: proc.code === 0, recorded: "outer_execute" }
    } catch {
      return { ok: false, recorded: "outer_execute" }
    }
  }
  if (toolSpecByName(manifest, String(toolName))) {
    // Plugin tools are accounted atomically by executeTool; hook-level counting
    // here would double-count nested Code Mode events.
    return { ok: true, ignored: true, reason: "plugin-tool-accounted-in-execute" }
  }
  const payload = {
    tool: String(toolName),
    runtime: {
      sessionID: event?.sessionID ?? null,
      agent: event?.agent ?? null,
      messageID: event?.messageID ?? null,
      toolID: event?.id ?? null,
    },
    kind: "builtin",
  }
  try {
    const runner = deps.runEngineProcess || runEngineProcess
    const proc = await runner({
      engineRoot,
      python,
      args: ["ledger", "hook"],
      stdin: payload,
      timeoutMs: timeoutFromEnv(env, "MSFS_ENGINE_LEDGER_TIMEOUT_MS", DEFAULT_LEDGER_TIMEOUT_MS),
      env,
    })
    return { ok: proc.code === 0, recorded: "builtin" }
  } catch {
    return { ok: false, recorded: "builtin" }
  }
}
