// PreToolUse hook for Read|Edit|Write|Grep|Bash. In the /work-on orchestrator (the main session of a
// session that ran the work-on command) it applies the shared read guard: a Bash lookup is run through the
// navigation engine (updatedInput, no decision), any other read the guard refuses is denied with the exact call.
// A sub-agent of this plugin inside such a session gets the Bash rewrite, and a source-code refusal only when it is
// one of the navigation trial's agents (shared/claude/nav-trial.ts). Otherwise in a subagent it applies only the unit test
// author's read and edit boundary, the integration test author's seal and both authors' nav limit (code_outline,
// code_item in contract mode only) (shared/blind-read.ts). Denies with the
// documented PreToolUse JSON. Fails open.
import { BLIND_AGENT, INTEGRATION_AGENT, blindRead, isNavTool, navBodyGuard, sealedGrep, sealedRead } from "../blind-read"
import { configLoader, type Config } from "../config"
import { onContractSurface, loadProfile } from "../profile"
import { navTrial, profileMode, trialAgent } from "./nav-trial"
import { DEFAULT_NAV, bigGuardOn, navRewrite, phaseFileOf, phaseRereadReason, readGuard, readWindowReason, windowReason, type NavPolicy, type ReadGuardCall } from "../read-guard"
import { agentTypeOf, configPath, isOrchestrator, loadState, log, pipelineRoot, readInput, runHook, saveState, type HookInput } from "./common"

const deny = (reason: string) => ({
  hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason },
})

await runHook(async () => {
  const input = await readInput()
  if (!input || !input.tool_name || !input.session_id) return undefined
  if (input.agent_id) {
    const agent = agentTypeOf(input)
    const ti = input.tool_input ?? {}
    const cwd = input.cwd ?? process.cwd()
    if ((agent === BLIND_AGENT || agent === INTEGRATION_AGENT) && isNavTool(input.tool_name)) {
      // The contract-lookup tools: code_outline and code_item in contract mode only, never a body.
      const reason = navBodyGuard(input.tool_name, ti)
      if (!reason) return undefined
      log("refused", input.session_id, `${agent} ${input.agent_id} ${input.tool_name}: ${reason}`)
      return deny(`nav bodies: ${reason}`)
    }
    if (agent === BLIND_AGENT && (input.tool_name === "Read" || input.tool_name === "Edit")) {
      // Edit (the in-place change of an existing test file, #392) stays inside the same boundary as Read.
      const reason = blindRead(String(ti.file_path ?? ""), cwd)
      if (!reason) return undefined
      log("refused", input.session_id, `${BLIND_AGENT} ${input.agent_id} ${input.tool_name}: ${reason}`)
      return deny(`blind ${input.tool_name.toLowerCase()}: ${reason}`)
    }
    if (agent === INTEGRATION_AGENT) {
      const reason =
        input.tool_name === "Read" || input.tool_name === "Edit" || input.tool_name === "Write"
          ? sealedRead(String(ti.file_path ?? ""), cwd)
          : input.tool_name === "Grep"
            ? sealedGrep(ti.path === undefined ? undefined : String(ti.path), ti.output_mode, cwd)
            : undefined
      if (!reason) return undefined
      log("refused", input.session_id, `${INTEGRATION_AGENT} ${input.agent_id} ${input.tool_name}: ${reason}`)
      return deny(`sealed: ${reason}`)
    }
    if (input.tool_name === "Read" || input.tool_name === "Grep") {
      // The navigation trial (shared/claude/nav-trial.ts): the orchestrator's refusals for the read-only agents of the config.
      const cfg = configLoader(configPath())()
      if (trialAgent(agent, cfg) && inOrchestratorSession(input, agent)) {
        const reason = navTrial({ session: input.session_id, agentId: input.agent_id, agentType: agent, tool: input.tool_name, toolInput: ti, cwd }, cfg, navPolicy(cwd), () => profileMode(cwd), pipelineRoot())
        if (reason) return deny(`context-guard: ${reason}`)
      }
    }
    return input.tool_name === "Bash" && inOrchestratorSession(input, agent) ? rewrite(input, cwd, configLoader(configPath())(), true) : undefined
  }
  const toolInput = input.tool_input ?? {}
  let call: ReadGuardCall
  if (input.tool_name === "Read") {
    call = {
      kind: "read",
      path: String(toolInput.file_path ?? ""),
      offset: toolInput.offset,
      limit: toolInput.limit,
    }
  } else if (input.tool_name === "Bash") call = { kind: "bash", command: String(toolInput.command ?? "") }
  else if (input.tool_name === "Grep")
    call = {
      kind: "grep",
      path: typeof toolInput.path === "string" ? toolInput.path : undefined,
      outputMode: typeof toolInput.output_mode === "string" ? toolInput.output_mode : undefined,
      glob: typeof toolInput.glob === "string" ? toolInput.glob : undefined,
      type: typeof toolInput.type === "string" ? toolInput.type : undefined,
    }
  else return undefined
  if (!isOrchestrator(input)) return undefined
  const cfg = configLoader(configPath())()
  const cwd = input.cwd ?? process.cwd()
  const nav = navPolicy(cwd)
  if (call.kind === "bash") {
    const served = rewrite(input, cwd, cfg, false)
    if (served) return served
  }
  let reason = readGuard(call, cwd, cfg, pipelineRoot(), undefined, nav)
  if (!reason && call.kind === "read" && bigGuardOn()) reason = statefulRead(input.session_id, call, cwd, nav, cfg)
  if (!reason) return undefined
  log("refused", input.session_id, `work-on ${input.tool_name}: ${reason}`)
  return deny(`context-guard: ${reason}`)
})

// A sub-agent of this plugin inside a /work-on, /stub or /plan session: the agent's type is the plugin's and the
// session's own state says it is an orchestrator (or the runner set ASD_RUN_KEY). Anything less certain is no.
function inOrchestratorSession(input: HookInput, agent: string | undefined): boolean {
  if (!agent?.startsWith("agentic-software-development:") || !input.session_id) return false
  return Boolean(process.env.ASD_RUN_KEY) || loadState(input.session_id).orchestrator === true
}

// The Bash lookup run through the navigation engine: the call's own input with the changed command, no permission
// decision (the permission rules judge the changed command). With `forSubAgent` the guard's other refusals are not
// in play, so the rest of the command is not checked against them.
function rewrite(input: HookInput, cwd: string, cfg: Config, forSubAgent: boolean) {
  const command = String(input.tool_input?.command ?? "")
  const served = navRewrite(command, cwd, cfg, pipelineRoot(), navPolicy(cwd), !forSubAgent)
  if (!served) return undefined
  log("served", input.session_id ?? "", `${forSubAgent ? "sub-agent " : ""}Bash lookup through the navigation engine: ${command}`)
  return { hookSpecificOutput: { hookEventName: "PreToolUse", updatedInput: { ...input.tool_input, command: served } } }
}

// nav.enforce and languages of the repository profile, read only when a source-file refusal is about to fire. A
// profile that does not load keeps the default guard (the session-start hook reports the error).
function navPolicy(cwd: string): () => NavPolicy {
  return () => {
    const r = loadProfile(cwd)
    if (!("profile" in r)) return DEFAULT_NAV
    const langs = r.profile.languages
    return { enforce: r.profile.nav.enforce, contract: r.profile.nav.contract, typescript: Array.isArray(langs) && langs.includes("typescript"), onSurface: (f) => onContractSurface(f) }
  }
}

// The refusals that need memory: a 4th window on one file, a second whole read of a phase file.
// Counts live in the session state and are reset by a compaction (session-start.ts); a refused
// call repeated verbatim goes through, so a file the nav tools cannot parse is never stuck.
function statefulRead(session: string, call: Extract<ReadGuardCall, { kind: "read" }>, cwd: string, nav: () => NavPolicy, cfg: Config): string | undefined {
  const file = call.path
  if (!file) return undefined
  const state = loadState(session)
  const key = `${file}:${call.offset ?? ""}:${call.limit ?? ""}`
  if (state.lastRefused === key) {
    saveState(session, { ...state, lastRefused: undefined })
    return undefined
  }
  const refuse = (why: string) => {
    saveState(session, { ...state, lastRefused: key })
    return why
  }
  const windowed = call.limit !== undefined || (call.offset !== undefined && call.offset > 1)
  if (windowed) {
    const prior = state.windows?.[file] ?? 0
    const why = readWindowReason(file, call.offset, call.limit, prior, cfg, nav, cwd) ?? windowReason(file, call.limit, prior, nav, cwd)
    if (why) return refuse(why)
    saveState(session, { ...state, windows: { ...state.windows, [file]: prior + 1 } })
    return undefined
  }
  const phase = phaseFileOf(file)
  if (phase) {
    const read = state.phaseReads ?? []
    if (read.includes(phase)) return refuse(phaseRereadReason(phase))
    saveState(session, { ...state, phaseReads: [...read, phase] })
  }
  return undefined
}
