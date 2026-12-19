import { Plugin } from "@opencode/plugin"
import { spawnSync } from "node:child_process"
import { appendFileSync } from "node:fs"

type ChainItem = { id: string; agent: string; parentID: string | null }
function log(obj: unknown) { const p=process.env.CP0305_GUARD_LOG; if (p) appendFileSync(p, JSON.stringify(obj)+"\n") }

async function runtimeChain(ctx: any, sessionID: string): Promise<ChainItem[]> {
  const out: ChainItem[] = []
  let sid: string | null = sessionID
  for (let i=0; i<8 && sid; i++) {
    try { const s: any = await ctx.session.get({sessionID: sid}); out.push({id:s.id,agent:s.agent,parentID:s.parentID ?? null}); sid=s.parentID ?? null; }
    catch { break }
  }
  return out
}
function callEngine(mode: string, operation: unknown, approvalId?: string) {
  const script = process.env.CP0305_AUTHORITY_ENGINE
  if (!script) throw new Error("CP0305_AUTHORITY_ENGINE is required")
  const child = spawnSync("python3", [script, "apply"], {
    input: JSON.stringify({mode, operation, approvalId, runtimeKey: process.env.CP0305_RUNTIME_KEY}),
    encoding: "utf8",
  })
  const out=(child.stdout||"").trim()
  if (child.error) throw new Error("authority engine spawn failed: "+child.error.message)
  return {status: child.status, out}
}
export default Plugin.define({
  id: "cp0305-guard",
  async setup(ctx) {
    await ctx.tool.transform((editor) => {
      editor.add({
        name: "guard_cache_lookup",
        description: "Synthetic read-only cache lookup (CP03.05 sandbox).",
        input: {type:"object",properties:{query:{type:"string",minLength:1}},required:["query"],additionalProperties:false},
        async execute(input:any, context:any) {
          await ctx.permission.assert({sessionID:context.sessionID,agent:context.agent,source:{type:"tool",messageID:context.messageID,id:context.id},action:"msfs_cache_lookup",resources:["*"]})
          const chain=await runtimeChain(ctx, context.sessionID)
          const allowed={"msfs-orchestrator":true,"msfs-cache-updater":true,"msfs-cache-writer":true,"msfs-research":true,"plan-msfs":true,"MSFS-Source-Scout":true}
          if (!allowed[context.agent] || chain.some(x=>x.agent==="triage-dump")) {
            log({tool:"guard_cache_lookup",denied:true,agent:context.agent,chain:chain.map(x=>x.agent)})
            return {content: JSON.stringify({ok:false,code:"E_CALLER_ROLE",agent:context.agent})}
          }
          log({tool:"guard_cache_lookup",denied:false,agent:context.agent,sessionID:context.sessionID,chain:chain.map(x=>x.agent)})
          return {content: JSON.stringify({ok:true,receiptId:"lookup_sandbox",query:input.query,readOnly:true})}
        },
      })
      editor.add({
        name: "guard_cache_apply_ordinary",
        description: "Synthetic ordinary change application (CP03.05 sandbox); only authorized Writer under Updater under Orchestrator.",
        input: {type:"object",properties:{target:{type:"string",minLength:1},change:{type:"string",minLength:1}},required:["target","change"],additionalProperties:false},
        async execute(input:any, context:any) {
          await ctx.permission.assert({sessionID:context.sessionID,agent:context.agent,source:{type:"tool",messageID:context.messageID,id:context.id},action:"msfs_cache_apply_ordinary",resources:["*"]})
          const chain=await runtimeChain(ctx, context.sessionID); const agents=chain.map(x=>x.agent)
          const ok=agents[0]==="msfs-cache-writer" && agents[1]==="msfs-cache-updater" && agents[2]==="msfs-orchestrator" && chain[2]?.parentID===null
          log({tool:"guard_cache_apply_ordinary",agent:context.agent,chain:agents,guardOk:ok,input})
          if (!ok) return {content: JSON.stringify({ok:false,code:"E_CALLER_CHAIN",agent:context.agent,chain:agents})}
          const r=callEngine("ordinary", input)
          return {content: r.out}
        },
      })
      editor.add({
        name: "guard_cache_apply_structural",
        description: "Synthetic structural change application (CP03.05 sandbox); requires authorized Updater under Orchestrator and exact signed human approval.",
        input: {type:"object",properties:{target:{type:"string",minLength:1},change:{type:"string",minLength:1},approvalId:{type:"string"}},required:["target","change"],additionalProperties:false},
        async execute(input:any, context:any) {
          await ctx.permission.assert({sessionID:context.sessionID,agent:context.agent,source:{type:"tool",messageID:context.messageID,id:context.id},action:"msfs_cache_apply_structural",resources:["*"]})
          const chain=await runtimeChain(ctx, context.sessionID); const agents=chain.map(x=>x.agent)
          const ok=agents[0]==="msfs-cache-updater" && agents[1]==="msfs-orchestrator" && chain[1]?.parentID===null
          log({tool:"guard_cache_apply_structural",agent:context.agent,chain:agents,guardOk:ok,approvalId:input.approvalId||null})
          if (!ok) return {content: JSON.stringify({ok:false,code:"E_CALLER_CHAIN",agent:context.agent,chain:agents})}
          const {out}=callEngine("structural", {target:input.target,change:input.change}, input.approvalId)
          return {content: out}
        },
      })
    })
  },
})
