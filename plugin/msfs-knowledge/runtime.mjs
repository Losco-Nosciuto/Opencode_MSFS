import { existsSync, readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

export const TOOL_SPECS = [
  {
    name: "knowledge_search",
    description:
      "Deterministic read-only search of the shared MSFS 2024 knowledge cache. Returns concise candidates with entry IDs, category, status values, revision and snippet.",
    action: "msfs_knowledge_search",
    input: {
      type: "object",
      properties: {
        query: { type: "string" },
        category: { anyOf: [{ type: "integer" }, { type: "string" }] },
        tag: { type: "string" },
        status: { type: "string" },
        kind: { type: "string" },
        limit: { type: "integer", minimum: 1, maximum: 100 },
        offset: { type: "integer", minimum: 0 },
        snippetChars: { type: "integer", minimum: 1, maximum: 4000 },
      },
      additionalProperties: false,
    },
  },
  {
    name: "knowledge_get",
    description: "Retrieve one complete MSFS 2024 knowledge entry by id (UUID), including sources, relations, revision and category context.",
    action: "msfs_knowledge_get",
    input: {
      type: "object",
      properties: {
        id: { type: "string", minLength: 1 },
      },
      required: ["id"],
      additionalProperties: false,
    },
  },
  {
    name: "knowledge_info",
    description: "Return knowledge store schema/status metadata, counts, integrity summary and the resolved KNOWLEDGE_GUIDE.md path.",
    action: "msfs_knowledge_info",
    input: {
      type: "object",
      properties: {},
      additionalProperties: false,
    },
  },
  {
    name: "knowledge_update",
    description:
      "Submit an ordinary knowledge update proposal (entry.insert / entry.update). This only stages a pending proposal: it never applies entries. Administrative approval uses the deterministic native Form in OpenCode Desktop; the interactive terminal remains an alternative administrative channel.",
    action: "msfs_knowledge_update",
    input: {
      type: "object",
      properties: {
        idempotencyKey: { type: "string", minLength: 1 },
        summary: { type: "string", minLength: 1 },
        operations: { type: "array", minItems: 1, items: { type: "object" } },
        proposalVersion: { type: "integer", enum: [1] },
        kind: { type: "string", enum: ["ordinary"] },
      },
      required: ["idempotencyKey", "summary", "operations"],
      additionalProperties: false,
    },
  },
];

export const TOOL_BY_NAME = Object.fromEntries(TOOL_SPECS.map((spec) => [spec.name, spec]));

export function isPlanAgent(agent) {
  return typeof agent === "string" && agent.trim().toLowerCase() === "plan";
}

function markerAt(root) {
  if (typeof root !== "string" || !root.trim()) return false;
  const marker = path.join(root, ".opencode", "msfs-knowledge.json");
  if (!existsSync(marker)) return false;
  try {
    const data = JSON.parse(readFileSync(marker, "utf8"));
    return (
      data &&
      typeof data === "object" &&
      data.schemaVersion === 1 &&
      data.product === "OpenCode MSFS" &&
      typeof data.activationId === "string" &&
      data.activationId.startsWith("act_")
    );
  } catch {
    return false;
  }
}

export function resolveActivation(location) {
  const candidates = [];
  const project = location?.project;
  if (project && typeof project.directory === "string") candidates.push(project.directory);
  if (project && typeof project.canonical === "string") candidates.push(project.canonical);
  if (typeof location?.directory === "string") candidates.push(location.directory);

  const seen = new Set();
  for (const candidate of candidates) {
    const root = path.resolve(candidate);
    if (seen.has(root)) continue;
    seen.add(root);
    if (markerAt(root)) return { active: true, root };
  }

  // If OpenCode did not provide a project directory, walk upward from the
  // workspace. With a project directory, only the explicit candidates count:
  // activation is a project-root property, not an ancestor-directory property.
  if (!(project && typeof project.directory === "string") && typeof location?.directory === "string") {
    let current = path.resolve(location.directory);
    while (true) {
      if (markerAt(current)) return { active: true, root: current };
      const parent = path.dirname(current);
      if (parent === current) break;
      current = parent;
    }
  }
  return { active: false, root: null };
}

export function resolveRuntime(pluginUrl, env = process.env) {
  const pluginPath =
    pluginUrl instanceof URL
      ? fileURLToPath(pluginUrl)
      : typeof pluginUrl === "string" && pluginUrl.startsWith("file:")
        ? fileURLToPath(new URL(pluginUrl))
        : path.resolve(String(pluginUrl));
  const pluginDir = path.dirname(pluginPath);
  const pointerPath =
    typeof env?.MSFS_KNOWLEDGE_INSTALL_JSON === "string" && env.MSFS_KNOWLEDGE_INSTALL_JSON.trim()
      ? path.resolve(env.MSFS_KNOWLEDGE_INSTALL_JSON)
      : path.join(pluginDir, "install.json");
  if (!existsSync(pointerPath)) throw new Error(`E_PLUGIN_INSTALL_MISSING: ${pointerPath}`);
  let pointer;
  try {
    pointer = JSON.parse(readFileSync(pointerPath, "utf8"));
  } catch (err) {
    throw new Error(`E_PLUGIN_INSTALL_INVALID: ${err?.message || String(err)}`);
  }
  if (
    !pointer ||
    typeof pointer !== "object" ||
    pointer.schemaVersion !== 1 ||
    typeof pointer.centralDir !== "string" ||
    !pointer.centralDir.trim() ||
    typeof pointer.engineConfig !== "string" ||
    !pointer.engineConfig.trim() ||
    typeof pointer.python !== "string" ||
    !pointer.python.trim()
  ) {
    throw new Error("E_PLUGIN_INSTALL_INVALID: install.json requires schemaVersion, centralDir, engineConfig and python");
  }
  const centralDir = path.resolve(pointer.centralDir);
  const launcherPy = path.join(centralDir, "bin", "msfs-engine.py");
  if (!existsSync(launcherPy)) throw new Error(`E_PLUGIN_RUNTIME_MISSING: ${launcherPy}`);
  if (!existsSync(path.resolve(pointer.engineConfig))) throw new Error(`E_PLUGIN_CONFIG_MISSING: ${pointer.engineConfig}`);
  return {
    pointerPath,
    centralDir,
    engineConfig: path.resolve(pointer.engineConfig),
    python: pointer.python,
    launcherPy,
  };
}

export function buildInvocation(toolName, input, runtime) {
  const value = input && typeof input === "object" ? input : {};
  const prefix = [runtime.python, "-I", runtime.launcherPy, "knowledge"];
  if (toolName === "knowledge_info") {
    return { command: [...prefix, "info"], stdin: null };
  }
  if (toolName === "knowledge_get") {
    if (typeof value.id !== "string" || !value.id.trim()) {
      throw new Error("E_PLUGIN_INPUT: id must be a non-empty string");
    }
    return { command: [...prefix, "get", "--id", value.id], stdin: null };
  }
  if (toolName === "knowledge_search") {
    const args = [...prefix, "search"];
    if (value.category !== undefined && value.category !== null) args.push("--category", String(value.category));
    if (typeof value.tag === "string") args.push("--tag", value.tag);
    if (typeof value.status === "string") args.push("--status", value.status);
    if (typeof value.kind === "string") args.push("--kind", value.kind);
    if (value.limit !== undefined) args.push("--limit", String(value.limit));
    if (value.offset !== undefined) args.push("--offset", String(value.offset));
    if (value.snippetChars !== undefined) args.push("--snippet-chars", String(value.snippetChars));
    if (typeof value.query === "string" && value.query.length > 0) args.push("--", value.query);
    return { command: args, stdin: null };
  }
  if (toolName === "knowledge_update") {
    if (value.kind !== undefined && value.kind !== "ordinary") {
      throw new Error("E_PLUGIN_STRUCTURAL_FORBIDDEN: knowledge_update accepts ordinary proposals only");
    }
    const payload = {
      proposalVersion: value.proposalVersion === undefined ? 1 : value.proposalVersion,
      kind: "ordinary",
      idempotencyKey: value.idempotencyKey,
      summary: value.summary,
      operations: value.operations,
    };
    return { command: [...prefix, "submit", "--file", "-"], stdin: JSON.stringify(payload) };
  }
  throw new Error(`E_PLUGIN_UNKNOWN_TOOL: ${toolName}`);
}

function terminate(child) {
  if (!child || !child.pid || child.exitCode !== null) return;
  try {
    if (process.platform === "win32") {
      spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" });
    } else {
      process.kill(-child.pid, "SIGTERM");
      setTimeout(() => {
        try {
          if (child.exitCode === null) process.kill(-child.pid, "SIGKILL");
        } catch {}
      }, 250).unref?.();
    }
  } catch {
    try {
      child.kill("SIGKILL");
    } catch {}
  }
}

export function runEngineProcess({ runtime, command, stdin, timeoutMs = 30000, signal, env = process.env }) {
  return new Promise((resolve) => {
    if (signal?.aborted) {
      resolve({ code: null, signal: null, stdout: "", stderr: "", timedOut: false, cancelled: true, error: null });
      return;
    }
    let child;
    try {
      child = spawn(command[0], command.slice(1), {
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
        detached: process.platform !== "win32",
        env,
      });
    } catch (err) {
      resolve({ code: null, signal: null, stdout: "", stderr: "", timedOut: false, cancelled: false, error: err });
      return;
    }
    let stdout = "";
    let stderr = "";
    let settled = false;
    let timedOut = false;
    let cancelled = false;
    let timer = null;
    const finish = (code, sig, error = null) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      if (signal && onAbort) {
        try {
          signal.removeEventListener("abort", onAbort);
        } catch {}
      }
      resolve({ code, signal: sig, stdout, stderr, timedOut, cancelled, error });
    };
    const onAbort = () => {
      cancelled = true;
      terminate(child);
    };
    if (signal) signal.addEventListener("abort", onAbort, { once: true });
    child.stdout?.on("data", (chunk) => {
      stdout += chunk.toString("utf8");
    });
    child.stderr?.on("data", (chunk) => {
      stderr += chunk.toString("utf8");
    });
    child.on("error", (err) => finish(null, null, err));
    child.on("close", (code, sig) => finish(code, sig));
    if (timeoutMs > 0) {
      timer = setTimeout(() => {
        timedOut = true;
        terminate(child);
      }, timeoutMs);
      timer.unref?.();
    }
    if (child.stdin) {
      child.stdin.on("error", () => {});
      if (typeof stdin === "string") child.stdin.end(stdin);
      else child.stdin.end();
    }
  });
}

function engineErrorFromResult(result) {
  if (result.cancelled) return new Error("E_PLUGIN_CANCELLED: tool invocation was cancelled");
  if (result.timedOut) return new Error("E_PLUGIN_TIMEOUT: engine invocation timed out");
  if (result.error) return new Error(`E_PLUGIN_SPAWN: ${result.error.message || String(result.error)}`);
  if (result.code !== 0) {
    const text = (result.stderr || "").trim();
    if (text) {
      try {
        const parsed = JSON.parse(text);
        return new Error(JSON.stringify(parsed));
      } catch {
        return new Error(`E_PLUGIN_ENGINE: ${text}`);
      }
    }
    return new Error(`E_PLUGIN_ENGINE: engine exited with code ${result.code}`);
  }
  return null;
}

export async function executeTool({ ctx, toolName, input, context, runtime, timeoutMs = 30000, env = process.env, runner = runEngineProcess, activationGuard }) {
  const spec = TOOL_BY_NAME[toolName];
  if (!spec) throw new Error(`E_PLUGIN_UNKNOWN_TOOL: ${toolName}`);
  if (typeof activationGuard !== "function") throw new Error("E_PLUGIN_ACTIVATION_GUARD_UNAVAILABLE: activation guard unavailable");
  const activation = await activationGuard();
  if (!activation || activation.active !== true || (Array.isArray(activation.conflicts) && activation.conflicts.length > 0)) {
    throw new Error("E_PROJECT_NOT_ACTIVE: project activation is not operational");
  }
  if (toolName === "knowledge_update" && isPlanAgent(context?.agent)) {
    throw new Error("E_PLAN_READ_ONLY: Plan is read-only; msfs_knowledge_update is unavailable");
  }
  if (ctx?.permission && typeof ctx.permission.assert === "function") {
    await ctx.permission.assert({
      sessionID: context?.sessionID,
      agent: context?.agent,
      source: { type: "tool", messageID: context?.messageID, id: context?.id },
      action: spec.action,
      resources: toolName === "knowledge_update" ? ["batch"] : ["*"],
    });
  } else {
    throw new Error("E_PLUGIN_PERMISSION_UNAVAILABLE: permission.assert unavailable");
  }
  const invocation = buildInvocation(toolName, input, runtime);
  if (toolName === "knowledge_update" && invocation.command) {
    if (typeof context?.sessionID === "string" && context.sessionID) invocation.command.push("--session-id", context.sessionID);
    if (typeof context?.agent === "string" && context.agent) invocation.command.push("--agent", context.agent);
  }
  const result = await runner({
    runtime,
    command: invocation.command,
    stdin: invocation.stdin,
    timeoutMs,
    signal: context?.signal || context?.abortSignal,
    env,
  });
  const failure = engineErrorFromResult(result);
  if (failure) throw failure;
  let parsed;
  try {
    parsed = JSON.parse((result.stdout || "").trim());
  } catch (err) {
    throw new Error(`E_PLUGIN_ENGINE_OUTPUT: ${err?.message || String(err)}`);
  }
  return { content: JSON.stringify(parsed) };
}

export async function applyPlanReadOnly(ctx) {
  let transformApplied = false;
  if (ctx?.agent && typeof ctx.agent.transform === "function") {
    try {
      await ctx.agent.transform((editor) => {
        let plan;
        if (typeof editor?.get === "function") plan = editor.get("plan");
        if (!plan && typeof editor?.list === "function") plan = editor.list().find((item) => item?.id === "plan");
        if (plan && Array.isArray(plan.permissions)) {
          const exists = plan.permissions.some(
            (rule) => rule && rule.action === "msfs_knowledge_update" && rule.resource === "*" && rule.effect === "deny",
          );
          if (!exists) plan.permissions.push({ action: "msfs_knowledge_update", resource: "*", effect: "deny" });
          transformApplied = true;
        }
      });
    } catch {
      transformApplied = false;
    }
  }
  if (ctx?.permission && typeof ctx.permission.hook === "function") {
    await ctx.permission.hook("evaluate", (event) => {
      if (event && event.action === "msfs_knowledge_update" && isPlanAgent(event.agent)) {
        event.effect = "deny";
        event.message = "Plan is read-only: msfs_knowledge_update is unavailable";
      }
    });
  }
  return { transformApplied };
}

// --- V3-5 status / activation control plane -------------------------------

const projectQueues = new Map();

function withProjectQueue(key, work) {
  const previous = projectQueues.get(key) || Promise.resolve();
  const next = previous.catch(() => {}).then(work);
  const marker = next.catch(() => {}).then(() => {
    if (projectQueues.get(key) === marker) projectQueues.delete(key);
  });
  projectQueues.set(key, marker);
  return next;
}

function digestFile(file) {
  if (!existsSync(file)) return { exists: false, sha256: null };
  try {
    return { exists: true, sha256: createHash("sha256").update(readFileSync(file)).digest("hex") };
  } catch {
    return { exists: true, sha256: "unreadable" };
  }
}

function sha256Text(value) {
  return createHash("sha256").update(String(value)).digest("hex");
}

function decodeEngineError(result) {
  const text = (result?.stderr || result?.stdout || "").trim();
  if (text) {
    try {
      const parsed = JSON.parse(text);
      const err = parsed?.error || parsed;
      if (err && typeof err === "object") {
        return {
          code: typeof err.code === "string" ? err.code : "E_PLUGIN_ENGINE",
          message: typeof err.message === "string" ? err.message : text.slice(0, 500),
          details: err.details && typeof err.details === "object" ? err.details : undefined,
        };
      }
    } catch {}
    return { code: "E_PLUGIN_ENGINE", message: text.slice(0, 500) };
  }
  if (result?.timedOut) return { code: "E_PLUGIN_TIMEOUT", message: "engine invocation timed out" };
  if (result?.cancelled) return { code: "E_PLUGIN_CANCELLED", message: "engine invocation was cancelled" };
  if (result?.error) return { code: "E_PLUGIN_SPAWN", message: String(result.error.message || result.error) };
  return { code: "E_PLUGIN_ENGINE", message: `engine exited with code ${result?.code}` };
}

async function runProjectCommand({ runtime, args, runner = runEngineProcess, timeoutMs = 15000, signal, env = process.env }) {
  if (!runtime) throw Object.assign(new Error("E_PLUGIN_RUNTIME_UNAVAILABLE: runtime is not installed"), { code: "E_PLUGIN_RUNTIME_UNAVAILABLE" });
  const result = await runner({
    runtime,
    command: [runtime.python, "-I", runtime.launcherPy, "project", ...args],
    stdin: null,
    timeoutMs,
    signal,
    env,
  });
  if (result.cancelled || result.timedOut || result.error || result.code !== 0) {
    const failure = decodeEngineError(result);
    const err = new Error(`${failure.code}: ${failure.message}`);
    err.code = failure.code;
    err.details = failure.details;
    throw err;
  }
  try {
    const parsed = JSON.parse((result.stdout || "").trim());
    if (!parsed || typeof parsed !== "object") throw new Error("not an object");
    return parsed;
  } catch {
    throw Object.assign(new Error("E_PLUGIN_ENGINE_OUTPUT: project command returned invalid JSON"), { code: "E_PLUGIN_ENGINE_OUTPUT" });
  }
}

export async function readProjectStatus({ runtime, directory, runner = runEngineProcess, timeoutMs = 15000, signal, env = process.env }) {
  if (typeof directory !== "string" || !directory.trim()) {
    throw Object.assign(new Error("E_PLUGIN_PROJECT_MISSING: no project directory in location"), { code: "E_PLUGIN_PROJECT_MISSING" });
  }
  const result = await runProjectCommand({ runtime, args: ["status", path.resolve(directory)], runner, timeoutMs, signal, env });
  const failures = [];
  if (Array.isArray(result.conflicts) && result.conflicts.length > 0) failures.push(...result.conflicts);
  if (result.state === "conflict") failures.push({ path: result.projectRoot || directory, reason: "activation conflict" });
  return {
    projectRoot: typeof result.projectRoot === "string" ? result.projectRoot : path.resolve(directory),
    active: result.active === true,
    state: typeof result.state === "string" ? result.state : "unknown",
    activationId: typeof result.activationId === "string" ? result.activationId : null,
    instructionsFile: typeof result.instructionsFile === "string" ? result.instructionsFile : null,
    blockCurrent: result.blockCurrent === true,
    templateOutdated: result.templateOutdated === true,
    conflicts: failures,
    warnings: Array.isArray(result.warnings) ? result.warnings : [],
  };
}

async function runtimeProbeOk({ runtime, runner = runEngineProcess, timeoutMs = 15000, signal, env = process.env }) {
  try {
    const result = await runner({
      runtime,
      command: [runtime.python, "-I", runtime.launcherPy, "knowledge", "info"],
      stdin: null,
      timeoutMs,
      signal,
      env,
    });
    if (result.cancelled || result.timedOut || result.error || result.code !== 0) return false;
    const parsed = JSON.parse((result.stdout || "").trim());
    return parsed?.ok === true;
  } catch {
    return false;
  }
}

/**
 * Effective project/plugin status. Green requires an active project, current
 * instructions, runtime probe success AND a matching registered tool set.
 * Any mismatch or uncertainty is yellow; red requires a clean inactive state.
 */
export async function inspectProjectStatus({
  runtime,
  directory,
  toolsRegistered,
  runner = runEngineProcess,
  timeoutMs = 15000,
  signal,
  env = process.env,
}) {
  const base = {
    state: "yellow",
    code: "UNVERIFIED",
    message: "Stato non verificabile",
    active: false,
    projectRoot: typeof directory === "string" ? path.resolve(directory) : null,
    toolsRegistered: toolsRegistered === true,
    reloadRequired: false,
    operational: false,
  };
  if (typeof directory !== "string" || !directory.trim()) {
    return { ...base, code: "NO_PROJECT", message: "Nessun progetto corrente" };
  }
  if (!runtime) {
    return { ...base, code: "RUNTIME_UNAVAILABLE", message: "Runtime MSFS non disponibile o installazione incompleta" };
  }
  let project;
  try {
    project = await readProjectStatus({ runtime, directory, runner, timeoutMs, signal, env });
  } catch (err) {
    return { ...base, code: "STATUS_UNAVAILABLE", message: `Verifica progetto non riuscita: ${err?.message || String(err)}` };
  }
  const common = { ...base, active: project.active, projectRoot: project.projectRoot, activationId: project.activationId, instructionsFile: project.instructionsFile };
  if (project.conflicts.length > 0 || project.state === "conflict") {
    return { ...common, code: "ACTIVATION_CONFLICT", message: "Marker e istruzioni del progetto non sono coerenti" };
  }
  if (project.active !== (toolsRegistered === true)) {
    return {
      ...common,
      code: "RELOAD_REQUIRED",
      message: project.active ? "Progetto attivato dopo il caricamento: ricarica necessaria" : "Progetto disattivato ma tool ancora registrati: ricarica necessaria",
      reloadRequired: true,
    };
  }
  if (!project.active) {
    return { ...common, state: "red", code: "INACTIVE", message: "Progetto non attivato", operational: false };
  }
  if (!project.blockCurrent || project.templateOutdated) {
    return { ...common, code: "INSTRUCTIONS_OUTDATED", message: "Istruzioni del progetto incomplete o non aggiornate" };
  }
  if (!(await runtimeProbeOk({ runtime, runner, timeoutMs, signal, env }))) {
    return { ...common, code: "RUNTIME_UNAVAILABLE", message: "Runtime MSFS non operativo" };
  }
  return { ...common, state: "green", code: "ACTIVE", message: "Progetto attivato e strumenti operativi", operational: true };
}

async function preconditionSnapshot({ runtime, directory, action, runner, env = process.env, signal }) {
  const project = await readProjectStatus({ runtime, directory, runner, env, signal });
  const root = project.projectRoot;
  const snapshot = {
    action,
    projectRoot: root,
    statusActive: project.active,
    statusState: project.state,
    activationId: project.activationId,
    marker: digestFile(path.join(root, ".opencode", "msfs-knowledge.json")),
    agents: digestFile(path.join(root, "AGENTS.md")),
    claude: digestFile(path.join(root, "CLAUDE.md")),
    engineConfig: digestFile(runtime.engineConfig),
    template: digestFile(path.join(runtime.centralDir, "templates", "AGENTS.block.md")),
  };
  return { snapshot, token: sha256Text(JSON.stringify(snapshot)), project };
}

function publicPreview(action, result) {
  return {
    action,
    changed: result.changed === true,
    projectRoot: result.projectRoot,
    activationId: result.activationId || null,
    instructionsFile: result.instructionsFile || null,
    files: Array.isArray(result.files) ? result.files : [],
    conflicts: Array.isArray(result.conflicts) ? result.conflicts : [],
    warnings: Array.isArray(result.warnings) ? result.warnings : [],
    backup: result.backup || null,
  };
}

export async function previewProjectAction({ runtime, directory, action, runner = runEngineProcess, timeoutMs = 15000, signal, env = process.env }) {
  if (action !== "activate" && action !== "deactivate") {
    return { ok: false, error: { code: "E_PLUGIN_ACTION", message: "azione non supportata" } };
  }
  try {
    if (!runtime) throw Object.assign(new Error("E_PLUGIN_RUNTIME_UNAVAILABLE: runtime non disponibile"), { code: "E_PLUGIN_RUNTIME_UNAVAILABLE" });
    const command = action === "activate" ? "activate" : "deactivate";
    const result = await runProjectCommand({ runtime, args: [command, "--dry-run", path.resolve(directory)], runner, timeoutMs, signal, env });
    const { token, project } = await preconditionSnapshot({ runtime, directory, action, runner, env, signal });
    return { ok: true, precondition: { action, projectRoot: project.projectRoot, token }, preview: publicPreview(action, result) };
  } catch (err) {
    return { ok: false, error: { code: err?.code || "E_PLUGIN_PREVIEW", message: err?.message || String(err), details: err?.details } };
  }
}

export async function applyProjectAction({
  runtime,
  directory,
  action,
  precondition,
  toolsRegistered,
  runner = runEngineProcess,
  timeoutMs = 15000,
  signal,
  env = process.env,
}) {
  if (action !== "activate" && action !== "deactivate") {
    return { ok: false, applied: false, stale: false, error: { code: "E_PLUGIN_ACTION", message: "azione non supportata" } };
  }
  if (!precondition || precondition.action !== action || typeof precondition.token !== "string" || typeof precondition.projectRoot !== "string") {
    return { ok: false, applied: false, stale: false, error: { code: "E_PLUGIN_PRECONDITION", message: "anteprima mancante o non valida" } };
  }
  const key = path.resolve(directory);
  return await withProjectQueue(key, async () => {
    const statusNow = async () =>
      inspectProjectStatus({ runtime, directory, toolsRegistered, runner, timeoutMs, signal, env });
    try {
      if (!runtime) throw Object.assign(new Error("E_PLUGIN_RUNTIME_UNAVAILABLE: runtime non disponibile"), { code: "E_PLUGIN_RUNTIME_UNAVAILABLE" });
      const current = await preconditionSnapshot({ runtime, directory, action, runner, env, signal });
      if (current.token !== precondition.token || current.project.projectRoot !== precondition.projectRoot) {
        return {
          ok: false,
          applied: false,
          stale: true,
          error: { code: "E_PLUGIN_PRECONDITION_STALE", message: "Lo stato del progetto è cambiato: ripetere l'anteprima" },
          status: await statusNow(),
        };
      }
      const command = action === "activate" ? "activate" : "deactivate";
      const preview = await runProjectCommand({ runtime, args: [command, "--dry-run", path.resolve(directory)], runner, timeoutMs, signal, env });
      if (Array.isArray(preview.conflicts) && preview.conflicts.length > 0) {
        return {
          ok: false,
          applied: false,
          stale: true,
          error: { code: "E_PLUGIN_PRECONDITION_STALE", message: "Conflitti rilevati alla rivalidazione", details: preview.conflicts },
          status: await statusNow(),
        };
      }
      const applied = await runProjectCommand({ runtime, args: [command, "--yes", path.resolve(directory)], runner, timeoutMs, signal, env });
      if (applied?.ok !== true) {
        return {
          ok: false,
          applied: false,
          stale: false,
          error: { code: "E_PLUGIN_APPLY", message: "Il motore non ha confermato l'applicazione" },
          status: await statusNow(),
        };
      }
      const post = await readProjectStatus({ runtime, directory, runner, timeoutMs, signal, env });
      const expected = action === "activate" ? post.active === true && post.state === "active" : post.active === false && post.state === "inactive";
      if (!expected) {
        return {
          ok: false,
          applied: true,
          stale: true,
          error: { code: "E_PLUGIN_CONCURRENT_CHANGE", message: "Modifica concorrente rilevata durante l'applicazione: stato riconciliato" },
          result: publicPreview(action, applied),
          status: await statusNow(),
        };
      }
      return { ok: true, applied: true, stale: false, result: publicPreview(action, applied), status: await statusNow() };
    } catch (err) {
      let status = null;
      try {
        status = await statusNow();
      } catch {}
      return {
        ok: false,
        applied: false,
        stale: false,
        error: { code: err?.code || "E_PLUGIN_APPLY", message: err?.message || String(err), details: err?.details },
        status,
      };
    }
  });
}

export async function assertProjectActive({ runtime, directory, runner = runEngineProcess, timeoutMs = 15000, signal, env = process.env }) {
  if (!runtime) throw new Error("E_PLUGIN_RUNTIME_UNAVAILABLE: runtime is not installed");
  const project = await readProjectStatus({ runtime, directory, runner, timeoutMs, signal, env });
  if (project.conflicts.length > 0 || project.state === "conflict" || project.active !== true) {
    throw new Error("E_PROJECT_NOT_ACTIVE: project activation is not operational");
  }
  return project;
}


// --- V3.6 approval control plane ------------------------------------------

async function runKnowledgeJson({ runtime, args, runner = runEngineProcess, timeoutMs = 30000, signal, env = process.env }) {
  if (!runtime) throw new Error("E_PLUGIN_RUNTIME_UNAVAILABLE: runtime is not installed");
  const result = await runner({
    runtime,
    command: [runtime.python, "-I", runtime.launcherPy, "knowledge", ...args],
    stdin: null,
    timeoutMs,
    signal,
    env,
  });
  if (result.cancelled || result.timedOut || result.error || result.code !== 0) {
    const failure = decodeEngineError(result);
    const err = new Error(`${failure.code}: ${failure.message}`);
    err.code = failure.code;
    err.details = failure.details;
    throw err;
  }
  try {
    return JSON.parse((result.stdout || "").trim());
  } catch {
    throw new Error("E_PLUGIN_ENGINE_OUTPUT: invalid JSON");
  }
}

export async function approvalSync({ runtime, directory, sessionId, runner, signal, env = process.env }) {
  if (!sessionId || !directory) return { ok: true, sessions: [] };
  const out = await runKnowledgeJson({
    runtime,
    args: ["approval", "sync", "--session-id", sessionId, "--project-root", directory],
    runner, signal, env,
  });
  return out;
}

export async function approvalAttach({ runtime, approvalId, formId, sessionId, runner, signal, env = process.env }) {
  return await runKnowledgeJson({
    runtime,
    args: ["approval", "attach", "--approval-id", approvalId, "--form-id", formId, "--session-id", sessionId],
    runner, signal, env,
  });
}

export async function approvalInvalidate({ runtime, approvalId, formId, runner, signal, env = process.env }) {
  return await runKnowledgeJson({
    runtime,
    args: ["approval", "invalidate", "--approval-id", approvalId, "--form-id", formId],
    runner, signal, env,
  });
}

export async function approvalAnswer({ runtime, approvalId, formId, answer, cancelled, runner, signal, env = process.env }) {
  const args = ["approval", "answer", "--approval-id", approvalId, "--form-id", formId];
  if (answer !== undefined && answer !== null) args.push("--answer", String(answer));
  if (cancelled) args.push("--cancelled");
  return await runKnowledgeJson({ runtime, args, runner, signal, env });
}

export async function approvalDelivered({ runtime, approvalId, runner, signal, env = process.env }) {
  return await runKnowledgeJson({
    runtime,
    args: ["approval", "delivered", "--approval-id", approvalId],
    runner, signal, env,
  });
}

export async function approvalOutcome({ runtime, approvalId, runner, signal, env = process.env }) {
  return await runKnowledgeJson({
    runtime,
    args: ["approval", "outcome", "--approval-id", approvalId],
    runner, signal, env,
  });
}
