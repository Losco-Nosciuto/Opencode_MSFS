import { existsSync, readFileSync } from "node:fs";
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
      "Submit an ordinary knowledge update proposal (entry.insert / entry.update). This only stages a pending proposal: it never applies entries. Administrative approval is a separate explicit CLI step.",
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

export async function executeTool({ ctx, toolName, input, context, runtime, timeoutMs = 30000, env = process.env, runner = runEngineProcess }) {
  const spec = TOOL_BY_NAME[toolName];
  if (!spec) throw new Error(`E_PLUGIN_UNKNOWN_TOOL: ${toolName}`);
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
