import { Plugin } from "@opencode/plugin"
import {
  applyRuntimeExposureTightening,
  createExposureGuard,
  createFilesystemGuard,
  executeTool,
  handleHookEvent,
  loadConfiguredRoots,
  loadInstalledRuntime,
  loadManifest,
  toolSpecByName,
} from "./runtime.mjs"

export default Plugin.define({
  id: "msfs-cache",
  async setup(ctx: any) {
    const installed = loadInstalledRuntime(import.meta.url, process.env)
    const engineRoot = installed.engineRoot
    const python = installed.python
    const runtimeEnv = {
      ...process.env,
      MSFS_ENGINE_ROOT: engineRoot,
      MSFS_ENGINE_PYTHON: python,
    }
    if (installed.configPath) runtimeEnv.MSFS_ENGINE_CONFIG = installed.configPath
    const manifest = await loadManifest({ engineRoot, python, env: runtimeEnv })
    // Tighten scoped product-agent permissions through the runtime transform
    // before any tool snapshot or Code Mode catalog is built. Fail closed when
    // the supported transform API/shape is unavailable.
    await applyRuntimeExposureTightening(ctx, manifest)
    let configuredRoots: any = null
    try {
      configuredRoots = await loadConfiguredRoots({ engineRoot, python, env: runtimeEnv })
    } catch {
      // Fail closed for configured-root roles; workspace-only roles do not
      // depend on configured roots.
      configuredRoots = null
    }
    const filesystemGuard = createFilesystemGuard({
      ctx,
      manifest,
      engineRoot,
      configuredRoots,
    })

    // Reconcile durable exact read grants left by a previous process before
    // this process exposes any tools. Failures remain tracked by the guard and
    // are retried before subsequent filesystem calls and lifecycle events.
    await filesystemGuard.reconcileAll({ releaseAll: true })

    const runtimeEventTypes = [
      "location.shutdown",
      "session.tool.success",
      "session.tool.failed",
      "session.step.ended",
      "session.step.failed",
      "session.idle",
      "session.moved",
      "session.archived",
      "session.agent.selected",
      "session.deleted",
      "session.execution.failed",
      "session.execution.interrupted",
      "session.execution.succeeded",
    ]
    try {
      const subscription = ctx.event.subscribe({ types: runtimeEventTypes })
      void (async () => {
        try {
          for await (const event of subscription) {
            await filesystemGuard.onRuntimeEvent(event)
          }
        } catch {
          // Subsequent hooks, TTL expiry and restart reconciliation still
          // recover any pending exact grants if the event stream fails.
        }
      })()
    } catch {
      // Keep the guard active with TTL and restart reconciliation if event
      // subscription is unavailable.
    }

    await ctx.permission.hook("evaluate", (event: any) =>
      filesystemGuard.onPermissionEvaluate(event),
    )

    await ctx.tool.hook("execute.before", (event: any) => {
      // Hook telemetry is fire-and-forget and ignores plugin tools already
      // accounted atomically by executeTool, plus outer Code Mode execute.
      void handleHookEvent({ manifest, engineRoot, python, env: runtimeEnv, event }).catch(() => {})
    })
    const exposureGuard = createExposureGuard({ manifest })
    await ctx.tool.hook("execute.before", (event: any) => exposureGuard.before(event))
    await ctx.tool.hook("execute.before", (event: any) => filesystemGuard.before(event))
    await ctx.tool.hook("execute.after", (event: any) => filesystemGuard.after(event))

    await ctx.tool.transform((editor: any) => {
      editor.namespace({ name: "msfs", description: "MSFS cache, research and registry deterministic tools" })
      for (const registeredSpec of manifest.tools) {
        const spec = toolSpecByName(manifest, registeredSpec.name) || registeredSpec
        editor.add({
          name: spec.name,
          description: spec.description,
          input: spec.inputSchema,
          options: { permission: spec.action },
          async execute(input: any, context: any) {
            return await executeTool({
              ctx,
              manifest,
              spec,
              input,
              context,
              engineRoot,
              python,
              env: runtimeEnv,
            })
          },
        })
      }
    })
  },
})
