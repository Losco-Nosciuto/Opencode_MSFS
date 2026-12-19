import { Plugin } from "@opencode/plugin"
import {
  executeTool,
  handleHookEvent,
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

    await ctx.tool.hook("execute.before", (event: any) => {
      // Hook telemetry is fire-and-forget and ignores plugin tools already
      // accounted atomically by executeTool, plus outer Code Mode execute.
      void handleHookEvent({ manifest, engineRoot, python, env: runtimeEnv, event }).catch(() => {})
    })

    await ctx.tool.transform((editor: any) => {
      editor.namespace({ name: "msfs", description: "MSFS cache, research and registry deterministic tools" })
      for (const registeredSpec of manifest.tools) {
        const spec = toolSpecByName(manifest, registeredSpec.name) || registeredSpec
        editor.add({
          name: spec.name,
          description: spec.description,
          input: spec.inputSchema,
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
