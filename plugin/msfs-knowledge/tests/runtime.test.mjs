import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import {
  TOOL_SPECS,
  applyPlanReadOnly,
  buildInvocation,
  executeTool,
  isPlanAgent,
  resolveActivation,
  resolveRuntime,
  runEngineProcess,
} from "../runtime.mjs";

const PY = process.env.MSFS_TEST_PYTHON || "python3";

function tempDir() {
  return mkdtempSync(path.join(tmpdir(), "msfs-knowledge-plugin-"));
}

function makeInstalledRuntime(root) {
  const central = path.join(root, "msfs-knowledge");
  const bin = path.join(central, "bin");
  mkdirSync(bin, { recursive: true });
  const launcher = path.join(bin, "msfs-engine.py");
  const engine = path.join(central, "engine.json");
  writeFileSync(engine, "{}\n");
  writeFileSync(launcher, "print('{}')\n");
  const pluginDir = path.join(root, "plugins", "msfs-knowledge");
  mkdirSync(pluginDir, { recursive: true });
  const pointer = path.join(pluginDir, "install.json");
  writeFileSync(
    pointer,
    JSON.stringify({ schemaVersion: 1, centralDir: central, engineConfig: engine, python: PY }) + "\n",
  );
  return { central, pluginDir, pointer, launcher, engine, pluginUrl: path.join(pluginDir, "index.ts") };
}

test("catalog exposes exactly four tools with native action names", () => {
  assert.deepEqual(
    TOOL_SPECS.map((s) => s.name),
    ["knowledge_search", "knowledge_get", "knowledge_info", "knowledge_update"],
  );
  assert.deepEqual(
    TOOL_SPECS.map((s) => s.action),
    ["msfs_knowledge_search", "msfs_knowledge_get", "msfs_knowledge_info", "msfs_knowledge_update"],
  );
  assert.deepEqual(TOOL_SPECS.find((s) => s.name === "knowledge_get").input.required, ["id"]);
  const getSchema = TOOL_SPECS.find((s) => s.name === "knowledge_get").input;
  assert.deepEqual(Object.keys(getSchema.properties), ["id"]);
  assert.equal(getSchema.additionalProperties, false);
  assert.deepEqual(TOOL_SPECS.find((s) => s.name === "knowledge_update").input.required, [
    "idempotencyKey",
    "summary",
    "operations",
  ]);
  assert.equal(TOOL_SPECS.find((s) => s.name === "knowledge_update").input.properties.kind.enum[0], "ordinary");
});

test("resolveActivation: absent, invalid and valid markers; project-root gating", () => {
  const root = tempDir();
  try {
    const project = path.join(root, "project");
    mkdirSync(project);
    assert.deepEqual(resolveActivation({ directory: project, project: { directory: project } }), { active: false, root: null });
    mkdirSync(path.join(project, ".opencode"), { recursive: true });
    const marker = path.join(project, ".opencode", "msfs-knowledge.json");
    writeFileSync(marker, "{not json");
    assert.equal(resolveActivation({ directory: project, project: { directory: project } }).active, false);
    writeFileSync(marker, JSON.stringify({ schemaVersion: 1, product: "OpenCode MSFS", activationId: "act_test" }) + "\n");
    assert.deepEqual(resolveActivation({ directory: project, project: { directory: project } }), { active: true, root: project });
    const sub = path.join(project, "src");
    mkdirSync(sub);
    assert.equal(resolveActivation({ directory: sub, project: { directory: project } }).active, true);
    // Without project metadata, upward discovery still works.
    assert.equal(resolveActivation({ directory: sub }).active, true);
    // A marker in an ancestor is not inherited when a different project root is known.
    const other = path.join(root, "other");
    mkdirSync(other);
    assert.equal(resolveActivation({ directory: other, project: { directory: other } }).active, false);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("resolveRuntime requires a valid generated pointer and installed launcher", () => {
  const root = tempDir();
  try {
    const rt = makeInstalledRuntime(root);
    const resolved = resolveRuntime(rt.pluginUrl, {});
    assert.equal(resolved.centralDir, rt.central);
    assert.equal(resolved.launcherPy, rt.launcher);
    assert.equal(resolved.python, PY);
    writeFileSync(rt.pointer, "{}");
    assert.throws(() => resolveRuntime(rt.pluginUrl, {}), /E_PLUGIN_INSTALL_INVALID/);
    rmSync(rt.pointer);
    assert.throws(() => resolveRuntime(rt.pluginUrl, {}), /E_PLUGIN_INSTALL_MISSING/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("buildInvocation maps read tools and normalizes ordinary update only", () => {
  const runtime = { python: "/py", launcherPy: "/central/bin/msfs-engine.py" };
  const search = buildInvocation("knowledge_search", { query: "--dash query", category: 2, limit: 3, offset: 1 }, runtime);
  assert.deepEqual(search.command, [
    "/py", "-I", "/central/bin/msfs-engine.py", "knowledge", "search",
    "--category", "2", "--limit", "3", "--offset", "1", "--", "--dash query",
  ]);
  assert.equal(search.stdin, null);
  const get = buildInvocation("knowledge_get", { id: "abc" }, runtime);
  assert.deepEqual(get.command, ["/py", "-I", "/central/bin/msfs-engine.py", "knowledge", "get", "--id", "abc"]);
  assert.throws(() => buildInvocation("knowledge_get", {}, runtime), /E_PLUGIN_INPUT: id must be a non-empty string/);
  assert.throws(() => buildInvocation("knowledge_get", { id: "  " }, runtime), /E_PLUGIN_INPUT: id must be a non-empty string/);
  assert.throws(() => buildInvocation("knowledge_get", { entryId: "abc" }, runtime), /E_PLUGIN_INPUT: id must be a non-empty string/);
  const info = buildInvocation("knowledge_info", {}, runtime);
  assert.deepEqual(info.command, ["/py", "-I", "/central/bin/msfs-engine.py", "knowledge", "info"]);
  const update = buildInvocation(
    "knowledge_update",
    { idempotencyKey: "k", summary: "s", operations: [{ op: "entry.update" }] },
    runtime,
  );
  assert.deepEqual(update.command, ["/py", "-I", "/central/bin/msfs-engine.py", "knowledge", "submit", "--file", "-"]);
  assert.deepEqual(JSON.parse(update.stdin), {
    proposalVersion: 1,
    kind: "ordinary",
    idempotencyKey: "k",
    summary: "s",
    operations: [{ op: "entry.update" }],
  });
  assert.throws(
    () => buildInvocation("knowledge_update", { kind: "structural", idempotencyKey: "k", summary: "s", operations: [{}] }, runtime),
    /E_PLUGIN_STRUCTURAL_FORBIDDEN/,
  );
  assert.throws(() => buildInvocation("other", {}, runtime), /E_PLUGIN_UNKNOWN_TOOL/);
});

test("Plan is read-only: transform deny, permission hook and pre-engine guard", async () => {
  let transformCallback;
  let hookCallback;
  let plan = { id: "plan", permissions: [{ action: "*", resource: "*", effect: "allow" }] };
  const ctx = {
    agent: {
      async transform(cb) {
        transformCallback = cb;
        cb({ get: (id) => (id === "plan" ? plan : undefined), list: () => [plan] });
      },
    },
    permission: {
      async hook(_name, cb) {
        hookCallback = cb;
      },
    },
  };
  const applied = await applyPlanReadOnly(ctx);
  assert.equal(applied.transformApplied, true);
  void transformCallback;
  assert.deepEqual(plan.permissions.at(-1), { action: "msfs_knowledge_update", resource: "*", effect: "deny" });
  const planEvent = { action: "msfs_knowledge_update", agent: "plan", effect: "allow" };
  await hookCallback(planEvent);
  assert.equal(planEvent.effect, "deny");
  const buildEvent = { action: "msfs_knowledge_update", agent: "build", effect: "allow" };
  await hookCallback(buildEvent);
  assert.equal(buildEvent.effect, "allow");
  const readEvent = { action: "msfs_knowledge_search", agent: "plan", effect: "allow" };
  await hookCallback(readEvent);
  assert.equal(readEvent.effect, "allow");
  assert.equal(isPlanAgent("plan"), true);
  assert.equal(isPlanAgent("Build"), false);

  let assertCalled = false;
  let runnerCalled = false;
  const runtime = { python: "unused", launcherPy: "/missing" };
  await assert.rejects(
    executeTool({
      ctx: { permission: { async assert() { assertCalled = true; } } },
      toolName: "knowledge_update",
      input: { idempotencyKey: "k", summary: "s", operations: [] },
      context: { agent: "plan", sessionID: "s", messageID: "m", id: "i" },
      runtime,
      runner: async () => { runnerCalled = true; return { code: 0, stdout: "{}", stderr: "", timedOut: false, cancelled: false }; },
    }),
    /E_PLAN_READ_ONLY/,
  );
  assert.equal(assertCalled, false);
  assert.equal(runnerCalled, false);
});

test("executeTool enforces permission assert, maps errors and returns engine JSON", async () => {
  const calls = [];
  const runtime = { python: "/py", launcherPy: "/central/bin/msfs-engine.py" };
  const successCtx = {
    permission: {
      async assert(event) { calls.push(event); },
    },
  };
  const output = await executeTool({
    ctx: successCtx,
    toolName: "knowledge_info",
    input: {},
    context: { agent: "build", sessionID: "s1", messageID: "m1", id: "t1" },
    runtime,
    runner: async ({ command }) => {
      assert.equal(command.includes("info"), true);
      return { code: 0, stdout: '{"ok":true,"counts":{"entries":65}}', stderr: "", timedOut: false, cancelled: false };
    },
  });
  assert.equal(JSON.parse(output.content).counts.entries, 65);
  assert.equal(calls[0].action, "msfs_knowledge_info");
  assert.equal(calls[0].agent, "build");

  await assert.rejects(
    executeTool({
      ctx: { permission: { async assert() { throw new Error("Permission denied: msfs_knowledge_get"); } } },
      toolName: "knowledge_get",
      input: { id: "x" },
      context: { agent: "plan" },
      runtime,
      runner: async () => { throw new Error("runner must not run"); },
    }),
    /Permission denied/,
  );
  await assert.rejects(
    executeTool({
      ctx: { permission: { async assert() {} } },
      toolName: "knowledge_get",
      input: { id: "missing" },
      context: { agent: "build" },
      runtime,
      runner: async () => ({
        code: 1,
        stdout: "",
        stderr: '{"ok":false,"error":{"code":"E_KNOWLEDGE_ENTRY_NOT_FOUND","message":"missing"}}',
        timedOut: false,
        cancelled: false,
      }),
    }),
    /E_KNOWLEDGE_ENTRY_NOT_FOUND/,
  );
  await assert.rejects(
    executeTool({
      ctx: { permission: { async assert() {} } },
      toolName: "knowledge_get",
      input: { id: "x" },
      context: { agent: "build" },
      runtime,
      runner: async () => ({ code: null, stdout: "", stderr: "", timedOut: true, cancelled: false }),
    }),
    /E_PLUGIN_TIMEOUT/,
  );
  await assert.rejects(
    executeTool({
      ctx: { permission: { async assert() {} } },
      toolName: "knowledge_get",
      input: { id: "x" },
      context: { agent: "build" },
      runtime,
      runner: async () => ({ code: null, stdout: "", stderr: "", timedOut: false, cancelled: true }),
    }),
    /E_PLUGIN_CANCELLED/,
  );
});

test("knowledge_search result id is the exact knowledge_get input contract", async () => {
  const root = tempDir();
  try {
    const script = path.join(root, "contract_engine.py");
    writeFileSync(
      script,
      [
        "import json, sys",
        "mode = sys.argv[sys.argv.index('knowledge') + 1] if 'knowledge' in sys.argv else ''",
        "if mode == 'search':",
        "    print(json.dumps({'ok': True, 'results': [{'id': 'entry-123', 'title': 'Entry'}]}))",
        "elif mode == 'get':",
        "    entry_id = sys.argv[sys.argv.index('--id') + 1] if '--id' in sys.argv else None",
        "    print(json.dumps({'ok': True, 'entry': {'id': entry_id, 'title': 'Entry'}, 'revision': 1}))",
        "else:",
        "    print('{}')",
      ].join("\n") + "\n",
    );
    const runtime = { python: PY, launcherPy: script };
    const ctx = { permission: { async assert() {} } };
    const context = { agent: "build", sessionID: "s1", messageID: "m1", id: "t1" };
    const search = await executeTool({
      ctx,
      toolName: "knowledge_search",
      input: { query: "Entry", limit: 1 },
      context,
      runtime,
      runner: (args) => runEngineProcess(args),
    });
    const entryId = JSON.parse(search.content).results[0].id;
    assert.equal(entryId, "entry-123");
    const got = await executeTool({
      ctx,
      toolName: "knowledge_get",
      input: { id: entryId },
      context,
      runtime,
      runner: (args) => runEngineProcess(args),
    });
    assert.deepEqual(JSON.parse(got.content).entry, { id: "entry-123", title: "Entry" });
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("real Python bridge: success, stdin, timeout and AbortSignal cancellation", async () => {
  const root = tempDir();
  try {
    const script = path.join(root, "fake_engine.py");
    writeFileSync(
      script,
      [
        "import json, sys, time",
        "mode = sys.argv[sys.argv.index('knowledge') + 1] if 'knowledge' in sys.argv else ''",
        "if mode == 'sleep':",
        "    time.sleep(5)",
        "    print('{}')",
        "elif mode == 'submit':",
        "    data = json.loads(sys.stdin.read())",
        "    print(json.dumps({'ok': True, 'kind': data.get('kind'), 'summary': data.get('summary')}))",
        "else:",
        "    print(json.dumps({'ok': True, 'argv': sys.argv[1:]}))",
      ].join("\n") + "\n",
    );
    const runtime = { python: PY, launcherPy: script };
    const ctx = { permission: { async assert() {} } };
    const submit = await executeTool({
      ctx,
      toolName: "knowledge_update",
      input: { idempotencyKey: "k", summary: "s", operations: [{}] },
      context: { agent: "build" },
      runtime,
      runner: ({ runtime: r, command, stdin, timeoutMs, signal, env }) =>
        runEngineProcess({ runtime: r, command, stdin, timeoutMs, signal, env }),
    });
    assert.deepEqual(JSON.parse(submit.content), { ok: true, kind: "ordinary", summary: "s" });

    const startTimeout = Date.now();
    const timedOut = await runEngineProcess({
      runtime,
      command: [PY, "-I", script, "knowledge", "sleep"],
      timeoutMs: 150,
    });
    assert.equal(timedOut.timedOut, true);
    assert.ok(Date.now() - startTimeout < 2500);

    const controller = new AbortController();
    const startCancel = Date.now();
    const pending = runEngineProcess({
      runtime,
      command: [PY, "-I", script, "knowledge", "sleep"],
      timeoutMs: 10000,
      signal: controller.signal,
    });
    setTimeout(() => controller.abort(), 80);
    const cancelled = await pending;
    assert.equal(cancelled.cancelled, true);
    assert.ok(Date.now() - startCancel < 2500);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
