import { Plugin } from "@opencode/plugin"
import { appendFileSync } from "node:fs"

function log(obj: unknown) {
  const p = process.env.CP0305_PROBE_LOG
  if (p) appendFileSync(p, JSON.stringify(obj) + "\n")
}

export default Plugin.define({
  id: "cp0305-probe",
  async setup(ctx) {
    await ctx.tool.transform((editor) => {
      editor.add({
        name: "auth_context_probe",
        description: "CP03.05 synthetic probe returning runtime context and session metadata keys for authorization research.",
        input: {
          type: "object",
          properties: { claimedAgent: { type: "string" }, claimedParent: { type: "string" }, probeLabel: { type: "string" } },
          additionalProperties: true,
        },
        async execute(input, context) {
          let session: any = null
          try { session = await ctx.session.get({ sessionID: context.sessionID }) } catch (e: any) { session = { error: String(e) } }
          let parent: any = null
          const parentID = session?.parentID ?? session?.parent_id ?? null
          if (parentID) { try { parent = await ctx.session.get({ sessionID: parentID }) } catch (e: any) { parent = { error: String(e) } } }
          const pick = (s: any) => s && !s.error ? {
            keys: Object.keys(s),
            id: s.id ?? null,
            parentID: s.parentID ?? s.parent_id ?? null,
            agent: s.agent ?? s.agentID ?? null,
            mode: s.mode ?? null,
            model: s.model ?? null,
            title: s.title ? String(s.title).slice(0, 80) : null,
          } : s
          const result = {
            runtimeContext: {
              keys: Object.keys(context),
              sessionID: context.sessionID,
              agent: context.agent,
              messageID: context.messageID,
              toolID: context.id,
            },
            modelInput: input,
            currentSession: pick(session),
            parentSession: pick(parent),
          }
          log(result)
          return { content: JSON.stringify(result) }
        },
      })
    })
  },
})
