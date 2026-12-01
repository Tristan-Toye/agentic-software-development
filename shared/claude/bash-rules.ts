// PreToolUse hook for Bash: the `bash:` permission map of a sub-agent's card (sub-agents/<agent>.md), enforced
// (rules: shared/bash-rules.ts). Applies only in a subagent (the hook input carries agent_id) named in `bash_rules_agents` of shared/context-guard.yaml, whose card has a `bash:`
// map; the main session, the orchestrator, agents without a map and unknown agents are never touched. The card is read
// at call time: it is the only copy of the rules. A card with a `bash:` map this hook cannot read refuses every Bash
// call (fails closed); any other error fails open. ASD_BASH_RULES=0 turns it off. Denies with the PreToolUse JSON.
import { existsSync, readFileSync } from "node:fs"
import { join } from "node:path"
import { bashRulesOn, malformedMessage, parseBashRules, refusalMessage, refused } from "../bash-rules"
import { configLoader } from "../config"
import { shortAgent } from "../no-poll"
import { agentTypeOf, configPath, log, pipelineRoot, readInput, runHook } from "./common"

const deny = (reason: string) => ({ hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason } })

await runHook(async () => {
  if (!bashRulesOn()) return undefined
  const input = await readInput()
  if (!input?.tool_name || input.tool_name !== "Bash" || !input.agent_id) return undefined
  const agent = shortAgent(agentTypeOf(input))
  if (!/^[a-z0-9][a-z0-9-]*$/.test(agent) || !configLoader(configPath())().bash_rules_agents.includes(agent)) return undefined
  const file = join(pipelineRoot(), "sub-agents", `${agent}.md`)
  if (!existsSync(file)) return undefined
  const card = readFileSync(file, "utf8")
  if (!card.includes("bash:")) return undefined
  const parsed = parseBashRules(card)
  if (parsed.kind === "none") return undefined
  if (parsed.kind === "malformed") {
    log("refused", input.session_id ?? "-", `bash-rules ${agent} ${input.agent_id}: unreadable bash map: ${parsed.why}`)
    return deny(malformedMessage(agent, parsed.why))
  }
  const r = refused(parsed.rules, String(input.tool_input?.command ?? ""))
  if (!r) return undefined
  log("refused", input.session_id ?? "-", `bash-rules ${agent} ${input.agent_id}: ${r.pattern} <- ${r.command.slice(0, 120)}`)
  return deny(refusalMessage(agent, r, parsed.rules))
})
