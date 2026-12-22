import { Plugin } from "@opencode/plugin"
import { MsfsRpc } from "./rpc.ts"
import {
  TOOL_SPECS,
  applyPlanReadOnly,
  applyProjectAction,
  assertProjectActive,
  executeTool,
  inspectProjectStatus,
  previewProjectAction,
  resolveActivation,
  resolveRuntime,
  runEngineProcess,
} from "./runtime.mjs"

function projectDirectory(location: any) {
  const candidate = location?.project?.directory ?? location?.directory
  return typeof candidate === "string" && candidate.trim() ? candidate : null
}

export default Plugin.define({
  id: "msfs-knowledge",
  async setup(ctx: any) {
    const pluginUrl = import.meta.url
    const directory = projectDirectory(ctx.location)
    const registration = { toolsRegistered: false }

    const resolveInstalledRuntime = () => {
      try {
        return resolveRuntime(pluginUrl, process.env)
      } catch {
        return null
      }
    }

    // The RPC control plane is available even in inactive projects so Desktop
    // can show the real state and offer activation. It never registers tools.
    try {
      if (ctx?.rpc && typeof ctx.rpc.register === "function") {
        await ctx.rpc.register(MsfsRpc, {
          status: async (_input: any, context: any) =>
            await inspectProjectStatus({
              runtime: resolveInstalledRuntime(),
              directory,
              toolsRegistered: registration.toolsRegistered,
              runner: runEngineProcess,
              env: process.env,
              signal: context?.signal,
            }),
          preview: async (input: any, context: any) =>
            await previewProjectAction({
              runtime: resolveInstalledRuntime(),
              directory,
              action: input?.action,
              runner: runEngineProcess,
              env: process.env,
              signal: context?.signal,
            }),
          apply: async (input: any, context: any) =>
            await applyProjectAction({
              runtime: resolveInstalledRuntime(),
              directory,
              action: input?.action,
              precondition: input?.precondition,
              toolsRegistered: registration.toolsRegistered,
              runner: runEngineProcess,
              env: process.env,
              signal: context?.signal,
            }),
        })
      }
    } catch {
      // The GUI is accessory: RPC registration failures never affect tools.
    }

    const activation = resolveActivation(ctx.location)
    if (!activation.active) return

    let runtime: any
    try {
      runtime = resolveRuntime(pluginUrl, process.env)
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
              activationGuard: async () =>
                await assertProjectActive({
                  runtime,
                  directory,
                  runner: runEngineProcess,
                  env: process.env,
                  signal: context?.signal,
                }),
            })
          },
        })
      }
    })
    registration.toolsRegistered = true
  },
})
