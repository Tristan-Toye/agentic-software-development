// SessionStart hook (startup, resume, clear, compact): puts the repository profile in front of the
// session, so a manual session and a runner session in the same repository start from the same
// switches. Only for the main session (a sub-agent gets its standards through its payload), and only
// when the repository has a profile file: without one the defaults apply and nothing is said.
// A profile that does not load is said too, loudly, because a silent fallback to the defaults would
// run the steps the profile turned off. Fails open.
import { profileSummary } from "../profile"
import { log, readInput, runHook } from "./common"

await runHook(async () => {
  const input = await readInput()
  if (!input || input.agent_id) return undefined
  const root = process.env.CLAUDE_PROJECT_DIR || input.cwd || process.cwd()
  const { text, error } = profileSummary(root)
  let context = text
  if (error)
    context =
      "## Repository profile — DOES NOT LOAD\n\n" +
      `${error}\n\n` +
      "Do not start /plan, /work-on, /stub or /fix-deferred until the profile is fixed: the defaults would run steps " +
      "this repository turned off. Show the user this error. `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/repo_profile.py check` " +
      "lists every problem.\n"
  if (!context.trim()) return undefined
  log("profile", input.session_id ?? "-", error ? `error: ${error}` : `${context.length} chars`)
  return { hookSpecificOutput: { hookEventName: "SessionStart", additionalContext: context } }
})
