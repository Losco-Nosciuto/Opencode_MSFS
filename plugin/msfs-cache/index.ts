import { Plugin } from "@opencode/plugin"
import {
  executeTool,
  handleHookEvent,
  loadManifest,
  resolveEngineRoot,
  resolvePython,
  toolSpecByName,
} from "./runtime.mjs"

export default Plugin.define({
  id: "msfs-cache",
  async setup(ctx: any) {
    const engineRoot = resolveEngineRoot(import.meta.url, process.env)
    const python = resolvePython(process.env)
    const runtimeEnv = { ...process.env }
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
