import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { appendFileSync } from "node:fs"

function callEngine(tool: string, args: unknown, context: unknown) {
  const script = process.env.CP0304_ENGINE
  if (!script) throw new Error("CP0304_ENGINE is required for the synthetic sandbox engine")
  const child = spawnSync("python3", [script, tool], {
    input: JSON.stringify({ arguments: args, context }),
    encoding: "utf8",
    env: { ...process.env },
  })
  const out = (child.stdout || "").trim()
  if (child.error) throw new Error(`sandbox engine spawn failed: ${child.error.message}`)
  if (child.status !== 0) throw new Error(out || `sandbox engine exited ${child.status}`)
  return out
}

export default Plugin.define({
  id: "cp0304-cache",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event: any) => {
      try {
        const hookLog = process.env.CP0304_HOOK_LOG
        if (!hookLog) return
        const tool = event?.tool || event?.name || event?.input?.tool || "unknown"
        appendFileSync(hookLog, JSON.stringify({ hook: "execute.before", tool, sessionID: event?.sessionID, agent: event?.agent, messageID: event?.messageID }) + "\n")
      } catch {}
    })
    await ctx.tool.transform((editor) => {
      editor.namespace({ name: "cp0304", description: "Synthetic sandbox tools" })
      const ns = { name: "cp0304", description: "Synthetic sandbox cache tools for CP03.04 feasibility tests only" }

      editor.add({
        name: "cache_lookup",
        description: "Synthetic read-only lookup tool (sandbox). Returns a concise JSON receipt from the Python stub engine.",
        input: {
          type: "object",
          properties: { query: { type: "string", minLength: 1 } },
          required: ["query"],
          additionalProperties: false,
        },
        async execute(input, context) {
          await ctx.permission.assert({
            sessionID: context.sessionID,
            agent: context.agent,
            source: { type: "tool", messageID: context.messageID, id: context.id },
            action: "cp0304_lookup",
            resources: ["*"],
          })
          return { content: callEngine("cache_lookup", input, { sessionID: context.sessionID, agent: context.agent, messageID: context.messageID, id: context.id }) }
        },
      })

      editor.add({
        name: "cache_apply_ordinary",
        description: "Synthetic ordinary change-set application tool (sandbox, non-destructive). Returns a concise JSON receipt.",
        input: {
          type: "object",
          properties: {
            changeSetId: { type: "string", minLength: 1 },
            summary: { type: "string" },
          },
          required: ["changeSetId"],
          additionalProperties: false,
        },
        async execute(input, context) {
          await ctx.permission.assert({
            sessionID: context.sessionID,
            agent: context.agent,
            source: { type: "tool", messageID: context.messageID, id: context.id },
            action: "cp0304_apply_ordinary",
            resources: ["*"],
          })
          return { content: callEngine("cache_apply_ordinary", input, { sessionID: context.sessionID, agent: context.agent, messageID: context.messageID, id: context.id }) }
        },
      })

      editor.add({
        name: "cache_apply_structural",
        description: "Synthetic structural change-set application tool (sandbox, non-destructive); requires approvalRef and the structural permission action.",
        input: {
          type: "object",
          properties: {
            approvalRef: { type: "string", minLength: 1 },
            operation: { type: "string" },
          },
          required: ["approvalRef", "operation"],
          additionalProperties: false,
        },
        async execute(input, context) {
          await ctx.permission.assert({
            sessionID: context.sessionID,
            agent: context.agent,
            source: { type: "tool", messageID: context.messageID, id: context.id },
            action: "cp0304_apply_structural",
            resources: ["*"],
          })
          return { content: callEngine("cache_apply_structural", input, { sessionID: context.sessionID, agent: context.agent, messageID: context.messageID, id: context.id }) }
        },
      })
    })
  },
})
