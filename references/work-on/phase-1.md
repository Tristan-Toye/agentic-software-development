<!-- /work-on, Phase 1. Read at the start of this phase; the rules that hold
     in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Problem -->

## Phase 1 — The ticket: one ticket, lightly

The repository profile names the ticket system (`tracker.kind`,
`references/formats/repo-profile.md`). The dossier keeps the key in
`ticket:`. A dossier written before the rename has `jira:`; read it the same
way, and write `ticket:` from now on.

### `tracker.kind: jira` (the default)

Use the Atlassian Rovo tools. Get the `cloudId` once with
`getAccessibleAtlassianResources`.

- `ticket` set in the front matter → `getJiraIssue` to check it, and show its
  status.
- Not set → `searchJiraIssuesUsingJql` for the title, and link a match on the
  user's confirmation. No match → propose one issue (type, summary, description
  from `## Problem`) and create it **only on an explicit yes**. Write the key to
  the front matter.

### `tracker.kind: linear`

Use `scripts/tracker.py`. It reads the token itself; never read, print or
pass the token yourself.

- `ticket` set → `python3 ${PLUGIN_ROOT}/scripts/tracker.py get --root <X>
  --ticket <KEY>`, and show its state. Exit 1 → show the message and stop:
  a key that does not resolve is a wrong key, never a reason to build without
  one.
- Not set → write the issue text (a title, and a description from
  `## Problem`) to a file, and ask the owner whether to create it, with the
  question below. Without `require_issue`, add the option `C|No ticket|the
  build records ticket: null`.
  On a yes: `python3 ${PLUGIN_ROOT}/scripts/tracker.py create --root <X>
  --title "<title>" --body-file <file>`. It prints `{"key", "url"}`; write
  the key to the front matter. `tracker.py create` asks nothing itself, so
  never run it before the yes.

### `tracker.via: mcp` (Linear through its MCP tools)

The same steps, with the Linear MCP tools of the session instead of
`tracker.py`, which exits 3 under this setting and names the call:
`get` → `mcp__linear-server__get_issue` (id `<KEY>`); `create` →
`mcp__linear-server__save_issue` (team `tracker.team`, title, the description),
still only after the owner's yes. A key that does not resolve stops the build,
as above. No token is read.

### `tracker.kind: none`

Record `ticket: null` and log
`Phase 1: skipped — disabled by repo profile (tracker.kind)`.

### `tracker.require_issue: true`

A build does not start without a ticket. When the dossier has no ticket and
the user has not given one, stop at this phase and ask through the owner
question (`references/owner-questions.md`):

```bash
python3 ${PLUGIN_ROOT}/scripts/ask_owner.py ask --root <R> --dossier <ID> --kind product \
  --question "This build needs a ticket. Create '<title>' in <team>?" \
  --option "A|Create it|tracker.py create makes the issue; the build goes on" \
  --option "B|I give the key|the build waits for your key" \
  --recommend A --blocks "Phase 1: every build in this repository has a ticket"
```

Creating a ticket is outside the standing authority, so this is a question
even when the answer looks sure. (A comment on, or a file attached to, the
build's own ticket is inside it: `references/owner-questions.md`.) Answer A runs `tracker.py create` as above. A
key from the owner is checked with `tracker.py get`. A `ticket: null` is not allowed here: `null` means no
ticket, and the profile says every build has one.

One ticket. No subtask, no per-phase transition, no time comment — Tempo holds
the time. You comment on the ticket exactly one time, when the PR opens.

**Proofs.** When the repository profile turns `features.proofs` on, decide now
whether the proof phase applies: `ref_section` with `phase-proofs` and the
heading "Phase 1 — does the proof phase apply". It logs `PROOFS-PLAN:`, which
tells Phase 2 whether to capture the base.
