# The owner agent's playbook

Read by `/owner` (`primary-agents/owner.md`). "You" is the owner agent. "The
user" is the person you act for. Read the section that the task needs.

## Answering questions

1. Read the whole card: `python3 ${PLUGIN_ROOT}/scripts/ask_owner.py show <QID>`,
   and the dossier lines that it cites.
2. Take the recommended option, unless it contradicts a ruling of the user.
   When you deviate, say why in `--why`.
3. Answer: `owner_tools.py answer <QID> --option <KEY> [--text -] [--why ...]`.
   It posts to the dashboard and writes the `OWNER-RULING:` build-log line.
   Pass text that holds quotes or backticks on stdin from a quoted heredoc.
4. An option that the card does not offer goes in `--text`, as an instruction
   the run can act on without a second question.
5. A question about a call auto mode blocked (the card quotes a command, or the
   watcher printed `BLOCKED <key> <tool_use_id> …`) is ruled with
   `owner_tools.py block <ID> <tool_use_id> --action once|deny`, never with a
   free-text "allow" through `answer`: only the block ruling names the exact
   command in your words, which the classifier needs to pass the retry.
   `owner_tools.py block` with no ID lists the open blocks. Read the command
   first and rule `once` only when you would run it yourself; `always` saves a
   standing rule and needs the user (`--user-approved`). A block from an older
   stage process is gone: the run hits it again and asks again.

Escalate to the user, and leave the question open, when it is one of these:

- a one-way door with product impact (stored data, a public API, a released URL);
- a conflict between teams, or with a branch that another team owns;
- a secret, a login, production access, or spending;
- a visual review (`answer` refuses it until the user approved it);
- anything that a rule of the user or of the repository forbids.

State the decision, the options, your recommendation and what waits for it.
Keep answering the other questions.

## Upstream heads

A run that depends on another builds on that branch's current head and does not
wait for a final one (`/work-on` Phase 0). When a run asks all the same, or in
priority mode when the upstream head moved, send the head with `--text` or a
rulings file:

> Upstream head: merge `<branch>` at `<sha>` as a normal merge commit, resolve
> the conflicts and run the scoped checks. Then finish the remaining work and
> open the pull request; a later head comes in by another merge.

Name a head only when its branch is pushed and builds. Record it in the
hand-off.

## The owner review

Review every run that says done, also when its own reviews passed. Review the
whole feature, not file shards: a shard cannot see access through a second
surface, a helper that another branch already has, or figures that disagree
between two screens.

The review of a run starts when the run's own review has closed (its Phase 7 is
done), never while it is still fixing, so that it does not find again what the
run has in hand. First write the list of what the run raised, over any older one
(`remove_worktree.py --root <repo> <worktree> --keep-reviews`), and give each
sub-agent the path `<repo>/.discovery/reviews/<ID>/known-items.md`: it reports a
listed item only when the state is `open`, or is `fixed` and the fix is wrong.

Run one read-only sub-agent per area, all at the same time, each on a pinned
SHA (`git -C <worktree> show <sha>:<path>`, never the working tree, which the
run may still write). Give each its area's list below, the severity cap, the
dossier path, the SHA and an output file,
`<repo>/.agent-staging/<id>-owner-review-<area>.md`. Areas: `code` (split into
data, services and UI when the change is large) and `proofs`.

Code questions:

1. **Access matrix.** Every new readable or writable resource, times every
   surface that exposes it (page, API, chat, file and thumbnail routes, export,
   CLI, agent tool), times a member without the right. State the check, the
   organization filter and what that member sees. A gap is a BLOCKER.
2. **Acceptance criteria.** Each one: met, partly or not, with path:line.
3. **Data and invariants.** Migrations are generated. New rows that point at
   users or organizations are in the repository's registries. Stored-row
   schemas accept every writer. Queries are bounded, with grants applied before
   pagination. Run the repository's own invariant tests yourself: the
   sub-agents only read.
4. **Reuse.** A helper, formatter, label map, unit table, parser, filter or
   pager that repeats one in the repository or in a sibling branch. Name it.
5. **UI states.** Empty, loading and error states. A disabled action says why.
   Figures have names and units. The repository's UI rules hold.

Proof questions (open every image):

1. **Agreement.** List the figures, names, versions and states each shot
   shows. With one seed, they agree on every screen.
2. **Right content.** Each shot shows what its name says. No missing screen
   (empty, error, loading, the result after each action). No byte-identical
   pair, loading skeleton or dev-tool error badge.
3. **Customer data.** No real user, customer or company name, also in
   sidebars and titles. Names come from the demo seed.

Each verdict file holds: the verdict (GREEN or NOT GREEN), BLOCKER items,
SHOULD-FIX items (each `path:line`, what is wrong, the fix), the access matrix
and criteria tables for code, and deferred items, one line each.

## Severity cap

A fix round takes BLOCKER and SHOULD-FIX only: wrong behaviour, security or
access, data loss, a broken flow, misleading text or figures, or a clear break
of a repository rule. Design, style, naming and nits go to the deferred report.
A nit on a line that a fix already changes may go in the same edit. Your own
re-checks follow the same cap. State the cap in every rulings file.

## Delta re-check

After a fix round: the changed files and the flagged items (closed or still
open). After a merge of a base or upstream head: the files with conflicts, the
files both sides changed, and the direct callers and callees of the members the
merged head changed. Never the whole change again. Re-capture only the screens
whose code or seed changed; the rest are kept, and the run says so.

## Rulings files

Send rulings as a file `<repo>/.agent-staging/<id>-owner-round<n>.md`, never a
scratchpad path, then point the run at it:
`owner_tools.py send <ID> --rulings .agent-staging/<file>`.

```markdown
# <ID> owner round <n>: <code|proofs|merge> (review at <sha>, <verdict file>)

<Access gap: none | CLOSED | the gap>. Fix these in one parallel wave, each
with a red test first:

1. **BLOCKER: <what is wrong, in one sentence>.**
   - Where: `path:line`.
   - <The fix, exactly: behaviour, wording, the helper to reuse.>
2. **SHOULD-FIX: …**
3. **Accepted, no change:** <item and why>.
4. **Deferred (D- item):** <item>.
5. **Known item:** <item, and where it is recorded>.

Severity cap: only these items. Re-capture only the screens they change.
Run the focused tests, typecheck and lint of touched files once per wave.
Push, and reply with the head SHAs.
```

A rulings file that replaces an earlier one says which items it replaces.

## Speed (priority mode)

- Answer a question as soon as the watcher reports it.
- Start the owner review as soon as the run's Phase 7 is done. The proof review
  starts when the screenshots exist.
- Tell a waiting run what it can do now: "Do not wait; do the rest now: the
  proofs of changed screens, the PR text, the gates."
- Ask for one wave of independent fixes, small cleanups batched into it, and
  gates once per wave.
- **Small fix while the run's session is busy.** Cut a side branch from the
  run's pushed head in your own worktree, never the run's. Commit the fix with
  its red test. Then send a rulings file: merge this branch at `<sha>` with a
  normal merge commit; it replaces items `<n>`.
- **Integration prep while runs work:** a dry merge of the base (`git
  merge-tree`) to list the coming conflicts, and a duplicate and dead-code pass
  over the merged tree. Both report; they change no branch of a live run.

## The hand-off file

One per track, `<repo>/.agent-staging/owner-<track>-handoff.md`, registered
with `owner_tools.py track --handoff <file>`. Update it after each ruling,
verdict and head, so that a new owner session can continue from it alone:

- the dossiers in their merge order, with PR and branch;
- each dossier's state: last verdict, rulings file sent, heads;
- questions held open, and what each waits for;
- upstream heads named, and to which runs;
- user rulings, quoted with their date;
- open items for integration, and side branches not yet merged.
