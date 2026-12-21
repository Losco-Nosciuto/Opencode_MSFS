import { spawn } from "node:child_process"
import { randomUUID } from "node:crypto"
import { existsSync, readFileSync, realpathSync } from "node:fs"
import { homedir } from "node:os"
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

export async function loadConfiguredRoots({ engineRoot, python, env = process.env, timeoutMs, deps = {} }) {
  const runner = deps.runEngineProcess || runEngineProcess
  const proc = await runner({
    engineRoot,
    python,
    args: ["config", "roots"],
    stdin: {},
    timeoutMs: timeoutMs ?? timeoutFromEnv(env, "MSFS_ENGINE_SETUP_TIMEOUT_MS", DEFAULT_SETUP_TIMEOUT_MS),
    env,
  })
  if (proc.error) throw new Error(`E_PLUGIN_CONFIG_ROOTS: engine spawn failed: ${proc.error.message}`)
  if (proc.timedOut) throw new Error("E_PLUGIN_CONFIG_ROOTS: configured roots query timed out")
  if (proc.code !== 0) {
    const detail = (proc.stderr || proc.stdout || "").trim().slice(0, 500)
    throw new Error(`E_PLUGIN_CONFIG_ROOTS: engine exited ${proc.code}: ${detail}`)
  }
  let parsed
  try {
    parsed = JSON.parse((proc.stdout || "").trim())
  } catch (err) {
    throw new Error(`E_PLUGIN_CONFIG_ROOTS: invalid JSON from engine: ${err.message}`)
  }
  if (!parsed || parsed.ok !== true || !parsed.result || typeof parsed.result !== "object") {
    throw new Error("E_PLUGIN_CONFIG_ROOTS: malformed configured roots output")
  }
  const result = parsed.result
  const readOptional = (key) => (typeof result[key] === "string" && result[key].trim() ? path.resolve(result[key]) : null)
  return {
    sdk: readOptional("sdk"),
    documentation: readOptional("documentation"),
    samples: readOptional("samples"),
    staging: readOptional("staging"),
  }
}

export function safeRealpathSync(target) {
  const resolved = path.resolve(String(target))
  try {
    return realpathSync.native ? realpathSync.native(resolved) : realpathSync(resolved)
  } catch (err) {
    if (!err || !["ENOENT", "ENOTDIR"].includes(err.code)) return null
  }
  const tail = []
  let current = resolved
  for (;;) {
    const parent = path.dirname(current)
    if (parent === current) return resolved
    tail.unshift(path.basename(current))
    current = parent
    try {
      const realParent = realpathSync.native ? realpathSync.native(current) : realpathSync(current)
      return path.join(realParent, ...tail)
    } catch (err) {
      if (!err || !["ENOENT", "ENOTDIR"].includes(err.code)) return null
    }
  }
}

export function isWithinPath(candidate, root) {
  const child = path.resolve(String(candidate))
  const base = path.resolve(String(root))
  if (child === base) return true
  const prefix = base.endsWith(path.sep) ? base : base + path.sep
  return child.startsWith(prefix)
}

function expandTilde(rawPath, home) {
  const raw = String(rawPath)
  if (raw === "~") return home
  if (raw.startsWith("~/") || raw.startsWith("~\\")) return path.join(home, raw.slice(2))
  return raw
}

export function roleFilesystemRoots(role, { engineRoot, configuredRoots } = {}) {
  const config = configuredRoots && typeof configuredRoots === "object" ? configuredRoots : {}
  if (role === "research" || role === "scout" || role === "planner") {
    return [config.sdk, config.documentation, config.samples]
      .filter((value) => typeof value === "string" && value.trim())
      .map((value) => path.resolve(value))
  }
  if (role === "updater") {
    return [engineRoot, config.staging]
      .filter((value) => typeof value === "string" && value.trim())
      .map((value) => path.resolve(value))
  }
  return []
}

const ROLE_SCOPE = {
  orchestrator: { workspace: true, readGrant: false, configuredRoots: false },
  planner: { workspace: true, readGrant: false, configuredRoots: true },
  research: { workspace: false, readGrant: true, configuredRoots: true },
  scout: { workspace: false, readGrant: true, configuredRoots: true },
  updater: { workspace: false, readGrant: true, configuredRoots: true },
}

export function evaluateFilesystemTarget({
  role,
  tool,
  rawPath,
  workspace,
  engineRoot,
  configuredRoots,
  home = homedir(),
}) {
  const scope = ROLE_SCOPE[role]
  if (!scope) return { allowed: true, reason: "role has no filesystem scope guard", requiresReadGrant: false }
  if (typeof workspace !== "string" || !workspace.trim()) {
    return { allowed: false, reason: "session workspace unavailable", requiresReadGrant: false }
  }
  if (typeof rawPath !== "string" || !rawPath) {
    return { allowed: false, reason: "missing target path", requiresReadGrant: false }
  }
  const workspaceAbs = path.resolve(workspace)
  const workspaceReal = safeRealpathSync(workspaceAbs) || workspaceAbs
  const expanded = expandTilde(rawPath, home)
  const lexical = path.isAbsolute(expanded)
    ? path.resolve(expanded)
    : path.resolve(workspaceAbs, expanded)
  const real = safeRealpathSync(lexical)
  if (!real) return { allowed: false, reason: "cannot resolve target path", requiresReadGrant: false }
  const roots = []
  if (scope.workspace) roots.push({ lexical: workspaceAbs, real: workspaceReal })
  if (scope.configuredRoots) {
    for (const configured of roleFilesystemRoots(role, { engineRoot, configuredRoots })) {
      roots.push({ lexical: configured, real: safeRealpathSync(configured) || configured })
    }
  }
  const allowed = roots.some((root) => isWithinPath(real, root.real))
  if (!allowed) {
    return { allowed: false, reason: "target is outside authorized filesystem roots", requiresReadGrant: false }
  }
  const lexicalInsideWorkspace = isWithinPath(lexical, workspaceAbs)
  const relative = lexicalInsideWorkspace
    ? path.relative(workspaceAbs, lexical).split(path.sep).join("/") || "."
    : null
  const requiresReadGrant = Boolean(scope.readGrant && tool === "read" && lexicalInsideWorkspace)
  return {
    allowed: true,
    reason: "ok",
    requiresReadGrant,
    resource: relative,
    realPath: real,
  }
}

export const FS_GRANT_META_KEY = "msfs-cache.fsReadGrants"

function readGrantLedger(session) {
  const raw = session?.metadata?.[FS_GRANT_META_KEY]
  if (!Array.isArray(raw)) return []
  const seen = new Set()
  const resources = []
  for (const item of raw) {
    if (typeof item === "string" && item && !seen.has(item)) {
      seen.add(item)
      resources.push(item)
    }
  }
  return resources
}

function withGrantLedger(metadata, resources) {
  const next = metadata && typeof metadata === "object" && !Array.isArray(metadata) ? { ...metadata } : {}
  if (resources.length > 0) next[FS_GRANT_META_KEY] = [...new Set(resources)]
  else delete next[FS_GRANT_META_KEY]
  return next
}

export function createFilesystemGuard({
  ctx,
  manifest,
  engineRoot,
  configuredRoots = null,
  home = homedir(),
  grantTtlMs = 60000,
  retryDelayMs = 1000,
  now = () => Date.now(),
  timerSet = setTimeout,
  timerClear = clearTimeout,
} = {}) {
  const resolveRole = buildRoleResolver(manifest)
  const queues = new Map()
  const grants = new Map()
  const pendingSessions = new Set()
  const sessionErrors = new Map()
  const rootConfig = configuredRoots && typeof configuredRoots === "object" ? configuredRoots : null
  let listPending = false
  let listError = null
  let timer = null
  let stopped = false

  function rememberError(sessionID, err) {
    if (typeof sessionID === "string" && sessionID) {
      pendingSessions.add(sessionID)
      sessionErrors.set(sessionID, err?.message || String(err))
      armTimer()
    }
  }

  function rememberListError(err) {
    listPending = true
    listError = err?.message || String(err)
    armTimer()
  }

  function clearListPending() {
    listPending = false
    listError = null
  }

  function armTimer() {
    if (stopped) return
    if (timer !== null) {
      timerClear(timer)
      timer = null
    }
    const delay = nextTimerDelay()
    if (delay === null) return
    timer = timerSet(() => {
      timer = null
      return runScheduledReconcile()
    }, delay)
    if (timer && typeof timer.unref === "function") timer.unref()
  }

  function nextTimerDelay() {
    if (stopped) return null
    const current = now()
    let due = null
    const hasRetry =
      listPending ||
      pendingSessions.size > 0 ||
      [...grants.values()].some((grant) => grant.releasing)
    if (hasRetry) due = current + Math.max(0, retryDelayMs)
    for (const grant of grants.values()) {
      if (grant.releasing) continue
      const expiry = grant.startedAt + grantTtlMs
      const candidate = expiry <= current ? current : expiry
      if (due === null || candidate < due) due = candidate
    }
    if (due === null) return null
    return Math.max(0, Math.min(due - current, Math.max(10, grantTtlMs)))
  }

  function expireAllStaleGrants() {
    const current = now()
    for (const grant of grants.values()) {
      if (!grant.releasing && current - grant.startedAt >= grantTtlMs) grant.releasing = true
    }
  }

  async function runScheduledReconcile() {
    if (stopped) return
    expireAllStaleGrants()
    const sessions = new Set(pendingSessions)
    for (const grant of grants.values()) {
      if (grant.releasing) sessions.add(grant.sessionID)
    }
    try {
      if (listPending) {
        await reconcileAll({ releaseAll: false })
      }
      for (const sessionID of sessions) {
        try {
          await reconcileSession(sessionID, { releaseAll: false })
        } catch (err) {
          rememberError(sessionID, err)
        }
      }
    } finally {
      armTimer()
    }
  }

  function enqueue(sessionID, fn) {
    const previous = queues.get(sessionID) || Promise.resolve()
    const run = previous.then(
      async () => {
        try {
          return await fn()
        } finally {
          armTimer()
        }
      },
      async () => {
        try {
          return await fn()
        } finally {
          armTimer()
        }
      },
    )
    const next = run.then(
      () => undefined,
      () => undefined,
    )
    queues.set(sessionID, next)
    void next.then(() => {
      if (queues.get(sessionID) === next) queues.delete(sessionID)
    })
    return run
  }

  function grantsForResource(sessionID, resource) {
    const result = []
    for (const [key, grant] of grants) {
      if (grant.sessionID === sessionID && grant.resource === resource) result.push([key, grant])
    }
    return result
  }

  function markWorkspaceChangedGrants(session) {
    const workspaceRaw = session?.location?.directory
    if (typeof workspaceRaw !== "string" || !workspaceRaw.trim()) return
    const workspaceAbs = path.resolve(workspaceRaw)
    for (const grant of grants.values()) {
      if (grant.sessionID !== session.id) continue
      if (grant.workspace && grant.workspace !== workspaceAbs) grant.releasing = true
    }
  }

  function markAgentChangedGrants(session, eventAgent = null) {
    const agents = []
    if (typeof eventAgent === "string" && eventAgent.trim()) agents.push(eventAgent.trim())
    if (typeof session?.agent === "string" && session.agent.trim()) agents.push(session.agent.trim())
    if (agents.length === 0) return
    for (const grant of grants.values()) {
      if (grant.sessionID !== session?.id || !grant.role) continue
      for (const agent of agents) {
        if (resolveRole(agent) !== grant.role) {
          grant.releasing = true
          break
        }
      }
    }
  }

  function expireStaleGrants(sessionID) {
    const current = now()
    for (const grant of grants.values()) {
      if (grant.sessionID !== sessionID) continue
      if (!grant.releasing && current - grant.startedAt >= grantTtlMs) grant.releasing = true
    }
  }

  function hasGrantLedgerKey(session) {
    return (
      session?.metadata !== null &&
      typeof session?.metadata === "object" &&
      Object.prototype.hasOwnProperty.call(session.metadata, FS_GRANT_META_KEY)
    )
  }

  function exactReadRuleIndex(permissions, resource) {
    return permissions.findIndex(
      (rule) => rule?.action === "read" && rule?.resource === resource && rule?.effect === "allow",
    )
  }

  function permissionsAllowResource(session, resource) {
    const permissions = Array.isArray(session?.permissions) ? session.permissions : []
    return exactReadRuleIndex(permissions, resource) >= 0
  }

  async function getSession(sessionID) {
    try {
      return await ctx.session.get({ sessionID })
    } catch (err) {
      rememberError(sessionID, err)
      throw err
    }
  }

  async function reconcileSessionLocked(sessionID, { releaseAll = false, agent = null } = {}) {
    let session = await getSession(sessionID)
    markWorkspaceChangedGrants(session)
    markAgentChangedGrants(session, agent)
    expireStaleGrants(sessionID)
    if (releaseAll) {
      for (const grant of grants.values()) {
        if (grant.sessionID === sessionID) grant.releasing = true
      }
    }
    const activeResources = new Set()
    if (!releaseAll) {
      for (const grant of grants.values()) {
        if (grant.sessionID === sessionID && !grant.releasing) activeResources.add(grant.resource)
      }
    }
    const ledger = readGrantLedger(session)
    const cleanupResources = ledger.filter((resource) => !activeResources.has(resource))

    // Revocation order is permission rule FIRST while ledger metadata stays
    // intact; a crash or failed permissions write leaves the ledger durable
    // for retry and can never leave an untracked exact allow rule behind.
    let permissionsChanged = false
    const rulesRemoved = []
    if (cleanupResources.length > 0) {
      const permissions = Array.isArray(session?.permissions)
        ? session.permissions.map((rule) => ({ ...rule }))
        : []
      for (const resource of cleanupResources) {
        const index = exactReadRuleIndex(permissions, resource)
        if (index >= 0) {
          permissions.splice(index, 1)
          permissionsChanged = true
          rulesRemoved.push(resource)
        }
      }
      if (permissionsChanged) {
        try {
          await ctx.session.update({ sessionID, permissions })
        } catch (err) {
          rememberError(sessionID, err)
          throw err
        }
        session = await getSession(sessionID)
      }
    }

    // Ledger metadata removal is a separate write after the permission rule
    // is durably gone. If it fails, the next reconciliation sees ledger entries
    // with no matching rule and retries only the metadata cleanup.
    const ledgerNow = readGrantLedger(session)
    const desiredLedger = ledgerNow.filter((resource) => activeResources.has(resource))
    const rawLedger = session?.metadata?.[FS_GRANT_META_KEY]
    const metadataKeyPresent = hasGrantLedgerKey(session)
    const metadataNeedsUpdate =
      desiredLedger.length === 0
        ? metadataKeyPresent
        : !(
            Array.isArray(rawLedger) &&
            rawLedger.length === desiredLedger.length &&
            rawLedger.every((item, index) => item === desiredLedger[index])
          )
    if (metadataNeedsUpdate) {
      const metadata = withGrantLedger(session?.metadata, desiredLedger)
      try {
        await ctx.session.update({ sessionID, metadata })
      } catch (err) {
        rememberError(sessionID, err)
        throw err
      }
      session = { ...session, metadata }
    }

    for (const [key, grant] of [...grants]) {
      if (grant.sessionID !== sessionID) continue
      if (releaseAll || grant.releasing || (grant.owned && cleanupResources.includes(grant.resource))) {
        grants.delete(key)
      }
    }
    pendingSessions.delete(sessionID)
    sessionErrors.delete(sessionID)
    return {
      changed: permissionsChanged || metadataNeedsUpdate,
      removed: [...cleanupResources],
      rulesRemoved,
      session,
    }
  }

  async function reconcileSession(sessionID, options = {}) {
    return enqueue(sessionID, () => reconcileSessionLocked(sessionID, options))
  }

  async function listAllSessionIDs() {
    const ids = []
    const seen = new Set()
    for (const archived of [undefined, true]) {
      let cursor
      for (let pageIndex = 0; pageIndex < 50; pageIndex += 1) {
        const page = await ctx.session.list({
          limit: 100,
          ...(archived ? { archived: true } : {}),
          ...(cursor ? { cursor } : {}),
        })
        const rows = Array.isArray(page) ? page : page?.data
        if (!Array.isArray(rows)) break
        for (const row of rows) {
          const id = typeof row === "string" ? row : row?.id
          if (typeof id === "string" && id && !seen.has(id)) {
            seen.add(id)
            ids.push(id)
          }
        }
        const next = page?.cursor?.next ?? page?.nextCursor ?? null
        if (!next || next === cursor) break
        cursor = next
      }
    }
    return ids
  }

  async function reconcileAll({ sessionIDs = null, releaseAll = true } = {}) {
    const result = { checked: 0, cleaned: [], failed: [] }
    let ids = sessionIDs
    if (!ids && ctx?.session?.list) {
      try {
        ids = await listAllSessionIDs()
        clearListPending()
      } catch (err) {
        rememberListError(err)
        result.failed.push({ sessionID: "__list__", error: err?.message || String(err) })
        armTimer()
        return result
      }
    }
    for (const sessionID of ids || []) {
      result.checked += 1
      try {
        const outcome = await reconcileSession(sessionID, { releaseAll })
        if (outcome.changed) result.cleaned.push(sessionID)
      } catch (err) {
        result.failed.push({ sessionID, error: err?.message || String(err) })
      }
    }
    armTimer()
    return result
  }

  async function retryPendingForSession(sessionID, agent = null) {
    if (listPending) {
      const result = await reconcileAll({ releaseAll: false })
      const listFailure = result.failed.find((item) => item.sessionID === "__list__")
      if (listFailure) throw new Error(listFailure.error || "session list reconciliation failed")
    }
    const localGrantState = [...grants.values()].some((grant) => grant.sessionID === sessionID)
    if (pendingSessions.has(sessionID) || localGrantState) {
      await reconcileSession(sessionID, { releaseAll: false, agent })
    }
    armTimer()
  }

  async function grantRead(sessionID, callKey, resource, workspace, role, agent) {
    return enqueue(sessionID, async () => {
      if (grants.has(callKey)) return
      await reconcileSessionLocked(sessionID, { agent })
      let session = await getSession(sessionID)
      const existingClaims = grantsForResource(sessionID, resource).filter(([, grant]) => !grant.releasing)
      const hasRule = permissionsAllowResource(session, resource)
      const ledger = readGrantLedger(session)
      if (hasRule) {
        const owned = existingClaims.length > 0 ? ledger.includes(resource) : false
        grants.set(callKey, {
          sessionID,
          resource,
          workspace,
          role,
          agent,
          startedAt: now(),
          releasing: false,
          owned,
        })
        armTimer()
        return
      }

      // Grant order is ledger metadata FIRST (durable ownership with no rule),
      // then the exact permission rule in a separate update. A crash/failure
      // between writes leaves a ledger entry with no rule that reconciliation
      // cleans, never an untracked allow rule.
      if (!ledger.includes(resource)) {
        const metadata = withGrantLedger(session?.metadata, [...ledger, resource])
        try {
          await ctx.session.update({ sessionID, metadata })
        } catch (err) {
          rememberError(sessionID, err)
          throw err
        }
        session = await getSession(sessionID)
        if (!readGrantLedger(session).includes(resource)) {
          const err = new Error("grant ledger metadata did not persist")
          rememberError(sessionID, err)
          throw err
        }
      }
      const permissions = Array.isArray(session?.permissions)
        ? session.permissions.map((rule) => ({ ...rule }))
        : []
      if (exactReadRuleIndex(permissions, resource) < 0) {
        permissions.push({ action: "read", resource, effect: "allow" })
      }
      try {
        await ctx.session.update({ sessionID, permissions })
      } catch (err) {
        rememberError(sessionID, err)
        throw err
      }
      session = await getSession(sessionID)
      if (!permissionsAllowResource(session, resource)) {
        const err = new Error("grant permission rule did not persist")
        rememberError(sessionID, err)
        throw err
      }
      if (!readGrantLedger(session).includes(resource)) {
        // Defensive invariant repair if the metadata write was unexpectedly
        // lost after the permission write: remove the exact rule immediately.
        const rollbackPermissions = (Array.isArray(session?.permissions)
          ? session.permissions
          : []
        ).map((rule) => ({ ...rule }))
        const rollbackIndex = exactReadRuleIndex(rollbackPermissions, resource)
        if (rollbackIndex >= 0) rollbackPermissions.splice(rollbackIndex, 1)
        try {
          await ctx.session.update({ sessionID, permissions: rollbackPermissions })
        } catch {}
        const err = new Error("grant ledger metadata missing after permission write")
        rememberError(sessionID, err)
        throw err
      }
      grants.set(callKey, {
        sessionID,
        resource,
        workspace,
        role,
        agent,
        startedAt: now(),
        releasing: false,
        owned: true,
      })
      armTimer()
    })
  }

  async function releaseGrant(callKey) {
    const initial = grants.get(callKey)
    if (!initial) return { ok: true, noop: true }
    return enqueue(initial.sessionID, async () => {
      const grant = grants.get(callKey)
      if (!grant) return { ok: true, noop: true }
      const sessionID = grant.sessionID
      const resource = grant.resource
      const otherActive = grantsForResource(sessionID, resource).some(
        ([key, candidate]) => key !== callKey && !candidate.releasing,
      )
      if (otherActive) {
        grants.delete(callKey)
        armTimer()
        return { ok: true, shared: true }
      }
      grant.releasing = true
      await reconcileSessionLocked(sessionID)
      armTimer()
      return { ok: true, released: true }
    })
  }

  function callKey(event) {
    const sessionID = typeof event?.sessionID === "string" ? event.sessionID : ""
    const id = event?.id ?? `${event?.tool ?? ""}:${event?.input?.path ?? ""}`
    return `${sessionID}:${id}`
  }

  async function before(event) {
    const tool = event?.tool
    if (!["read", "glob", "grep"].includes(tool)) return
    const sessionID = event?.sessionID
    if (typeof sessionID !== "string" || !sessionID) {
      const role = resolveRole(event?.agent)
      if (role && ROLE_SCOPE[role]) {
        throw new Error("E_FS_SCOPE: filesystem scope session is unavailable")
      }
      return
    }
    const eventAgent = typeof event?.agent === "string" && event.agent ? event.agent : null
    const hasLocalState =
      listPending ||
      pendingSessions.has(sessionID) ||
      [...grants.values()].some((grant) => grant.sessionID === sessionID)
    if (hasLocalState) {
      try {
        await retryPendingForSession(sessionID, eventAgent)
      } catch (err) {
        throw new Error(`E_FS_SCOPE: pending filesystem grant cleanup failed: ${err?.message || String(err)}`)
      }
    }
    const role = resolveRole(event?.agent)
    if (!role || !ROLE_SCOPE[role]) return
    const input = event?.input && typeof event.input === "object" ? event.input : {}
    const rawPath = tool === "read" ? input.path : typeof input.path === "string" && input.path ? input.path : "."
    if (tool === "read" && (typeof rawPath !== "string" || !rawPath)) return
    let session = await getSession(sessionID)
    if (
      readGrantLedger(session).length > 0 ||
      hasGrantLedgerKey(session) ||
      pendingSessions.has(sessionID) ||
      [...grants.values()].some((grant) => grant.sessionID === sessionID)
    ) {
      try {
        const reconciled = await reconcileSession(sessionID, { releaseAll: false, agent: eventAgent })
        session = reconciled.session
      } catch (err) {
        throw new Error(`E_FS_SCOPE: pending filesystem grant cleanup failed: ${err?.message || String(err)}`)
      }
    }
    const workspace = session?.location?.directory
    if (typeof workspace !== "string" || !workspace.trim()) {
      throw new Error("E_FS_SCOPE: filesystem scope workspace is unavailable")
    }
    const access = evaluateFilesystemTarget({
      role,
      tool,
      rawPath,
      workspace,
      engineRoot,
      configuredRoots: rootConfig,
      home,
    })
    if (!access.allowed) {
      throw new Error(`E_FS_SCOPE: filesystem access denied: ${access.reason}`)
    }
    if (tool === "read" && access.requiresReadGrant) {
      const resource = access.resource
      if (typeof resource !== "string" || !resource || /[*?]/.test(resource)) {
        throw new Error("E_FS_SCOPE: relative target path cannot be granted safely")
      }
      try {
        await grantRead(
          sessionID,
          callKey(event),
          resource,
          path.resolve(workspace),
          role,
          eventAgent,
        )
      } catch (err) {
        throw new Error(`E_FS_SCOPE: filesystem read grant failed: ${err?.message || String(err)}`)
      }
    }
  }

  async function after(event) {
    if (typeof event?.sessionID !== "string" || !event.sessionID) return
    try {
      await releaseGrant(callKey(event))
    } catch (err) {
      // Revocation failure stays tracked in grants/pendingSessions and is
      // retried by permission evaluation, lifecycle events, reconciliation
      // and the next filesystem hook; surface the hook error as well.
      rememberError(event.sessionID, err)
      throw err
    }
  }

  async function onPermissionEvaluate(event) {
    if (event?.action !== "read") return
    const sessionID = event?.sessionID
    if (typeof sessionID !== "string" || !sessionID) return
    const resources = Array.isArray(event.resources)
      ? event.resources.filter((resource) => typeof resource === "string" && resource)
      : []
    const eventAgent = typeof event.agent === "string" && event.agent ? event.agent : null

    // Expire before any early return or role check so an expired grant cannot
    // authorize the current evaluation for either scoped or unscoped agents.
    expireStaleGrants(sessionID)
    let session
    try {
      session = await ctx.session.get({ sessionID })
    } catch (err) {
      rememberError(sessionID, err)
      event.effect = "deny"
      event.message = "Filesystem grant state unavailable; retry required"
      return
    }
    markWorkspaceChangedGrants(session)
    markAgentChangedGrants(session, eventAgent)
    const grantList = [...grants.values()].filter((grant) => grant.sessionID === sessionID)
    const ledgerBefore = readGrantLedger(session)
    const metadataKeyPresent = hasGrantLedgerKey(session)
    const staleTargets = new Set()
    for (const resource of resources) {
      const related = grantList.filter((grant) => grant.resource === resource)
      const hasActive = related.some((grant) => !grant.releasing)
      if (related.length > 0 && !hasActive) staleTargets.add(resource)
      if (ledgerBefore.includes(resource) && !hasActive) staleTargets.add(resource)
    }

    const needsRecovery =
      listPending ||
      pendingSessions.has(sessionID) ||
      grantList.length > 0 ||
      ledgerBefore.length > 0 ||
      metadataKeyPresent
    const removedByRecovery = new Set()
    if (needsRecovery) {
      try {
        if (listPending) {
          const globalResult = await reconcileAll({ releaseAll: false })
          const listFailure = globalResult.failed.find((item) => item.sessionID === "__list__")
          if (listFailure) throw new Error(listFailure.error || "session list reconciliation failed")
        }
        if (
          pendingSessions.has(sessionID) ||
          grantList.length > 0 ||
          ledgerBefore.length > 0 ||
          metadataKeyPresent
        ) {
          const outcome = await reconcileSession(sessionID, { releaseAll: false, agent: eventAgent })
          for (const resource of outcome.removed || []) removedByRecovery.add(resource)
        }
      } catch (err) {
        rememberError(sessionID, err)
        event.effect = "deny"
        event.message = "Filesystem read grant cleanup failed; retry required"
        armTimer()
        return
      }
    }
    if (resources.some((resource) => staleTargets.has(resource) || removedByRecovery.has(resource))) {
      event.effect = "deny"
      event.message = "Stale filesystem read grant removed; retry required"
    }
    armTimer()
  }

  async function onRuntimeEvent(event) {
    const type = event?.type
    if (typeof type !== "string") return
    if (type === "location.shutdown") {
      try {
        await reconcileAll({ releaseAll: true })
      } finally {
        shutdown()
      }
      return
    }
    if (listPending) {
      try {
        await reconcileAll({ releaseAll: false })
      } catch (err) {
        rememberListError(err)
      }
    }
    const data = event?.data && typeof event.data === "object" ? event.data : {}
    const sessionID = typeof data.sessionID === "string" ? data.sessionID : null
    if (!sessionID) {
      armTimer()
      return
    }
    if (type === "session.tool.success" || type === "session.tool.failed") {
      const id = typeof data.id === "string" ? data.id : null
      if (id) {
        const key = `${sessionID}:${id}`
        if (grants.has(key)) {
          try {
            await releaseGrant(key)
          } catch (err) {
            rememberError(sessionID, err)
          }
        }
      }
      if (pendingSessions.has(sessionID)) {
        try {
          await reconcileSession(sessionID, { releaseAll: false })
        } catch (err) {
          rememberError(sessionID, err)
        }
      }
      armTimer()
      return
    }
    if (
      [
        "session.step.ended",
        "session.step.failed",
        "session.idle",
        "session.moved",
        "session.archived",
        "session.agent.selected",
        "session.execution.failed",
        "session.execution.interrupted",
        "session.execution.succeeded",
      ].includes(type)
    ) {
      try {
        await reconcileSession(sessionID, { releaseAll: true })
      } catch (err) {
        rememberError(sessionID, err)
      }
      armTimer()
      return
    }
    if (type === "session.deleted") {
      for (const [key, grant] of [...grants]) {
        if (grant.sessionID === sessionID) grants.delete(key)
      }
      pendingSessions.delete(sessionID)
      sessionErrors.delete(sessionID)
      armTimer()
    }
  }

  function shutdown() {
    stopped = true
    if (timer !== null) {
      timerClear(timer)
      timer = null
    }
  }

  function pendingState() {
    return {
      pendingSessions: [...pendingSessions],
      errors: Object.fromEntries(sessionErrors),
      listPending,
      listError,
      timerScheduled: timer !== null,
      grants: [...grants.entries()].map(([key, grant]) => ({
        key,
        sessionID: grant.sessionID,
        resource: grant.resource,
        releasing: grant.releasing,
        owned: grant.owned,
        role: grant.role,
        agent: grant.agent,
      })),
    }
  }

  return {
    before,
    after,
    onPermissionEvaluate,
    onRuntimeEvent,
    reconcileSession,
    reconcileAll,
    shutdown,
    pendingState,
    _grants: grants,
  }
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

export const PRODUCT_AGENT_IDS = Object.freeze([
  "OpenCode MSFS",
  "msfs-cache-updater",
  "MSFS-Research-SubAgent",
  "MSFS-Source-Scout",
  "MSFS-Cache-Writer-Subagent",
  "plan-msfs",
  "triage-dump",
])

export const TRIAGE_AGENT_ID = "triage-dump"

// Native OpenCode extras that are unrelated to the product workflow. Their
// permission/registry action ids are identical to the exposed tool ids.
export const NATIVE_EXTRA_DENY_ACTIONS = Object.freeze([
  "automation_create",
  "automation_delete",
  "automation_list",
  "automation_pause",
  "automation_resume",
  "automation_update",
  "classify",
  "generate_image",
  "generate_video",
  "opencode_list_mcp_events",
  "opencode_list_mcp_resources",
  "opencode_models",
  "opencode_read_mcp_resource",
  "opencode_session_create",
  "opencode_session_interrupt",
  "opencode_session_move",
  "opencode_session_prompt",
  "opencode_session_rename",
  "opencode_worktree_create",
  "opencode_worktree_list",
])

const PRODUCT_AGENT_ID_SET = new Set(PRODUCT_AGENT_IDS)
const NATIVE_EXTRA_DENY_ACTION_SET = new Set(NATIVE_EXTRA_DENY_ACTIONS)

function actionPatternMatches(pattern, action) {
  if (typeof pattern !== "string" || !pattern) return false
  if (pattern === action || pattern === "*") return true
  if (!pattern.includes("*") && !pattern.includes("?")) return false
  const escaped = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")
  try {
    return new RegExp(`^${escaped}$`).test(action)
  } catch {
    return false
  }
}

function universalResource(resource) {
  return typeof resource === "string" && /^\*+(?: \*)?$/.test(resource)
}

function hasExactEffectiveDeny(permissions, action) {
  for (let index = permissions.length - 1; index >= 0; index -= 1) {
    const rule = permissions[index]
    if (!rule || typeof rule !== "object") continue
    if (!actionPatternMatches(rule.action, action)) continue
    if (!universalResource(rule.resource)) continue
    return rule.effect === "deny" && rule.action === action && rule.resource === "*"
  }
  return false
}

export function triageMsfsActions(manifest) {
  if (!manifest || !Array.isArray(manifest.tools)) {
    throw new Error("E_PLUGIN_EXPOSURE: manifest tools are unavailable for Triage exposure tightening")
  }
  const actions = new Set()
  for (const spec of manifest.tools) {
    if (spec && typeof spec.action === "string" && spec.action) actions.add(spec.action)
  }
  if (manifest.policy && typeof manifest.policy === "object") {
    for (const action of Object.keys(manifest.policy)) {
      if (typeof action === "string" && action.startsWith("msfs_")) actions.add(action)
    }
  }
  if (actions.size === 0) {
    throw new Error("E_PLUGIN_EXPOSURE: manifest has no msfs plugin actions for Triage exposure tightening")
  }
  return [...actions]
}

export function exposureDenyActionsForAgent(agentId, manifest) {
  if (!PRODUCT_AGENT_ID_SET.has(agentId)) return null
  const actions = [...NATIVE_EXTRA_DENY_ACTIONS]
  if (agentId === TRIAGE_AGENT_ID) {
    actions.push(...triageMsfsActions(manifest), "execute", "subagent")
  }
  return [...new Set(actions)]
}

export function applyAgentExposureTightening(editor, manifest) {
  if (!editor || typeof editor.list !== "function") {
    throw new Error("E_PLUGIN_EXPOSURE: ctx.agent.transform editor.list is unavailable")
  }
  const listed = editor.list()
  if (!Array.isArray(listed)) {
    throw new Error("E_PLUGIN_EXPOSURE: ctx.agent.transform editor.list returned an invalid agent list")
  }
  const targets = new Map()
  for (const agent of listed) {
    if (agent && typeof agent.id === "string" && PRODUCT_AGENT_ID_SET.has(agent.id)) {
      targets.set(agent.id, agent)
    }
  }
  const summary = { targeted: [...PRODUCT_AGENT_IDS], appendedRules: 0, created: [], agents: {} }
  for (const agentId of PRODUCT_AGENT_IDS) {
    let agent = targets.get(agentId)
    if (!agent) {
      // OpenCode 2.6.5 can run local plugin transforms before the config agent
      // plugin adds custom agents. Create the scoped placeholder through the
      // supported editor.update shape so subsequent config transforms populate
      // the real agent definition while keeping our last-match deny rules.
      if (typeof editor.update !== "function") {
        throw new Error(
          `E_PLUGIN_EXPOSURE: required product agent "${agentId}" is unavailable during exposure transform`,
        )
      }
      try {
        editor.update(agentId, (created) => {
          if (!created || typeof created !== "object") {
            throw new Error(`product agent "${agentId}" placeholder shape is invalid`)
          }
          if (!Array.isArray(created.permissions)) {
            throw new Error(`product agent "${agentId}" permissions list is unavailable`)
          }
          agent = created
        })
      } catch (err) {
        throw new Error(
          `E_PLUGIN_EXPOSURE: product agent "${agentId}" could not be prepared during exposure transform: ${err?.message || String(err)}`,
        )
      }
      if (!agent) {
        throw new Error(
          `E_PLUGIN_EXPOSURE: product agent "${agentId}" was not created during exposure transform`,
        )
      }
      summary.created.push(agentId)
    }
    if (!Array.isArray(agent.permissions)) {
      throw new Error(`E_PLUGIN_EXPOSURE: product agent "${agentId}" permissions list is unavailable`)
    }
    const actions = exposureDenyActionsForAgent(agentId, manifest)
    let appended = 0
    for (const action of actions) {
      if (hasExactEffectiveDeny(agent.permissions, action)) continue
      agent.permissions.push({ action, resource: "*", effect: "deny" })
      appended += 1
    }
    summary.appendedRules += appended
    summary.agents[agentId] = { appended, denyActions: actions.length }
  }
  return summary
}

export async function applyRuntimeExposureTightening(ctx, manifest) {
  const transform = ctx?.agent?.transform
  if (typeof transform !== "function") {
    throw new Error(
      "E_PLUGIN_EXPOSURE: ctx.agent.transform is unavailable; refusing to leave broad native tool exposure",
    )
  }
  // OpenCode 2.6.5 resolves the transform registration and invokes the editor
  // callback while rebuilding the agent registry. Validate the editor shape
  // inside the callback and surface any failure as E_PLUGIN_EXPOSURE so the
  // runtime cannot silently keep broad exposure.
  let summary = null
  await transform((editor) => {
    summary = applyAgentExposureTightening(editor, manifest)
    return summary
  })
  return summary || { scheduled: true, targeted: [...PRODUCT_AGENT_IDS], appendedRules: null, agents: {} }
}

export function createExposureGuard({ manifest } = {}) {
  const pluginTools = new Set()
  for (const spec of manifest?.tools || []) {
    if (!spec || typeof spec.name !== "string" || !spec.name) continue
    pluginTools.add(spec.name)
    pluginTools.add(`msfs_${spec.name}`)
    pluginTools.add(`msfs.${spec.name}`)
    if (typeof spec.action === "string" && spec.action) pluginTools.add(spec.action)
  }
  async function before(event) {
    const agent = typeof event?.agent === "string" ? event.agent : ""
    if (!PRODUCT_AGENT_ID_SET.has(agent)) return
    const tool = typeof event?.tool === "string" ? event.tool : ""
    if (!tool) return
    // The runtime invokes execute.before even for names absent from the
    // request tool list (event.info is undefined) and then returns its own
    // "No tool named" error. Only block when the runtime actually resolved a
    // callable tool definition, covering a snapshot-filtering bypass while
    // preserving normal unavailable-tool errors.
    if (event?.info === undefined || event?.info === null) return
    if (NATIVE_EXTRA_DENY_ACTION_SET.has(tool)) {
      throw new Error(`E_TOOL_EXPOSURE: tool "${tool}" is hidden for agent "${agent}"`)
    }
    if (agent === TRIAGE_AGENT_ID && (tool === "execute" || tool === "subagent" || pluginTools.has(tool))) {
      throw new Error(`E_TOOL_EXPOSURE: tool "${tool}" is hidden for agent "${agent}"`)
    }
  }
  return { before }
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

const RESULT_SUBMIT_FAILURE_MEMORY = new Map()

function _resultSubmitFailureKey(context, input) {
  const session = typeof context?.sessionID === "string" && context.sessionID ? context.sessionID : "no-session"
  const requestRef = typeof input?.draft?.requestRef === "string" ? input.draft.requestRef : ""
  return `${session}|result_submit|${requestRef}`
}

function _valueAtJsonPath(input, path) {
  if (path === "$") return { found: true, value: input }
  if (typeof path !== "string" || !path.startsWith("$")) return { found: false, value: undefined }
  let index = 1
  let current = input
  while (index < path.length) {
    if (path[index] === ".") {
      let end = index + 1
      while (end < path.length && path[end] !== "." && path[end] !== "[") end += 1
      const key = path.slice(index + 1, end)
      if (!key || current === null || typeof current !== "object" || !(key in current)) {
        return { found: false, value: undefined }
      }
      current = current[key]
      index = end
    } else if (path[index] === "[") {
      const close = path.indexOf("]", index + 1)
      if (close < 0) return { found: false, value: undefined }
      const raw = path.slice(index + 1, close)
      if (!/^\d+$/.test(raw)) return { found: false, value: undefined }
      const arrayIndex = Number(raw)
      if (!Array.isArray(current) || arrayIndex < 0 || arrayIndex >= current.length) {
        return { found: false, value: undefined }
      }
      current = current[arrayIndex]
      index = close + 1
    } else {
      return { found: false, value: undefined }
    }
  }
  return { found: true, value: current }
}

function _valueFingerprint(value) {
  try {
    const serialized = JSON.stringify(value)
    return serialized === undefined ? "__UNDEFINED__" : serialized
  } catch {
    return String(value)
  }
}

function _validationErrors(result) {
  const details = result?.details
  if (!details || typeof details !== "object" || !Array.isArray(details.errors)) return []
  return details.errors.filter((entry) => entry && typeof entry === "object")
}

function _errorSignature(errors) {
  return JSON.stringify(
    errors.map((entry) => ({
      code: typeof entry.code === "string" ? entry.code : "",
      path: typeof entry.path === "string" ? entry.path : "$",
      message: typeof entry.message === "string" ? entry.message : "",
    })),
  )
}

/**
 * Recognize repeated result_submit validation errors for the same session/requestRef.
 * Every modified payload still goes to the engine and is validated; this only annotates
 * repeated failures whose specific error signature and offending field value are unchanged.
 * State is process-local (no durable persistence) and never claims to guarantee agent stop.
 */
export function recognizeRepeatedResultSubmitFailure({ toolName, input, context, result } = {}) {
  if (toolName !== "result_submit" || !result || typeof result !== "object") return result
  const key = _resultSubmitFailureKey(context, input)
  if (result.ok === true) {
    RESULT_SUBMIT_FAILURE_MEMORY.delete(key)
    return result
  }
  const errors = _validationErrors(result)
  if (!errors.length) return result
  const signature = _errorSignature(errors)
  const primary = errors[0]
  const errorPath = typeof primary.path === "string" && primary.path ? primary.path : "$"
  let located = _valueAtJsonPath(input, errorPath)
  if (!located.found && input && typeof input === "object" && input.draft && typeof input.draft === "object") {
    located = _valueAtJsonPath(input.draft, errorPath)
  }
  const valueFingerprint = _valueFingerprint(located.found ? located.value : "__MISSING__")
  const previous = RESULT_SUBMIT_FAILURE_MEMORY.get(key)
  let repeatCount = 1
  if (
    previous &&
    previous.signature === signature &&
    previous.path === errorPath &&
    previous.valueFingerprint === valueFingerprint
  ) {
    repeatCount = previous.repeatCount + 1
  }
  RESULT_SUBMIT_FAILURE_MEMORY.set(key, { signature, path: errorPath, valueFingerprint, repeatCount })
  if (repeatCount < 2) return result
  return {
    ...result,
    code: "E_RESULT_SUBMIT_REPEATED_INVALID",
    underlyingCode: result.code,
    message:
      `result_submit repeated the same validation error ${repeatCount} times at ${errorPath}; ` +
      "the offending field value is unchanged. Change that exact field or stop and report the unsealed " +
      "result/limitation instead of repeating unrelated edits.",
    details: {
      ...(result.details && typeof result.details === "object" ? result.details : {}),
      repeatedError: {
        repeatCount,
        path: errorPath,
        unchangedField: errorPath,
        errorCode: typeof primary.code === "string" ? primary.code : null,
        errorMessage: typeof primary.message === "string" ? primary.message : null,
        underlyingCode: result.code,
        guidance:
          "Every modified payload is still validated; only repeated identical error signature + unchanged offending value is recognized. Change the cited field or report incomplete/unsealed research.",
      },
    },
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
  const toolResult = recognizeRepeatedResultSubmitFailure({
    toolName: spec.name,
    input,
    context,
    result: normalized,
  })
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
  return { content: JSON.stringify(toolResult) }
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
