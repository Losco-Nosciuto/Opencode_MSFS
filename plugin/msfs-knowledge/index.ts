import { Plugin } from "@opencode/plugin"
import {
  TOOL_SPECS,
  applyPlanReadOnly,
  executeTool,
  resolveActivation,
  resolveRuntime,
} from "./runtime.mjs"

export default Plugin.define({
  id: "msfs-knowledge",
  async setup(ctx: any) {
    const activation = resolveActivation(ctx.location)
    if (!activation.active) return

    let runtime: any
    try {
      runtime = resolveRuntime(import.meta.url, process.env)
    } catch {
      // Fail closed: an activated project with a broken install exposes no tools
      // and never destabilizes the OpenCode server.
      return
    }

    try {
      await applyPlanReadOnly(ctx)
    } catch {
      // The execute-time Plan guard and permission assert remain fail-closed.
    }

    await ctx.tool.transform((editor: any) => {
      editor.namespace({
        name: "msfs",
        description: "MSFS 2024 shared knowledge cache tools",
      })
      for (const spec of TOOL_SPECS) {
        editor.add({
          name: spec.name,
          description: spec.description,
          input: spec.input,
          options: { permission: spec.action },
          async execute(input: any, context: any) {
            return await executeTool({
              ctx,
              toolName: spec.name,
              input,
              context,
              runtime,
              timeoutMs: 30000,
              env: process.env,
            })
          },
        })
      }
    })
  },
})
