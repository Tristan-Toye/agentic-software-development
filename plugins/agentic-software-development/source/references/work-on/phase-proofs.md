<!-- /work-on, the proof phase. It runs only in a repository whose profile turns
     `features.proofs` on. It has no phase number of its own: it is four stages
     inside Phases 1, 2, 6, 7 and 9. Read the section for the stage you are in
     with `ref_section` (name `phase-proofs`), never the whole file ahead of its
     stage. The rules that hold in every phase stay in primary-agents/work-on.md. -->
<!-- Reads: Acceptance criteria, Work packages -->

## The proof phase — prove the change on the running stack

A green suite proves the code. The proof phase proves the change to a person:
it starts the repository's own local stack, runs the integration tests that
own the criteria, and, for a change a user can see, takes screenshots of the
same flows before and after the change. A reviewer lens checks the captures
against the criteria, and the captures go to the PR and to the ticket.

The phase runs only when the repository profile turns `features.proofs` on
(`references/formats/repo-profile.md`). With the switch off, none of its steps
runs and no record is due. Every command it runs is a profile key; the one
script is `scripts/proof_run.py`, and a manual session and a runner session run
it the same way.

### Rules that hold in this phase

- **The before capture is taken from the base, before any change lands.** It
  is the only time the base is in `X`, so a second checkout is never needed
  later. A missed before capture is not recovered from another checkout: the
  after capture goes out alone, and the PR section says so.
- **Never move the base worktree's checkout while a lens or agent reads it.**
  From a lens launch until its return, `git -C <X> rev-parse HEAD` and the
  checked-out branch of `X` stay unchanged. A capture of another commit (a
  re-capture of the base, a probe of the stub tip) runs in its own throwaway
  worktree (`git worktree add --detach <tmp> <sha>`), removed after. A lens
  that read a tree that moved is incomplete: re-run it (#799).
- **The proof script is saved.** The GUI steps live in
  `.discovery/proofs/<ID>/steps.json` and the integration tests in
  `.discovery/proofs/<ID>/itest.json`, so a combined batch branch can replay
  them (`proof_run.py replay`).
- **No proof is published unchecked.** `proof_run.py verify` passes, then the
  `proof` lens passes, then `proof_run.py attach` runs. `attach` refuses a
  bundle whose checks failed.
- **A video is a real recording.** `verify` reads each video with
  `ffprobe -v error -show_streams -show_format` and decodes it whole with
  `ffmpeg -v error -i <file> -f null -`. A video that fails is recorded again,
  never replaced by a slideshow of screenshots.
- **The stack runs on seed data only.** When `proofs.stack.allowed_dumps` is
  set, `stack up` reads `proofs.stack.seed_source` and stops the stack when it
  names other data. The commands that `guardrails.blocked_commands` names
  (production dumps, a production database) are refused by the Bash guard in
  every session.
- **A login link is a credential.** `proof_run.py` gives it to the driver in
  the environment only; never copy it into a step list, a note, a log line or
  a capture.
- **Never edit a test to make a proof pass.** A red integration test here is
  a Phase 6 failure, ruled by the Phase 6 table.

### Phase 1 — does the proof phase apply

Run `python3 ${PLUGIN_ROOT}/scripts/proof_run.py applies --root <main checkout> --dossier <ID>`.
It is mechanical. It prints `enabled`, `gui` and `itest`:

- `gui` is true when a criterion carries `env: gui`, or when a path of
  `## Work packages` matches a glob of `proofs.gui.paths`. Later, with
  `--base <baseline>`, the paths the branch changed count too.
- `itest` is true when the profile names `proofs.integration_tests`.

Log `PROOFS-PLAN: gui <yes|no> (<reasons>), itest <yes|no>`. With neither,
log `PROOFS: skipped — no GUI path, no env: gui criterion and no integration-test command`
(`proof_run.py skip --root <X> --dossier <ID> --log <dossier> --reason '...'`) and the phase is done.

### Phase 2 — before: capture the base

Only when `PROOFS-PLAN` says `gui yes`. Do it right after `X` exists and
before the contract commit: the stubs fail loudly, so a page that calls a
stubbed member shows an error instead of the base.

1. **Write the proof script**, `.discovery/proofs/<ID>/steps.json`, one flow
   per GUI criterion and one per journey of `## Proof scenario` (each names the
   criterion it walks through; format below; a journey's flow name holds the
   journey id, `j1-pay-invoice`, so the review finds its page texts). A flow walks the path a person takes to
   see the criterion. At the base the new element does not exist, so the flow
   names its `before` shot: the before run stops there. A flow for a page the
   change adds takes `"phases": ["after"]`.
   **Fixture readiness check, before the first capture.** For each state a
   flow proves, list the fields the view reads for it (the component's props
   or its loader: owner and actor metadata such as `metadata.userId`, titles,
   names, status), and confirm the seed sets every one. A field the seed lacks
   makes the view fall back to a generic text or a skeleton, and the proof
   lens then rejects the capture. Log the list and the result as
   `PROOFS-FIXTURE: <state> reads <fields> — seeded <yes|no>`; fix the seed
   before you capture.
   **Frame each shot on the criterion's element.** Before every `screenshot`,
   the flow has a `wait_for` on the element or text that names the
   criterion's visible proof (a button label, a status text), scoped to the
   main region (`main >> role=button[name='Approve']`), and a `scroll_to` on
   it when it can sit below the fold. Never wait with a fixed `wait` alone,
   and never use a page-wide text or role selector: it can match a sidebar
   title. `proof_run.py` refuses such a step list (below).
2. **Capture.** `python3 ${PLUGIN_ROOT}/scripts/proof_run.py capture --root <X> --dossier <ID> --phase before`.
   It starts the stack when it is not running (`proofs.stack.up`), waits until
   the URL of `proofs.stack.url` answers, checks the seed data, logs in with
   `proofs.login` when the profile names it, warms up (below), runs each flow at each viewport of
   `proofs.gui.viewports` (desktop 1440 and mobile 390 by default), writes
   `.discovery/proofs/<ID>/before/` with `manifest.json`, and stops the stack
   it started. Each screenshot has its page text (`innerText`, so without the
   values of form fields) in a `.txt` file beside it.

   **Warm-up.** A dev server compiles each route on its first request, which
   can outlast the step timeouts and mark the first capture errored. So
   `capture` and `replay` first visit once, unrecorded, every URL the flows
   will use: the `goto` targets and the concrete `wait_for_url` targets (no
   glob characters) of the flows that run in the phase, in the logged-in
   context at the first viewport, with no screenshots or video. Each URL is
   visited once, a visit allows 90 s and the whole pass 300 s. A failed visit
   is logged (`warmup: failed <url>` on stderr) and ignored. `--no-warmup`
   skips it, for a stack that is already compiled (a production build).

   **Reload retry.** A dev server also compiles a lazily loaded component when a
   step first uses it, and then reloads the page. The reload drops unsaved client
   state. So when a step fails and the page reloaded itself in that run, the
   driver runs the flow again at that viewport in a fresh context. It does this
   at most 3 times for each flow and viewport. It removes the files of the failed
   run. `manifest.json` records each retry in `retries`, and the `PROOF-VERIFY`
   line names it. A flow that fails with no reload is not run again. The driver
   sees only a true reload (`location.reload()`, the reload of a dev server), not
   a navigation that the app does to the same URL.

   **Data reset before a retry.** The failed run can leave saved data, for
   example a new record. Set `proofs.stack.reset` to a command that puts the data
   back to its seed. `capture` then runs it after each failed run and before the
   new run. It also does the `allowed_dumps` check again, and it takes a new
   login URL. If the command fails, the driver does not run the flow again. The
   bundle keeps the failed run, and an error names the command and the exit code.
   The data can then be half reset, so no later flow or viewport runs. An error
   names each one that did not run.
   Each retry in `retries` has `data_reset`.

   With no `proofs.stack.reset`, the flow runs again on the saved data. So a flow
   that creates a record with a fixed name can fail on a retry. The
   `PROOF-VERIFY` line then says `data not reset`, and a hint names the flow. The
   retry alone does not make `verify` fail.

   The reset removes all data that the capture saved, also the data of earlier
   flows. So each flow must make the data that it uses.

   A step can fail on the first viewport and pass on a later one. `capture` and
   `verify` then give a hint. Check for a dev-server compile reload before you
   rule the failure intermittent.

   **Route preflight.** After `proofs.stack.register` and before the warm-up,
   `capture` requests each `goto` of the phase's flows once, with a session of
   its own from `proofs.login`, and stops before any screenshot when a route is a
   404, redirects to a sign-in page, or is a not-found page served with status 200
   (`PROOF-PREFLIGHT: blocked ...`, one line per route with its status and final
   URL). Fix the route in `steps.json`. When the route needs a role the proof login
   lacks, raise that role in the worktree's own database for the capture, restore it
   afterwards, and log both as a ruling. `--no-preflight` skips it, only for a flow
   that starts on a page that is meant to be absent at the base.
3. **Check it.** `proof_run.py verify --root <X> --dossier <ID> --bundle <the before bundle> --log <live dossier>`.
   A failed flow at the base is a proof-script defect: fix the step list and
   capture again. Exit 2 (`proofs.stack.up` or `proofs.stack.url` not set) is
   a profile gap: log `PROOFS-BEFORE: not taken — <reason>` and go on.

Checkpoint as `Phase 2 — proofs before` when it took more than a few calls.

**The step list.** `steps.json` is JSON:

```json
{
  "login": true,
  "flows": [
    {
      "name": "settings-saved-banner",
      "criterion": 3,
      "before": "form",
      "video": false,
      "steps": [
        {"goto": "/settings"},
        {"wait_for": "main >> role=heading[name='Settings']"},
        {"screenshot": "form"},
        {"click": "main >> role=button[name='Save']"},
        {"wait_for": "main >> text=Settings saved"},
        {"screenshot": "saved"}
      ]
    }
  ]
}
```

Each step has one action: `goto` (a path on the stack's URL), `click`,
`fill` (`[selector, text]`), `press` (`[selector, key]`), `hover`, `select`
(`[selector, value]`), `check`, `upload` (`[selector, file]`: sets a file
input to a fixture whose path is relative to the proofs folder, the folder of
`steps.json`; never absolute or outside it, and never customer data),
`scroll_to`, `wait_for` (a selector becomes
visible), `wait_for_url`, `expect_text`, `wait` (milliseconds, at most 10 000)
and `screenshot` (a name, or `{"name": ..., "full_page": false}`). Selectors
are Playwright selectors. The step list is linted when it loads (`steps_problems`): a `wait_for` or
`scroll_to` selector must start in the main region (`main`, `[role=main]`,
`#main`), and each `screenshot` must follow a `wait_for` since the previous
shot, the flow's closing shot included. A step list whose only wait is a
`wait` timeout, or whose selector is page-wide, is refused as bad input. A flow takes `"viewports": ["desktop"]` to run on
some viewports only, and `"video": true` for behaviour that depends on time
(an animation, streaming, a drag, a hover menu): the driver then records the
flow. A flow with no `screenshot` step gets one at its end. Files are named
`<flow>-<shot>-<viewport>.png` and `<flow>-<viewport>.webm`.

**Settled shots.** Before each screenshot the driver waits, at most 15 s, until
no request is in flight, the page shows no busy state (`aria-busy`, a skeleton,
a spinner, "Loading…", "Saving…"), every visible image and font has loaded and
no animation runs. A context without video also runs with reduced motion and
zero-length transitions. A wait that runs out does not stop the shot: its
manifest entry says what was still busy (`settle`) and `verify` fails the
bundle, so fix the flow or the seed and capture again. A shot whose subject is
a busy state says so: `{"screenshot": {"name": "saving", "busy": true}}`.

A shot of one element is `{"screenshot": {"name": "card", "element": "main >> #card"}}`;
it is scrolled to the centre first, as `scroll_to` does. A full-page shot of a
page whose content scrolls inside a panel of the main region makes the window
taller for that shot, so it shows the whole panel (not in a video flow).
`proofs.pin_storage` and `proofs.pin_cookies` keep the layout the same in both
bundles, and `proofs.hide_selectors` (with a flow's `hide` list, CSS selectors)
removes overlays that are not part of the change.

A flow also takes five lists, which `verify` and `capture --since` use (they
are read from the bundle, so capture again after editing one):

- `expect` and `forbid`: text its last screen shows, and must not show. Take
  them from the `## Proof scenario` table when the dossier has one (the figures
  of each entity that screen shows), so every screen is checked against the one
  planned set. Page text holds no form-field value and nothing drawn in an
  image, canvas, iframe or shadow root, and it does hold the options of a closed
  `<select>`: name only text these rules can find.
- `paths`: globs of the source files its screens render, shared components
  included, from the criterion's files, and of the server code whose data they
  show. A flow without it is always retaken.
- `agreement_ok`: `"<entity>: <label>"` for an agreement warning you looked at
  in the capture and found right (a table whose labels are column headers), so
  it is not listed again.
- `hide`: CSS selectors not to show in this flow's captures.

A screenshot that is meant to equal another says so:
`{"screenshot": {"name": "after-cancel", "unchanged": true}}`.

**Widths.** Capture phone width for the flows the scenario's `Phone width:` line
names; with no scenario, for the flows that change layout and for the main
journey. Every other flow takes `"viewports": ["desktop"]`, because both widths
for every screen doubles the captures a person has to read.

The driver is `scripts/proof_driver.mjs`. It runs on node with the
repository's own Playwright, resolved from `proofs.gui.playwright_from`; it
needs no browser tool of the session, so a runner session (`claude -p`) takes
the same captures as a manual one.

The tools never depend on the calling shell. Every command a proof runs (the
stack, the login, the tests, the driver) gets the checkout's pinned toolchain:
`mise env` in the checkout when mise is installed, then mise's shims,
Homebrew and `~/.local/bin` behind the caller's PATH. Before a capture,
`proof_run.py` checks that the repository's Playwright loads, that a browser
launches (Playwright's chromium, else the installed Chrome) and, for a video
flow, that a video records. A missing browser or video encoder is installed
with the repository's own Playwright CLI (`playwright install chromium|ffmpeg`,
into Playwright's user cache, never the checkout) and checked again.

### Phase 6 — after: prove the green head

When the suite is first green (Phase 6), before the review:

1. **Integration tests.** When `PROOFS-PLAN` says `itest yes`:
   `proof_run.py itest --root <X> --dossier <ID> [--tests a,b] [--with-stack]`.
   The default tests are the `owner:` files of the criteria. The run goes to
   the after bundle with its log and exit code, and the test list is saved for
   a replay. `--with-stack` starts the stack first and stops it after, for
   tests that need it. A red run is a Phase 6 failure: rule it by the Phase 6
   table, then run it again.
2. **GUI.** When `PROOFS-PLAN` says `gui yes` (or `applies --base <baseline>`
   now says so): finish the step list. You may add steps after a flow's
   `before` shot, now that the new elements have names; never change the steps
   up to it, so the before and after show the same path. Then
   `proof_run.py capture --root <X> --dossier <ID> --phase after`. The route preflight
   (Phase 2, step 2) runs here too: a route that answers 404 or sends the proof login to
   sign-in stops the capture before any screenshot.
3. **Check.** `proof_run.py verify --root <X> --dossier <ID> --log <live dossier>`
   writes `PROOF-VERIFY:`. It also checks the set: `proofs.forbid_text`, each
   flow's `expect` and `forbid`, unsettled shots, busy text in a page text, two
   equal shots around a step that changes the page, identical images (within a flow, and before
   against after), and each `label: value` in the entity table of
   `## Proof scenario` (entity in the first column) wherever a capture shows that
   entity and label. Open the image for every agreement and same-image entry in
   `warnings`; a real one is a problem like the others.
   Every problem it lists is fixed before the review:
   a step that failed, a page error, a PNG of the wrong width, a video that
   ffprobe or ffmpeg refuses, a red integration run. A missing before capture
   is a warning, not a problem. A page error that the change did not cause
   (it happens on a page the change does not touch, or on the base branch
   too) goes to the owner once. When they rule it outside the change, add it
   to the profile's `proofs.waived_page_errors` (`{"match": "<an exact
   substring of the message>", "reason": "<the ticket or PR that fixes it>"}`)
   and verify again. A matching error is then a warning, the attached proof
   section names the waiver and its reason, and the bundle keeps the error.
   Never edit a bundle to drop an error, and never ask the owner again how to
   attach a waived bundle. Remove the waiver once the fix is on the base
   branch.
4. **The cheap VRT check.** `proof_run.py vrt --root <X> --local --log <live dossier>`
   runs `proofs.vrt.local_check` (for example, a check that every story
   carries its visual-test tag). The full visual-regression suite never runs
   locally; CI runs it (Phase 9).

Checkpoint as `Phase 6 — proofs after`.

### Phase 7 — the proof lens

In the first review round, spawn the `proof` lens beside the review passes, in
the same message, when the after bundle has a capture. It is a separate spawn,
never an item of the `phase7-review` workflow call: that call takes the passes
of one scope shard or those over the whole change, and `tests` when it is due.
So round 1 of a change with one shard has `defects`, `whole`, `tests` when due,
and the proof lens:

```
python3 ${PLUGIN_ROOT}/scripts/compose_payloads.py --kind reviewer --dossier <live dossier> --root <X> \
  --out <X>/.agent-staging/payloads/RV-proof.md --set LENS=proof \
  --set CAPTURES=<after bundle>/manifest.json --set BEFORE=<before bundle>/manifest.json
```

The call lints it; paste it as the spawn prompt like every other lens
(`compose_payloads.py --emit-prompt <final>`).

It gets the captures with their page texts, the criteria and the proof
scenario, never the code or the diff (`references/reviewer-lenses/proof.md`).
The SubagentStop hook logs one `PROOF-REVIEW:` line per finding; never type them.
When the build log holds no line for a finding of the reply, log it yourself:
`PROOF-REVIEW: PROOF-<n> <kind> — <capture> — <one line> — <blocking|warn>`.
Route each blocking finding:

| Kind | Who acts |
|---|---|
| `wrong-behaviour`, `regression`, `broken-ui`, `error-overlay`, `inconsistent` | The implementation: a Phase 7 fix round (`implementer MODE: fix`), the finding as its change request; the seed instead when the data is what disagrees. Capture and check again after the fix. |
| `missing-proof`, `capture-defect` | You: fix the step list, capture and check again. |
| `customer-data` | Nothing is uploaded. Find where the data came from (the seed, a fixture), remove it, capture and check again. |

After a fix round, a merge or an owner round, capture by `phase-7`, "A round
after the first" (`capture --since`): it
retakes only the flows the change since the last capture can affect (by `paths`;
all of them when a file of `proofs.stack.seed_paths` changed, or a GUI file that
no flow's `paths` names) and marks the others `kept`. A round that changed the demo data affects every flow: where
`seed_paths` does not name the file, add `--retake-all`. `verify` still checks the whole set. A finding that stays on a kept capture means
that flow's `paths` misses a file: add it and capture with `--since <the sha
before the fix>`. A capture keeps the integration-test record
of its own head only, so after a new commit run `itest` again.

A re-capture of the base state for this lens uses a throwaway worktree, never
`X`, while any lens runs (the rule above).

A `warn` finding goes into the PR section's text. The lens is done when it
returns `PASS`, or when every finding left is `warn`. Re-spawn it only on new
captures, with `ROUND` raised.

### Phase 9 — the VRT result and the attachment

Under the profile's `delivery.tests_pr: stacked` the proofs, the VRT result and
the `## Proofs` section belong to the **functional PR** (`pr:`): `--pr <URL>` is
that PR's URL, never the tests PR's, which has no code change to prove.

After the PR exists and its CI has run (Phase 9, step 4), before `status: pr`:

1. **CI's visual-regression result**, when the profile names
   `proofs.vrt.ci_check` or `proofs.vrt.comment_marker`:
   `proof_run.py vrt --root <X> --pr <URL> --log <live dossier>`. It prints the
   check's state, the report link and the comment's text, and logs `VRT:`.
   Exit 2 means the result is not there yet: wait for CI as Phase 9 says, then
   run it again. A CI job that skips a draft PR reports nothing until the PR is
   ready. Then rule every changed snapshot: intended, when the dossier's
   criteria or `## Approach` say the change alters it, or an unintended
   regression. Log `VRT-RULING: <snapshot> — intended (<criterion>) | regression`.
   A regression blocks: it goes back to Phase 7 as a `regression` finding.
2. **Attach.** `proof_run.py attach --root <X> --dossier <ID> --bundle <after bundle> --pr <URL> --vrt '<the VRT: line text>' --log <live dossier>`.
   It uploads every capture of the before and after bundles to the ticket
   (the `ticket:` front-matter field, or `jira:` in an older dossier) through
   `scripts/tracker.py attach`, writes or replaces the PR body's `## Proofs`
   section (a new section goes at the top of the body, above `## Summary`,
   so the screenshots are the first thing a reviewer sees), and comments on the ticket once with the same summary. The PR
   section depends on `proofs.attach`:
   - `pr-inline` (default): the section shows each capture as
     `![alt](./<side>-<file>)`, and `attach` runs
     `gh pr edit <PR> --body-file <file> --attach './<side>-<file>#<alt>' ...`
     (gh 2.100 or later) so the images and videos render inline in the PR body,
     before and after side by side in the table. The captures are copied to a
     scratch directory under unique `before-`/`after-` names first, since both
     bundles use the same file names. Uploads to the ticket still happen when a
     ticket exists. The upload can succeed while gh's final GraphQL save times
     out, so `attach` never trusts the exit code: it reads the PR body back and
     requires one `https://github.com/user-attachments/assets/` URL per capture
     and no `./` reference left. It retries once with `GH_DEBUG=api`; if the save
     still fails, it reads the uploaded asset URLs from that debug output and
     saves the body through `gh api -X PATCH repos/<o>/<r>/pulls/<n>`. A body
     that is still unverified is an `attach` error, never `PROOFS: attached`.
     A gh without `--attach`, a missing PR, or more than 50 captures falls back
     to `ticket-links`, and the section records why.
   - `ticket-links`: the section links each capture's ticket attachment.
   - `commit:<dir>`: the captures are committed on the branch under
     `<dir>/<ticket>/before|after/`, and the section links them there. Push the
     commit with the branch.

   The tracker cannot remove an upload, so after a re-capture the new comment
   says which earlier captures it replaces.

   Under `tracker.via: mcp` a script cannot reach the tracker, so the session
   uploads. Do it in three turns, whatever the number of captures:
   `proof_run.py uploads --root <X> --dossier <ID> --bundle <after bundle>`
   prints one `{key, path, title, contentType, size}` per capture.
   1. Send ONE message that holds every
      `mcp__linear-server__prepare_attachment_upload` call (issue, filename,
      contentType, size), as parallel tool calls.
   2. Write a JSON manifest, a list of `{path, url, headers}` with the
      `uploadUrl` and the headers each call returned. Run ONE Bash call:
      `proof_run.py put-uploads --manifest <file>`. It sends every file with
      PUT, prints `OK <path>` or `FAIL <path>: <status or error>` per file, and
      exits 1 if any failed. A failed file does not stop the others. Prepare
      the failed files again and put them again. The signed URLs expire after
      a few minutes, so do not wait between the steps.
   3. Send ONE message that holds every
      `mcp__linear-server__create_attachment_from_upload` call (issue,
      assetUrl, title), as parallel tool calls.

   One call per turn is wrong. Each turn reads the whole context again, so
   N files at two turns each cost 2N full context reads instead of three.

   Then write `{key: url}` to a JSON file and run `attach` with
   `--ticket-urls <file>`: the PR section links those URLs, and `attach`
   writes the ticket comment to `ticket-comment.md` in the bundle, which you
   post with `mcp__linear-server__save_comment`. A capture missing from the
   file fails `attach`.

   A tracker with no attachments (`tracker.py` exit 3, or no ticket) is
   recorded in the section as the reason, and the PR section still lands.
   `attach` writes `PROOFS: attached — ...`. The validator refuses `status: pr`
   in a proofs-enabled repository without a `PROOFS:` line.

Checkpoint as `Phase 9 — proofs attached`.

### Skipping

A skip is only for a change with nothing to prove (Phase 1: no GUI and no
integration tests). `proof_run.py skip` refuses anything else.

When a proof that applies cannot run, after the script's own repair (above)
and the stack repair, it is blocked, never skipped: log
`PROOFS: blocked — <what failed and what was tried>` with `proof_run.py
blocked --log <live dossier> --reason '...'`, and ask the owner
(`references/owner-questions.md`) with the error. The validator keeps the
dossier from `status: pr` while the last line is `blocked`. Fix the cause and
run the phase again; only the owner's ruling turns it into a skip:
`proof_run.py skip --root <X> --dossier <ID> --log <live dossier> --reason '...'
--owner-ruling 'OWNER-RULING <ID> <date>'`, which also goes in the PR
description.

### Replaying on a batch branch

`proof_run.py replay --root <checkout> --dossier <ID> --out <dir>` runs a
dossier's saved step list and integration tests again on the checkout it is
given (a combined batch branch), checks the result like `verify`, and writes
the bundle with its `manifest.json` to `<dir>`. `proof_run.py attach` with that
bundle attaches it like any other. It warms up like `capture`; `--no-warmup` skips that.
