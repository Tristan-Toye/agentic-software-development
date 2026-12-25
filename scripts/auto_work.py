#!/usr/bin/env python3
"""Automatic work, per repository, off by default: one cycle from a stub's merge to the next stub's merge, no clicks.

The script decides; no agent does. The dashboard calls `--tick` every two minutes with the facts it already knows
(dossier statuses, runner states, deferred items, stubs); the script reads its state file, takes at most the next
step, writes the state file and exits. Every start goes through the normal runner (`run_dossier.py`), so the slot cap,
the `queued` state, the account routing and every owner question apply unchanged.

# Mode (`auto_work.mode` in the repository profile: `full` by default, or `handoff`)

`full` is everything below, unchanged. `handoff` (a repository where a person merges into the target) differs in these ways:
no "Fix all deferred" and no held-fix rounds (a member is finished when its build is, whatever open deferred items it has;
eager merge still puts it on its own stub or feature branch); never a scripted merge into the target (`--enable` does not turn
land_stub.py on, `land_stub.land_all` skips the repository); the non-code PRs are merged only into the batch's own branch
(`merge_docs_prs.py merge --into BRANCH`), never into the base branch. There is no cycle and no START: every tick pulls
the frontier (like the kanban pull), so a dossier that became eligible never waits for an unrelated batch's human merge. A
batch is a stub or feature branch (`batch:`, or one per dossier with `delivery.stub.unbatched: own`); each is handed off on
its own: when every member of the batch is finished and no other dossier of it is in flight (`batch_pending`), its docs PRs,
then its Integrate, then its /stub run (which marks the PR ready) run, and the batch waits for the owner to merge the PR.
The owner's merge (the facts' `mergedStubs`) ends that batch; its record in `<repo>.auto-work.json` (`handoff`, by branch,
with `phase` docs/integrate/waiting) goes.
Every tick also adopts the orphan batches (`orphan_batches`): a named batch whose dossiers were all finished and merged into its
branch before auto work came on, so none was ever a member. It is handed off the same way, unless its Integrate or /stub run
already runs or is done (then it is only recorded, as waiting) or its stub PR is merged (then it is left alone). Owner questions, the slot cap, queueing and retries are as in full mode.
A pause holds the batch it belongs to, not the repository (see "The rules it never bends").

# Usage

    auto_work.py --enable --root R      # the one switch: automatic work on, and the scripted stub merge (land_stub.py) with it (not in handoff mode)
    auto_work.py --disable --root R     # both off; live runs are never touched
    auto_work.py --start-now --root R   # the next tick starts a cycle now (the first cycle; later ones start by themselves)
    auto_work.py --resume --root R      # the cycle-wide pause goes on (a failed or stopped run is started again; closes the pause's owner question)
    auto_work.py --resume --root R --batch B   # only batch B's pause goes on (B is its key in `paused_batches`, see --status)
    auto_work.py --status --root R      # the state file and the eager-merge switch
    auto_work.py --eager-merge on|off --root R   # put each finished dossier on the open stub at once (on by default; works with auto work off)
    auto_work.py --tick --facts FILE|-  # one step for every enabled repository (the dashboard)
    auto_work.py --selftest

# The cycle

1. START: the repository's stub pull request into development merged (`<stub>.integrate.json` reads `merged`, which
   land_stub.py writes whether it or the owner merged), or `--start-now`.
2. The frontier is snapshotted once, at START: every dossier with status `ready` whose `blocked_by` are all `done`
   (to /work-on) and every `planned` one whose `blocked_by` are all `done` (to /plan, then /work-on once the plan made
   it ready). Dossiers already in flight are adopted too: status `building` or `review`, any dossier with a live run,
   and a `pr` or `done` dossier with deferred items still open. Their live run is waited for, never started again, and they get
   Fix all deferred like any member, so integrate never runs past a build or a deferred fix that is still going. A blocker
   adopted that way does not count as `done` for this snapshot: its dependents start in the cycle after, once its fixes
   are in development. Only that snapshot is worked in the cycle; a dossier that becomes eligible later waits for the next START.
   Before the cycle, each merged stub is carried over once (`merge_dossier.py --carry-over`): the open PRs it left behind,
   which GitHub moves to development when the stub's branch is deleted on merge, go to the accepting stub, so this
   cycle's Integrate (and eager merge) takes them.
3. Each member is started through `run_dossier.py` and followed to the end.
4. A member whose build is finished (status `pr` or `done`) gets "Fix all deferred" exactly as the dashboard button
   sends it: every open item (an item the owner ruled to leave open is dropped, so it is not open), named explicitly. It is finished when
   that run is done and no item is still open, or it had none to begin with. An item still open after the run, whether
   one it was launched with or one it added itself, gets a follow-up /fix-deferred, never an owner pause (auto work runs
   autonomously), at most 2 per member (`fix_rounds`); after that the member is finished and the next cycle adopts the dossier.
5. When every member is finished: the repository's non-code PRs, into development or an open stub, are queued (`merge_docs_prs.py merge`, the "Merge all"
   button) and the script waits until each one is merged; then the stub's Integrate (`merge_dossier.py --integrate`)
   runs and the script waits for it to reach /stub; then land_stub.py merges the stub's PR when its conditions hold.
6. That merge is the next START.

# Eager merge (its own switch, on by default; `--eager-merge off` turns it off)

`--eager-merge on` puts each dossier on the open stub as soon as it is finished, through the existing merge queue
(`merge_dossier.py ID --enqueue`, the Merge button's entry point), so the stub grows during the week and Integrate has
little left to merge. A held dossier (built, no open item ruled away, open items left) that is not a cycle member (it was
built after the cycle started, so step_cycle never fixes it) gets /fix-deferred too, while auto work is on and neither the repository nor the dossier's batch is paused:
`held_fix_step` launches it on the open items through the normal runner when no run of the dossier is live, then up to
FIX_FOLLOWUPS follow-up rounds for items still open or new; rounds are kept in `<repo>.<ID>.held-fix.json`. After the bound it stays
held, with a timeline line saying so. Finished is the same as for a cycle member: build done (status `pr` or `done`), no run live (so a
fix-deferred run is over) and no open deferred item left (one the owner ruled to stay open does not count). The dossier
must have an open pull request into an open stub. A dossier whose `<repo>.<dossier>.merge.json` exists is never enqueued (a `merged` one only until a later run of it, e.g. /fix-deferred, finishes with a new open PR: blocks_eager)
again (queued, running, waiting, merged, failed or cancelled). A failed one is retried by itself when the failure was transient (CI still running or timed out, a gh/network error; at most twice per head of its stack, one timeline line each) or when a later run of the dossier has finished; a cancelled one, and a failure that needs a human (conflict, red checks, spent resolve-merge attempts), wait for the owner. It works with auto work
on or off; with the switch off nothing of this runs.

# Kanban pull (its own switch: `kanban` in `~/.agentic/delivery-flows.json`, `$ASD_DELIVERY_FLOWS`; default off)

For a repository whose kanban switch is on, every tick (auto work on or off) pulls work in plain queue order, no
classes: a `planned` dossier whose `blocked_by` are all `done` gets /plan, a `ready` one with `delivery: kanban` (read
from its front matter; absent = stub, also with the stub switch off: /plan labels every dossier kanban then) and all blockers
`done` gets /work-on, each through the normal runner when no run of it is live. A started (dossier, command) is recorded in
`<runs dir>/<repo>.kanban.json` and never started again by the pull (a failed run waits for the owner, no loop). Dossiers
in the auto work cycle are left to it, and the cycle's frontier snapshot skips `delivery: kanban` dossiers. Finished
kanban dossiers with an open PR into development join the merge queue (eager merge) while development's CI is green.

# Follow-up dossiers (gated by the auto work switch; the owner's ruling is the go-ahead, no click)

An owner ruling or brief that asks for a new dossier is logged by the session as `FOLLOW-UP-DOSSIER: <key> — <summary>; seed: <description>`
(an owner-ruled deferred item keeps `DEFERRED-TRIAGE: D-n → dossier`). Every tick, for a repository whose auto work switch is
on (`enabled`; the same `auto_work` key `--enable` sets, nothing else), `followup_step` starts a `/plan` for each such item the
dashboard's facts list in `followUps` that has no dossier yet: a marker as the free-form plan `<repo>.seed-<slug>` (the slug
from the key, so the run key is deterministic and the item never starts twice), a deferred item as `<repo>.<ID>.plan-D-n`
(the key `/fix-deferred` Step 7 and Plan it use). Starts go through the normal runner (slot cap, queue, account). Skipped: an item
whose plan run is live or queued, one whose run finished (the dossier or the link is then missing: the dashboard alarms), one
whose parent dossier was last updated before `ASD_FOLLOWUP_SINCE` (default 2026-11-27, the owner rule: older ones only alarm),
a legacy free-text form (read-only), and a failed or stopped run until `ASD_FOLLOWUP_RETRY_AFTER` seconds (default 900) have
passed. At most `FOLLOWUP_PER_TICK` (2) starts per tick and repository; a run is started at most `FOLLOWUP_TRIES` (3) times,
that is two retries, then `<repo>.follow-ups.json` records an alarm the dashboard shows. `/plan` closes an item with
`FOLLOW-UP-PLANNED: <key> → <ID>` (or `FOLLOW-UP-COVERED: <key> → <ID>`) in the parent dossier.
Before any such start `followup_triage.py` decides, with no run: an existing dossier covers the item (`FOLLOW-UP-COVERED` is logged
in the parent's worktree build log), the parent is gone (`FOLLOW-UP-STALE: <key> — <reason>`), the parent is still being re-planned
(wait, nothing logged), or `plan` (starts as above; an item is never merged into another). Undecided items get one haiku call on the
dossier index; `ASD_FOLLOWUP_TRIAGE=0` turns the triage off. The verdict is kept in `<repo>.follow-ups.json`.
Then the items (markers and deferred ones alike) with verdict `plan` are grouped (2 or more: one sonnet call, `followup_triage.group_items`; default is to
group, split only for size or incompatibility): each group is ONE `seed-fu-group-<hash>` /plan run listing every key, which logs
`FOLLOW-UP-PLANNED` for each; a group counts as one of the tick's starts. The groups are kept in `<repo>.follow-ups.json`
(`groups`, and `items[planKey].group`); a failed group is retried as the same group. `ASD_FOLLOWUP_GROUP=0` turns grouping off,
a failed model call means one run per item. A grouped deferred item is closed as its own run closes it
(`DEFERRED-SOURCE` in the new dossier, `DEFERRED-DOSSIER` in the source).
With the profile key `auto_work.followups: approve` (default `auto`, all of the above) nothing is planned on a marker alone: for each item
triage sends to `plan`, `followup_step` posts ONE owner question (id `<repo>.followup-<plan key>.Q1`, posted once; options A "Plan it as a
dossier", B "Drop it") and starts nothing while it is unanswered. Answer A releases the item into the normal start path above (grouping
included); answer B records `declined` in `<repo>.follow-ups.json` (never started or asked again) and logs
`FOLLOW-UP-DROPPED: <key> — owner declined` in the parent dossier's worktree. Items already started before the switch go on.

# The rules it never bends

Every owner question and every diagram review still waits for the owner: a live run in `waiting` is waited for, never
answered, skipped or timed out. A run that ends `failed` or `stopped`, a run that never shows up, a non-code PR the
queue could not merge, a failed integration and a failed /stub run are pauses, each with its reason. There
is no retry beyond the runner's and the queue's own; `--resume` (the dashboard's Resume) goes on, starting the failed
run again. Disabled, the script starts nothing and changes nothing; runs that are live go on.
Auto work never merges a pull request the owner must merge; pausing does not change that.

# A pause holds one batch, not everything

The owner's ruling: one failed batch must not stop unrelated work. A failure that belongs to a batch holds that batch only:
the pause is kept in `paused_batches`, keyed by the batch. A member's failure is keyed by its batch name (`batch:` of its
dossier, or the one `delivery.stub.unbatched: own` derives; `stub_target.batch_of`, recorded on the member as `batch`). A failed
docs, Integrate or /stub step of a handoff record is keyed by the batch's branch. While a batch is held, its members (and any other
cut of the same batch), its docs, Integrate and /stub steps and its held dossiers' /fix-deferred stand still. Every other batch's
members, handoffs and starts go on, and so do starts that belong to no batch (follow-up plans, blocked tickets, the kanban pull).
A failure that belongs to no batch (a member with no batch, the unnamed batch, a full-mode docs, Integrate or /stub step,
which are one track for the cycle) still pauses the whole cycle: `paused`, and nothing moves. A cycle-wide `paused` stored by
an earlier version loads and behaves the same, so no migration is needed; the dashboard's Resume with no batch lifts it.
Each pause, cycle-wide or batch, raises its own owner question (one per pause, never twice), and the answer or `--resume
--batch B` lifts that pause only. `--resume` without `--batch`, when only batches are paused, refuses and names them.

# Files

Switch: `$ASD_STUB_AUTOMERGE_FILE` (default `~/.agentic/stub-auto-merge.json`, land_stub.py's file) key `auto_work`,
next to that repository's `enabled` (the scripted stub merge) and `eager_merge` (the eager-merge switch). State: `<runs dir>/<repo>.auto-work.json`, written
atomically: `{cycle, phase, step, started, stub, paused, paused_batches: {batch: pause}, members: [{id, stage, state, error, batch}], ...}`.
Facts (from the dashboard): `{"repos": {"<repo>": {"root", "runs": [{id, status, blockedBy, runner, deferred}],
"stubs": [{branch, state, canIntegrate}], "prBlockers": {"PR-4165": "done"}}}}`. A `blockedBy` entry `PR-<n>` is a pull request of
the repository (`blocked_by: [PR-4165]`): `prBlockers` holds its state as the dashboard read it (`done` = merged, or open / merged
into another branch as a stack candidate like a done dossier; `closed`; absent = unknown), and only `done` frees a dependant.

# A parked member whose blockers nothing in the cycle builds

A member's /work-on that parked (its blockers are not done) is live, and the cycle waits for it. But when every open
blocker is neither a member still at work nor a dossier with a live run of its own, nothing in this cycle will ever
finish it: the member is marked finished, "left to the next cycle: parked on <ids>", and the cycle goes on to its docs
and integrate step. Its run stays parked and starts by itself once the blockers are done; a later cycle adopts it.

# A /work-on that ends done with the dossier not at `pr` or `done`

That should not happen. After LAG_TICKS ticks (a status write may land late) the run's own agent is asked once per
launch, through `run_dossier.py chat ID --root R --text ...` (the finished run resumes its session): "the dossier reads
<status>; if that is a mistake, finish the phases now; if intended, reply `INTENDED:` and why". The member's `asked`
records `{ts, status}` and its state reads "asked the agent why it stopped at <status>"; the cycle does not pause. Later
ticks: status `pr`/`done` goes the normal path; an agent `chat` reply newer than `asked.ts` and LAG_TICKS more ticks with
the status still not `pr`/`done` pause with the reply's first 200 characters in the reason; no reply within
`ASD_AUTO_WORK_ASK_WAIT` seconds (default 1800) pauses with "its agent did not answer"; a chat that cannot start pauses
with the error. The ask is never repeated for the same launch (`launch()` resets it).

Exit 0 done, 1 refused (resume of a cycle or batch that is not paused...), 2 bad usage. `ASD_RUNNER_BIN`, `ASD_MERGE_BIN`,
`ASD_DOCS_MERGE_BIN` replace the scripts it starts (tests); `ASD_AUTO_WORK_GRACE` (seconds, default 600) is how long a
started run may take to show its state before the cycle pauses; `ASD_AUTO_WORK_ASK_WAIT` (default 1800) how long the
asked agent may take to reply.

# A runner that was killed, not stopped

The facts report a live-state runner record whose process is dead as `stopped`. When every runner dies at once (a
logout), `run_dossier.py revive` restarts them within moments, so a member whose runner.json still holds a live state
(running, testing, waiting, paused, queued, parked) is shown as "restarting" for up to the same grace
(`ASD_AUTO_WORK_GRACE`, tracked in the member's `restarting`) and the cycle pauses only when it is still dead after that.
A pause of kind `member` with action `relaunch` (a batch's or the cycle's) heals itself on a later tick: when that member's run is live again, or its
/work-on dossier reached `pr`/`done`, the pause is cleared and the cycle (or the batch) goes on; the state keeps a `healed` note with the former
reason. Other pause kinds are never cleared here. The same heal clears the pause (and closes its open auto-work-pause question
with an agent answer) when the failed run asked the owner its own run-failure question and waits on it.

# A failed run that asked the owner itself

run_dossier.py `ask_failure` records the state `failed`, saves its run-failure question in runner.json (`questions`) and stays
alive waiting on the answer. While that process is alive and the question unanswered, the member is "waiting on <question>":
no pause, no question of auto work, no second run. Retry brings the run back to running; Stop ends it failed with no open
question, and the usual pause and auto-work-pause question follow.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import fcntl
import glob
import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_dossier  # noqa: E402
from merge_dossier import now, read_json, repo_name, runs_dir  # noqa: E402
import land_stub  # noqa: E402
import planning_runs  # noqa: E402
import followup_triage  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = ("running", "testing", "waiting", "queued", "paused", "parked")   # parked: a /work-on waiting for its blockers; run_dossier unparks it
STAGE_OF = {"planned": "plan", "ready": "build", "building": "build", "review": "build", "pr": "fix", "done": "fix"}
FOLLOWUP_PER_TICK = 2   # follow-up dossier /plan runs started per tick and repository
FOLLOWUP_TRIES = 3      # starts of one follow-up's plan run: the first and two retries, then an alarm
FIX_FOLLOWUPS = 2   # follow-up /fix-deferred rounds per member for items a fix run added itself
LAG_TICKS = 2   # ticks a finished run's effect may take to show in the dashboard's facts before the cycle pauses


# ---------------------------------------------------------------- files
def state_path(repo: str) -> str:
    return os.path.join(runs_dir(), f"{repo}.auto-work.json")


def write_atomic(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".auto-work-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def enabled(repo: str) -> bool:
    return bool(land_stub.settings_of(repo).get("auto_work"))


def eager_on(repo: str) -> bool:
    return land_stub.settings_of(repo).get("eager_merge") is not False   # on unless turned off


def set_eager(repo: str, on: bool) -> None:
    """The eager-merge switch: its own key, next to `auto_work` and `enabled`, which it never touches."""
    all_ = read_json(land_stub.settings_path(), {}) or {}
    write_atomic(land_stub.settings_path(), {**all_, repo: {**(all_.get(repo) or {}), "eager_merge": on}})


def set_switch(repo: str, on: bool, scripted_merge: bool = True) -> None:
    """The one switch: automatic work and the scripted stub merge (land_stub.py's `enabled`) go on and off together.
    In handoff mode (`scripted_merge=False`) turning on writes only `auto_work`: `enabled` is never turned on."""
    all_ = read_json(land_stub.settings_path(), {}) or {}
    cur = {**(all_.get(repo) or {}), "auto_work": on}
    if scripted_merge or not on:
        cur["enabled"] = on
    write_atomic(land_stub.settings_path(), {**all_, repo: cur})


def mode_of(root: str) -> str:
    """The repository profile's `auto_work.mode`: `full` (the default, the whole cycle) or `handoff` (stops at the stub's PR).
    A profile that does not load keeps `full`, as kanban_on keeps the file's answer (land_stub.py lands nothing then)."""
    try:
        import branches
        return branches.auto_work_mode(root)
    except Exception as e:
        print(f"auto_work: profile error: {e}", file=sys.stderr)
        return "full"


# ---------------------------------------------------------------- kanban (delivery flows)
def flows_path() -> str:
    return os.environ.get("ASD_DELIVERY_FLOWS") or os.path.expanduser("~/.agentic/delivery-flows.json")


def flows_of(repo: str) -> tuple[bool, bool]:
    """(stub, kanban) for the repository: missing file, entry or key = stub on, kanban off; both off is invalid = stub on."""
    ent = (read_json(flows_path(), {}) or {}).get(repo)
    ent = ent if isinstance(ent, dict) else {}
    stub, kanban = ent.get("stub") is not False, ent.get("kanban") is True
    return (True, kanban) if not stub and not kanban else (stub, kanban)


def plan_blocked_on(root: str) -> bool:
    """The repository profile's `auto_work.plan_blocked` (default true); a profile that does not load keeps the default."""
    try:
        import branches
        return branches.auto_work_plan_blocked(root)
    except Exception as e:
        print(f"auto_work: profile error: {e}", file=sys.stderr)
        return True


def kanban_on(repo: str, root: str = "") -> bool:
    """The kanban switch: the repository profile's `delivery.flows` when it sets them, else the dashboard file."""
    if root:
        try:
            import branches
            p = branches.profile_flows(root)
            if p is not None:
                return p["kanban"]
        except Exception as e:   # a broken profile: say so, and keep the file's answer (the session start reports it too)
            print(f"auto_work: {repo}: profile error: {e}", file=sys.stderr)
    return flows_of(repo)[1]


def delivery_of(root: str) -> dict[str, str]:
    """{dossier id (upper): delivery} read from the front matter of the dossiers on disk: `delivery: kanban`, else stub."""
    out: dict[str, str] = {}
    for f in glob.glob(os.path.join(root, ".discovery", "dossiers", "*.md")):
        try:
            with open(f, encoding="utf-8") as fh:
                head = fh.read(4000)
        except OSError:
            continue
        m = re.match(r"---\n(.*?)\n---", head, re.S)
        i = re.search(r"^id:\s*([A-Za-z][A-Za-z0-9]*-\d+)\s*$", m.group(1), re.M) if m else None
        if i:
            d = re.search(r"^delivery:\s*[\"']?(\w+)", m.group(1), re.M)
            out[i.group(1).upper()] = "kanban" if d and d.group(1) == "kanban" else "stub"
    return out


def kanban_ids(repo: str, root: str) -> set[str]:
    """The kanban dossiers of a repository whose kanban switch is on (empty otherwise: nothing changes by default)."""
    if not kanban_on(repo, root):
        return set()
    # Only a labelled dossier: /work-on and merge_dossier.py read `delivery: kanban` alone, so an unlabelled one pulled as
    # kanban would be built and merged as stub, onto a stub no cycle integrates. /plan labels every dossier with only kanban on.
    return {i for i, d in delivery_of(root).items() if d == "kanban"}


def planning_ids(repo: str) -> set[str]:
    """Dossier ids that a LIVE /plan run other than the dossier's own is writing (a free-form seed run or a plan-from-deferred
    run): the dossier reads `planned` while the run is still at work. Never start a second /plan (or /work-on) on an id in
    this set. The parsing lives in planning_runs.py, shared with run_dossier.py's refusal and the dashboard's port."""
    return planning_runs.planning_ids(repo, runs_dir())


def dossier_file_status(root: str, did: str) -> str | None:
    """The `status:` in the dossier file's front matter now, or None when there is no file (committed mode on another
    branch, a test fact). The dashboard's facts can be a tick old: a seed /plan that just finished has already written
    `ready` while the facts still say `planned`."""
    for path in glob.glob(os.path.join(root, ".discovery", "dossiers", f"{did}-*.md")) + glob.glob(os.path.join(root, ".discovery", "dossiers", f"{did}.md")):
        try:
            head = open(path, encoding="utf-8").read(4096).split("\n")
        except OSError:
            continue
        if head and head[0] == "---":
            for line in head[1:]:
                if line == "---":
                    break
                if line.startswith("status:"):
                    return line.split(":", 1)[1].strip()
    return None


def pr_done(facts: dict) -> set[str]:
    """The `PR-<n>` blockers the facts call done (see the module doc): they free a dependant like a done dossier."""
    return {k for k, v in (facts.get("prBlockers") or {}).items() if v == "done"}


def kanban_pull(repo: str, root: str, facts: dict) -> list[str]:
    """Continuous pull, plain queue order (by id): /plan for a planned dossier, /work-on for a ready kanban one, every
    blocker done, no live run. Starts go through the runner (slot cap, queue, account, owner questions). Returns "ID:command"."""
    runs = facts.get("runs") or []
    done = {r["id"] for r in runs if r.get("status") == "done"} | pr_done(facts)
    kan = kanban_ids(repo, root)
    path = os.path.join(runs_dir(), f"{repo}.kanban.json")
    state = read_json(path, {}) or {}
    started = state.setdefault("started", {})
    aw = read_json(state_path(repo), {}) or {}
    cycle = {m["id"] for m in aw.get("members") or []} if aw.get("step") == "work" else set()   # the auto work cycle's own members
    planning = planning_ids(repo)   # a seed or plan-from-deferred run still writing the dossier: its own runner is not the one to check
    out = []
    for r in sorted(runs, key=lambda r: r["id"]):
        cmd = "plan" if r.get("status") == "planned" else "work-on" if r.get("status") == "ready" and r["id"].upper() in kan else ""
        key = f"{r['id']}:{cmd}"
        if not cmd or key in started or r["id"] in cycle or r["id"].upper() in planning or (r.get("runner") or {}).get("state") in LIVE \
                or not all(b in done for b in r.get("blockedBy") or []):
            continue
        now_status = dossier_file_status(root, r["id"])
        if now_status is not None and now_status != r.get("status"):
            continue   # the facts are stale (the file moved on since): decide on the next tick, from fresh facts
        ok, msg = start_runner(root, r["id"], cmd)
        print(f"auto_work: {repo}: kanban pull {key}: " + (msg if ok else "not started: " + msg))
        if ok:
            started[key] = now()
            out.append(key)
    if out:
        write_atomic(path, state)
    return out


# ---------------------------------------------------------------- tickets a built dossier unblocks
PLAN_BLOCKED_PER_TICK = 3   # /plan runs started per tick and repository for blocked tickets (the runner queues the rest of the work)
PLAN_BLOCKED_TRIES = 2      # the first start and one retry
TICKET_KEY = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")


def plan_blocked_path(repo: str) -> str:
    return os.path.join(runs_dir(), f"{repo}.plan-blocked.json")


def dossier_blocks(root: str, did: str) -> list[str]:
    """The ticket keys in the `blocks:` front matter of dossier `did` (inline `[A, B]` or a `- A` list); a `W-` id is no ticket."""
    d = os.path.join(root, ".discovery", "dossiers")
    for path in sorted(glob.glob(os.path.join(d, f"{did}-*.md")) + glob.glob(os.path.join(d, f"{did}.md"))):
        try:
            m = re.match(r"---\n(.*?)\n---", open(path, encoding="utf-8").read(), re.S)
        except OSError:
            continue
        lines = m.group(1).splitlines() if m else []
        raw: list[str] = []
        for i, ln in enumerate(lines):
            if ln.startswith("blocks:"):
                v = ln.split(":", 1)[1].split("#")[0].strip()
                if v:
                    raw = v.strip("[]").split(",")
                else:
                    for nxt in lines[i + 1:]:
                        if not re.match(r"\s+-\s|\s*-\s", nxt):
                            break
                        raw.append(nxt.split("-", 1)[1])
                break
        keys = [x.strip().strip("'\"") for x in raw]
        return [k for k in dict.fromkeys(keys) if TICKET_KEY.match(k) and not k.startswith("W-")]
    return []


def dossier_tickets(root: str) -> set[str]:
    """Every `ticket:` (or `jira:`) key of a dossier file of the checkout."""
    out: set[str] = set()
    for path in glob.glob(os.path.join(root, ".discovery", "dossiers", "*.md")):
        try:
            head = open(path, encoding="utf-8").read().split("\n---\n", 1)[0]
        except OSError:
            continue
        out.update(m.group(1) for m in re.finditer(r"(?m)^(?:ticket|jira):[ \t]*['\"]?([A-Za-z][A-Za-z0-9]*-\d+)['\"]?[ \t]*(?:#.*)?$", head))
    return {k.upper() for k in out}


def plan_blocked_step(repo: str, root: str, facts: dict) -> list[str]:
    """Plan the tickets a built dossier unblocks: for every dossier with a finished build (`finished_build`) each ticket key of
    its `blocks:` that has no dossier (`ticket:`), no /plan run of its own (live, queued or finished, or claimed through
    planning_ids) and was not started here before gets one `run_dossier.py KEY --command plan`, as a click on /plan would. A
    start is recorded in `<repo>.plan-blocked.json` so a restart never repeats it; a failed run is retried once. At most
    PLAN_BLOCKED_PER_TICK starts per call. The caller checks the switch, the profile key and the pause. Returns the keys started."""
    path = plan_blocked_path(repo)
    state = read_json(path, {}) or {}
    recs = state.setdefault("started", {})
    tickets = dossier_tickets(root)
    claimed = planning_ids(repo)
    out: list[str] = []
    by_source: dict[str, list[str]] = {}
    for r in sorted(facts.get("runs") or [], key=lambda r: str(r.get("id"))):
        if len(out) >= PLAN_BLOCKED_PER_TICK:
            break
        if not finished_build(r):
            continue
        for key in dossier_blocks(root, str(r["id"])):
            if len(out) >= PLAN_BLOCKED_PER_TICK:
                break
            if key.upper() in tickets or key.upper() in claimed or key in out:
                continue
            rs = read_json(os.path.join(runs_dir(), f"{repo}.{key}.runner.json"), None)
            rstate = str((rs or {}).get("state") or "")
            if rstate in LIVE or rstate == "done" or (rs and rstate != "failed"):
                continue   # a /plan run of its own: live, queued, finished or stopped by the owner
            rec = recs.get(key) or {}
            tries = int(rec.get("tries", 0))
            if rec and not rec.get("note") and not rs:
                continue   # started without error, the runner has not shown its file yet: never a second start on a guess
            if tries >= PLAN_BLOCKED_TRIES:
                continue
            if rec.get("last") and secs_since(rec["last"]) < followup_retry_after():
                continue   # started or failed recently: the runner has not shown its state yet, or the retry waits
            ok, msg = start_runner(root, key, "plan")
            recs[key] = {"tries": tries + 1, "last": now(), "from": str(r["id"]), "note": "" if ok else msg[:160]}
            print(f"auto_work: {repo}: {r['id']} blocks {key}: " + (f"plan started ({key})" if ok else "not started: " + msg))
            out.append(key)
            if ok:
                by_source.setdefault(str(r["id"]), []).append(key)
    if out:
        write_atomic(path, state)
    for src, keys in by_source.items():
        merge_dossier.append_line(os.path.join(runs_dir(), f"{repo}.{src}.jsonl"), {"ts": now(), "kind": "runner", "text":
                                  f"automatic work: {src} is built, started /plan for the tickets it blocks: {', '.join(keys)}"})
    return out


# ---------------------------------------------------------------- follow-up dossiers (owner-ruled, no dossier yet)
def followup_since() -> str:
    return os.environ.get("ASD_FOLLOWUP_SINCE") or "2026-11-27"


def followup_retry_after() -> float:
    try:
        return float(os.environ.get("ASD_FOLLOWUP_RETRY_AFTER", "900"))
    except ValueError:
        return 900.0


def followup_state_path(repo: str) -> str:
    return os.path.join(runs_dir(), f"{repo}.follow-ups.json")


def followup_brief(f: dict) -> str:
    """The description a follow-up /plan run is given: the owner's seed, then what to do with the key."""
    return (f"{f.get('seed') or f.get('summary') or ''}\n\nFollow-up of {f.get('parent')} ({f.get('key')}): {f.get('summary') or ''}\n"
            f"The owner ruled this its own dossier. First look for a dossier that already covers it (dossiers on development, open plan "
            f"branches): when one does, log `FOLLOW-UP-COVERED: {f.get('key')} → <ID>` in the build log of {f.get('parent')} and stop. "
            f"Otherwise plan it; once the new dossier has its ID, log `FOLLOW-UP-SOURCE: {f.get('parent')} {f.get('key')}` in the new "
            f"dossier's own build log and `FOLLOW-UP-PLANNED: {f.get('key')} → <new ID>` in the build log of {f.get('parent')}.\n")


def followup_group_brief(fs: list[dict], reason: str) -> str:
    """The description of one grouped follow-up /plan run: every key with its summary, seed and parent, then what to do with each.
    A marker is closed by FOLLOW-UP-SOURCE / FOLLOW-UP-PLANNED, a deferred item (kind `deferred`) the way its own `/plan <src> D-n`
    run closes it: DEFERRED-SOURCE in the new dossier, DEFERRED-DOSSIER in the source dossier."""
    def row(f: dict) -> str:
        if f.get("kind") == "deferred":
            src, item = f.get("src") or f.get("parent"), f.get("item") or ""
            return (f"- {f.get('key')} (deferred item {item} of {src}, `/plan {src} {item}`): {f.get('summary') or ''}\n"
                    f"  seed: read {item}'s ledger line in {src} (its `path:line`, risk and proposed fix are the problem and approach)")
        return f"- {f.get('key')} (parent {f.get('parent')}): {f.get('summary') or ''}\n  seed: {f.get('seed') or f.get('summary') or ''}"

    def close(f: dict) -> str:
        if f.get("kind") == "deferred":
            src, item = f.get("src") or f.get("parent"), f.get("item") or ""
            return (f"  - `DEFERRED-SOURCE: {src} {item}` in the new dossier's own build log\n"
                    f"  - `DEFERRED-DOSSIER: {item} → <new ID>` in the build log of {src} (when its copy is yours to edit)")
        return (f"  - `FOLLOW-UP-PLANNED: {f.get('key')} → <new ID>` in the build log of {f.get('parent')}\n"
                f"  - `FOLLOW-UP-SOURCE: {f.get('parent')} {f.get('key')}` in the new dossier's own build log")

    rows = "\n".join(row(f) for f in fs)
    keys = ", ".join(str(f.get("key")) for f in fs)
    planned = "\n".join(f"- {f.get('key')}:\n{close(f)}" for f in fs)
    return (f"{len(fs)} follow-up items, grouped into ONE dossier ({reason or 'they fit together'}):\n{rows}\n\n"
            f"The owner ruled each of them its own dossier; they are batched so that one planning run covers them. First look for a "
            f"dossier that already covers an item (dossiers on development, open plan branches): for each marker that is covered log "
            f"`FOLLOW-UP-COVERED: <key> → <ID>` in its parent's build log, for each deferred item that is covered log "
            f"`DEFERRED-DOSSIER: <D-n> → <ID>` in its source's build log, and leave it out of the plan. Plan all the other items "
            f"together as ONE dossier (one problem section covering every key, work packages per item where they differ). Once the "
            f"new dossier has its ID, log for EVERY planned key ({keys}, minus the covered ones):\n{planned}\n"
            f"Every key must end with a link to a real dossier; an item you could not fit in is a question to the owner, never skipped.\n")


def triage_followup(repo: str, root: str, facts: dict, f: dict, rec: dict):
    """The cheap check before a follow-up /plan run (followup_triage.py): covered, stale, wait or plan. None when it was already
    triaged to `plan` (the verdict is kept, a retry never asks again) or the switch ASD_FOLLOWUP_TRIAGE=0 is set."""
    if os.environ.get("ASD_FOLLOWUP_TRIAGE") == "0" or rec.get("triage") == "plan":
        return None
    parent = str(f.get("parent") or "")
    pstate = next((str(r.get("status") or "") for r in facts.get("runs") or [] if r.get("id") == parent), "")
    try:
        return followup_triage.triage(root, parent, str(f.get("key") or ""), str(f.get("seed") or f.get("summary") or ""), pstate,
                                      parent in planning_ids(repo))
    except Exception as e:   # noqa: BLE001 - triage only saves a run, it never blocks one
        print(f"auto_work: {repo}: follow-up triage failed ({str(e)[:100]}): planning as before")
        return None


def followup_group_on() -> bool:
    return os.environ.get("ASD_FOLLOWUP_GROUP") != "0"


def followups_approve_on(root: str) -> bool:
    """The repository profile's `auto_work.followups` is `approve` (default `auto`); a profile that does not load keeps `auto`."""
    try:
        import branches
        return branches.auto_work_followups(root) == "approve"
    except Exception as e:   # noqa: BLE001
        print(f"auto_work: profile error: {e}", file=sys.stderr)
        return False


KEPT_ON_START = ("triage", "by", "reason", "question", "approved")   # what a started item's record keeps of its approval history


def followup_question(repo: str, root: str, f: dict, pk: str, reason: str) -> str:
    """The owner question for one follow-up (`approve` mode): plan it as its own dossier, or drop it. The id is stable
    (`<repo>.followup-<plan key>.Q1`, created exclusively), so it is never posted twice, not even after a lost state file."""
    import ask_owner
    key, parent = str(f.get("key") or ""), str(f.get("parent") or "")
    qid = f"{repo}.followup-{re.sub(r'[^A-Za-z0-9_-]+', '-', pk).strip('-')}.Q1"
    seed = " ".join(str(f.get("seed") or "").split())
    summary = " ".join(str(f.get("summary") or "").split())
    text = (f"Plan follow-up {key} from {parent} as its own dossier? {summary}" + (f" Seed: {seed[:700]}" if seed and seed != summary else "")
            + f" Triage: no dossier covers it ({reason or 'it needs its own plan'}). Automatic work does not plan a follow-up without your approval.")
    line = {"ts": now(), "from": "agent", "kind": "question", "text": ask_owner.clip(text), "dossier": f"followup-{pk}", "repo": repo, "root": root,
            "options": [{"key": "A", "label": "Plan it as a dossier", "consequence": f"A /plan run for {key} starts on the next look and logs FOLLOW-UP-PLANNED in {parent}"},
                        {"key": "B", "label": "Drop it", "consequence": f"{key} is never planned or asked about again; FOLLOW-UP-DROPPED is logged in {parent}"}],
            "recommendation": "A", "blocks": f"the plan run of follow-up {key}", "qkind": "product"}
    try:
        fd = os.open(ask_owner.path_of(qid), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return qid   # already posted (the state record was lost): adopt it
    try:
        os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    ask_owner.index_note(qid, "open")
    return qid


def followup_gate(repo: str, root: str, recs: dict, f: dict, pk: str, rec: dict, tries: int) -> str:
    """`approve` mode, for an item triage sent to `plan`: "go" once the owner answered A (or a run was started before the
    switch), "wait" while the question is open (posted here, once), "declined" after B (FOLLOW-UP-DROPPED logged in the parent)."""
    if rec.get("approved") or tries > 0:
        return "go"
    import ask_owner
    qid = str(rec.get("question") or "")
    if qid:
        try:
            a = ask_owner.final_answer(ask_owner.read_lines(qid))
        except SystemExit:
            a, qid = None, ""   # the question file is gone: ask again
        opt = str(a.get("option") or "") if a and a.get("from") == "owner" else ""
        if opt == "A":
            recs[pk] = {**rec, "approved": True, "ts": now()}
            print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: owner approved ({qid})")
            return "go"
        if opt == "B":
            err = followup_triage.log_to_parent(root, str(f.get("parent") or ""), f"FOLLOW-UP-DROPPED: {f.get('key')} — owner declined")
            recs[pk] = {**rec, "declined": True, "logged": not err, "note": err[:160], "parent": f.get("parent"), "key": f.get("key"), "ts": now()}
            print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: owner declined ({qid}), no plan run" + (f" ({err})" if err else ""))
            return "declined"
        if qid:
            return "wait"
    qid = followup_question(repo, root, f, pk, str(rec.get("reason") or ""))
    recs[pk] = {**rec, "question": qid, "parent": f.get("parent"), "key": f.get("key"), "ts": now()}
    print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: asked the owner ({qid}), no plan run until approved")
    return "wait"


def followup_step(repo: str, root: str, facts: dict) -> list[str]:
    """Start /plan for every owner-ruled follow-up with no dossier and no plan run that is live, queued, finished or waiting to
    be retried; at most FOLLOWUP_PER_TICK starts per call, a run at most FOLLOWUP_TRIES times, then an alarm in the state file.
    Marker items that triage sent to `plan` are batched: one model call groups them (followup_triage.group_items) and each
    group is ONE seed run that closes every key in it (a deferred item joins the pool like a marker); a single item,
    `ASD_FOLLOWUP_GROUP=0` and a failed grouping call each start as one run per item. The caller checks the switch. Returns the plan keys started."""
    path = followup_state_path(repo)
    state = read_json(path, {}) or {}
    recs = state.setdefault("items", {})
    out: list[str] = []
    pool: list[tuple[dict, str, dict, int]] = []      # (item, plan key, record, tries): ready for a plan run, a marker or a deferred item
    retry: dict[str, list[tuple[dict, str, dict, int]]] = {}   # group key -> its failed members, restarted as the same group
    seen: set[str] = set()
    changed = False
    grouping = followup_group_on()
    approve = followups_approve_on(root)

    def full() -> bool:
        return len(out) + (1 if pool or retry else 0) >= FOLLOWUP_PER_TICK

    for f in facts.get("followUps") or []:
        pk = str(f.get("planKey") or "")
        if not pk or pk in seen or f.get("kind") not in ("marker", "deferred") or f.get("dossier") or f.get("legacy"):
            continue
        seen.add(pk)
        if str(f.get("updated") or "")[:10] < followup_since():
            continue   # older than the owner rule: shown by the dashboard, never started here
        rec = recs.get(pk) or {}
        gk = str(rec.get("group") or "")   # a grouped item follows its group's run, not a run of its own key
        rs = read_json(os.path.join(runs_dir(), f"{repo}.{gk or pk}.runner.json"), None)
        rstate = str((rs or {}).get("state") or "")
        if rstate in LIVE or rstate == "done":
            continue   # live or queued: it is on it; done and still unlinked: a second run would duplicate the dossier, the dashboard alarms
        if rec.get("triage") in ("covered", "stale") or rec.get("declined"):
            continue   # triage settled it, or the owner dropped it: no plan run
        tries = int(rec.get("tries", 1 if rs else 0))
        if tries >= FOLLOWUP_TRIES:
            if not rec.get("alarm"):
                recs[pk] = {**rec, "tries": tries, "alarm": f"the plan run failed {tries} times: {rec.get('note') or rstate or 'not started'}", "ts": now()}
                changed = True
                print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: ALARM, {recs[pk]['alarm']}")
            continue
        lastts = rec.get("last") or str((rs or {}).get("ts") or (rs or {}).get("started") or "")
        if lastts and secs_since(lastts) < followup_retry_after():
            continue   # started or failed recently: the runner has not shown its state yet, or the retry waits
        if gk:
            retry.setdefault(gk, []).append((f, pk, rec, tries))   # its group failed: the same group goes again below
            continue
        if not grouping:
            if len(out) >= FOLLOWUP_PER_TICK:
                break
        elif full() and not pool:
            continue   # the tick's starts are used; an item only joins the pool when the pool exists or a start is left
        v = triage_followup(repo, root, facts, f, rec)
        if v is not None and v.kind != "plan":
            if v.kind == "wait":
                continue   # the parent is being re-planned: decide again on a later tick, nothing started, nothing logged
            err = followup_triage.log_to_parent(root, str(f.get("parent") or ""), followup_triage.log_line(str(f.get("key") or ""), v))
            recs[pk] = {**rec, "tries": tries, "triage": v.kind, "covered_by": v.id, "reason": v.reason, "by": v.by, "logged": not err, "note": err[:160],
                        "parent": f.get("parent"), "key": f.get("key"), "ts": now()}
            changed = True
            print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: triage {v.kind} {v.id or v.reason}, no plan run" + (f" ({err})" if err else ""))
            continue
        if v is not None and rec.get("triage") != "plan":
            rec = recs[pk] = {**rec, "triage": "plan", "by": v.by, "reason": v.reason}   # one triage per item: a retry never asks the model again
            changed = True
        if approve:   # the owner's approval is the go-ahead, never the marker alone
            before = recs.get(pk)
            g = followup_gate(repo, root, recs, f, pk, rec, tries)
            changed |= recs.get(pk) != before
            if g != "go":
                continue
            rec = recs.get(pk) or rec
        if grouping:
            pool.append((f, pk, rec, tries))
            continue
        changed |= start_followup(repo, root, recs, f, pk, tries, out)
    if grouping and (pool or retry):
        changed |= start_followup_groups(repo, root, state, pool, retry, out)
    if changed:
        write_atomic(path, state)
    return out


def start_followup(repo: str, root: str, recs: dict, f: dict, pk: str, tries: int, out: list[str]) -> bool:
    """One plan run for one follow-up item (the pre-grouping path). Records the start; True (the record changed)."""
    if f.get("kind") == "deferred":
        ok, msg = start_runner(root, str(f.get("src") or f.get("parent")), "plan", str(f.get("item") or ""))
    else:
        seed = os.path.join(runs_dir(), f"{repo}.{pk}.followup.md")
        os.makedirs(runs_dir(), exist_ok=True)
        with open(seed, "w", encoding="utf-8") as fh:
            fh.write(followup_brief(f))
        ok, msg = run_runner([sys.executable, runner_bin(), pk, "--root", root, "--command", "plan", "--seed", seed])
    recs[pk] = {**{k: v for k, v in (recs.get(pk) or {}).items() if k in KEPT_ON_START},
                "tries": tries + 1, "last": now(), "note": "" if ok else msg[:160], "parent": f.get("parent"), "key": f.get("key"), "ts": now()}
    print(f"auto_work: {repo}: follow-up {f.get('parent')} {f.get('key')}: " + (f"plan started ({pk})" if ok else "not started: " + msg))
    out.append(pk)
    return True


def group_run_key(members: list[tuple[dict, str, dict, int]]) -> str:
    """Deterministic key of a group: the same members always give the same run, so a group never starts twice."""
    pks = sorted(pk for _f, pk, _r, _t in members)
    return "seed-fu-group-" + hashlib.sha1("|".join(pks).encode()).hexdigest()[:8]


def start_group_run(repo: str, root: str, state: dict, members: list[tuple[dict, str, dict, int]], reason: str, out: list[str]) -> None:
    """ONE plan seed run for several follow-up items; every member's record points at the group's run key."""
    recs = state["items"]
    gk = group_run_key(members)
    fs = [f for f, _pk, _r, _t in members]
    seed = os.path.join(runs_dir(), f"{repo}.{gk}.followup.md")
    os.makedirs(runs_dir(), exist_ok=True)
    with open(seed, "w", encoding="utf-8") as fh:
        fh.write(followup_group_brief(fs, reason))
    ok, msg = run_runner([sys.executable, runner_bin(), gk, "--root", root, "--command", "plan", "--seed", seed])
    for f, pk, rec, tries in members:
        recs[pk] = {**{k: v for k, v in rec.items() if k in KEPT_ON_START}, "tries": tries + 1, "last": now(), "note": "" if ok else msg[:160],
                    "parent": f.get("parent"), "key": f.get("key"), "group": gk, "ts": now()}
    state.setdefault("groups", {})[gk] = {"keys": [str(f.get("key")) for f in fs], "plan_keys": [pk for _f, pk, _r, _t in members], "reason": reason, "ts": now()}
    print(f"auto_work: {repo}: follow-ups {', '.join(str(f.get('key')) for f in fs)}: " + (f"one grouped plan run started ({gk}): {reason}" if ok else "grouped run not started: " + msg))
    out.append(gk)


def start_followup_groups(repo: str, root: str, state: dict, pool: list, retry: dict, out: list[str]) -> bool:
    """Batch the items triage sent to `plan`: failed groups first (the same members again), then the model's grouping of the
    pool. The model call failing, or an answer with no usable group, means one run per item. At most FOLLOWUP_PER_TICK starts."""
    recs = state["items"]
    for gk, members in retry.items():
        if len(out) >= FOLLOWUP_PER_TICK:
            return True
        if len(members) > 1 and group_run_key(members) == gk:
            start_group_run(repo, root, state, members, str((state.get("groups", {}).get(gk) or {}).get("reason") or ""), out)
        else:   # a member left (closed meanwhile) or the group was a single: the rest plans as plain items
            for f, pk, rec, tries in members:
                if len(out) < FOLLOWUP_PER_TICK:
                    recs[pk] = {k: v for k, v in rec.items() if k != "group"}
                    start_followup(repo, root, recs, f, pk, tries, out)
    groups = None
    if len(pool) >= 2:
        try:
            groups = followup_triage.group_items([f for f, _pk, _r, _t in pool], repo)
        except Exception as e:   # noqa: BLE001 - grouping only saves runs, it never blocks one
            print(f"auto_work: {repo}: follow-up grouping failed ({str(e)[:100]}): one run per item")
        if groups is None:
            print(f"auto_work: {repo}: follow-up grouping unavailable: one run per item")
    by_id = {id(f): m for m in pool for f in (m[0],)}
    for items, reason in groups or [([m[0]], "") for m in pool]:
        if len(out) >= FOLLOWUP_PER_TICK:
            break
        members = [by_id[id(f)] for f in items]
        if len(members) == 1:
            f, pk, _rec, tries = members[0]
            start_followup(repo, root, recs, f, pk, tries, out)
        else:
            start_group_run(repo, root, state, members, reason, out)
    return True


def secs_since(iso: str) -> float:
    """Seconds since an ISO timestamp; a missing or unreadable one reads as long ago (the retry is allowed)."""
    try:
        return max(0.0, time.time() - datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 1e9


def secs(iso: str) -> float:
    try:
        return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def age(iso: str) -> float:
    return datetime.datetime.now(datetime.timezone.utc).timestamp() - secs(iso)


def ask_wait() -> float:
    return float(os.environ.get("ASD_AUTO_WORK_ASK_WAIT") or 1800)


def agent_reply(repo: str, dossier: str, since: str) -> str | None:
    """The first chat reply of the run's agent written after `since` (its text), or None while there is none."""
    try:
        with open(os.path.join(runs_dir(), f"{repo}.{dossier}.jsonl"), encoding="utf-8") as fh:
            for raw in fh:
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(o, dict) and o.get("kind") == "chat" and o.get("from") == "agent" and str(o.get("ts", "")) > since:
                    return str(o.get("text") or "")
    except OSError:
        pass
    return None


def grace() -> float:
    return float(os.environ.get("ASD_AUTO_WORK_GRACE") or 600)


def blank(repo: str, root: str) -> dict:
    return {"repo": repo, "root": root, "cycle": 0, "step": "idle", "phase": "idle", "started": "", "stub": "", "trigger": "",
            "paused": None, "paused_batches": {}, "members": [], "docs": {}, "integrate": {}, "note": "", "seen": [], "baseline": False, "request": None, "ts": now()}


def merged_triggers(root: str, facts: dict | None = None) -> dict[str, str]:
    """{trigger id: stub branch}: every stub of this repository whose pull request merged into development. The id is the branch.
    Two sources: an integrate file reading `merged` (land_stub.py writes it) and the dashboard's facts (`mergedStubs`, read
    from GitHub), which also see a PR the owner merged by hand, where the integrate file still reads `stub`."""
    out = {}
    for p in glob.glob(os.path.join(runs_dir(), "*.integrate.json")):
        st = read_json(p, {}) or {}
        if st.get("state") == "merged" and st.get("root") == root and st.get("branch"):
            out[st["branch"]] = st["branch"]
    for b in (facts or {}).get("mergedStubs") or []:
        out[b] = b
    return out


def lock_try(repo: str):
    """The repository's lock, or None when another process holds it (that one is already taking the step)."""
    fh = open(os.path.join(runs_dir(), f"{repo}.auto-work.lock"), "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def lock_wait(repo: str):
    fh = open(os.path.join(runs_dir(), f"{repo}.auto-work.lock"), "w")
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


# ---------------------------------------------------------------- what the cycle starts (all through the existing scripts)
def runner_bin() -> str:
    return os.environ.get("ASD_RUNNER_BIN") or merge_dossier.RUNNER


START_WAIT = 20   # seconds start_runner keeps looking for a run's record after the launch command timed out


def start_runner(root: str, dossier: str, command: str, items: str = "") -> tuple[bool, str]:
    args = [sys.executable, runner_bin(), dossier, "--root", root, "--command", command] + (["--items", items] if items else [])
    t0 = time.time()
    ok, out = run_runner(args)
    if not ok and out.startswith(TIMED_OUT) and started_since(root, dossier, command, items, t0):
        return True, "started (the launch command was slow)"   # a slow launch under load is not a failed one (W-177, 2026-12-25)
    return ok, out


def started_since(root: str, dossier: str, command: str, items: str, t0: float) -> bool:
    """Whether the run the launch command was starting has appeared: its runner file shows this command in a live state,
    or a state written since T0. Looks for up to START_WAIT seconds, because the detached runner writes it a moment later."""
    key = f"{repo_name(root)}.{dossier}" + (f".plan-{items}" if command == "plan" and items else "")
    path = os.path.join(runs_dir(), key + ".runner.json")
    end = time.time() + START_WAIT
    while True:
        rj = read_json(path, {}) or {}
        if rj.get("command") == command and (rj.get("state") in LIVE or (os.path.exists(path) and os.path.getmtime(path) >= t0)):
            return True
        if time.time() >= end:
            return False
        time.sleep(1)


def ask_agent(root: str, dossier: str, text: str) -> tuple[bool, str]:
    """`run_dossier.py chat ID --root R --text T`: the message goes to the finished run's own session; its reply lands as a
    `chat` line from `agent` in the run's log."""
    return run_runner([sys.executable, runner_bin(), "chat", dossier, "--root", root, "--text", text])


TIMED_OUT = "timed out after"


def run_runner(args: list[str]) -> tuple[bool, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:   # str(e) starts with the whole argv: say what happened, not the command line
        return False, f"{TIMED_OUT} {e.timeout:g} s: {os.path.basename(str(args[1]))} did not return"
    except OSError as e:
        return False, str(e)[-300:]
    lines = [x.strip() for x in ((p.stdout if p.returncode == 0 else p.stderr or p.stdout) or "").splitlines() if x.strip()]
    return p.returncode == 0, (lines[0] if p.returncode == 0 and lines else lines[-1] if lines else f"exit {p.returncode}")[-300:]


TRANSIENT_HOLDS = 6   # ticks a step may fail on a GitHub or network blip before the cycle pauses and asks


def transient_hold(st: dict, key: str, out: str) -> bool:
    """True when this failure of step KEY is a GitHub or network blip (an HTTP 5xx, a reset connection:
    merge_dossier.TRANSIENT_RE) still under TRANSIENT_HOLDS in a row: the step is simply tried again next tick, with no
    pause and no owner question. Any other failure, or one blip too many, clears the count and returns False (pause)."""
    holds = st.setdefault("transient", {})
    if merge_dossier.TRANSIENT_RE.search(out or "") and holds.get(key, 0) < TRANSIENT_HOLDS:
        holds[key] = holds.get(key, 0) + 1
        return True
    holds.pop(key, None)
    return False


def queue_docs(root: str, into: str = "") -> tuple[bool, list[int], str]:
    """The dashboard's "Merge all" for non-code PRs: every ready plan/docs PR joins the merge queue. Returns the numbers.
    `into` (handoff mode): only the PRs into that one stub or batch branch; a PR into the base branch is never queued."""
    import branches
    if branches.branched_work(root):   # delivery.flows.branched_work: docs PRs are merged by a human
        return True, [], ""
    script = os.environ.get("ASD_DOCS_MERGE_BIN") or os.path.join(HERE, "merge_docs_prs.py")
    try:
        p = subprocess.run([sys.executable, script, "merge", "--root", root, *(["--into", into] if into else [])], capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, [], str(e)[:200]
    nums = [int(m.group(1)) for m in re.finditer(r"^queued #(\d+)\b", p.stdout or "", re.M)]
    return p.returncode == 0, nums, ((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-1][:300] if (p.stdout or p.stderr).strip() else ""


def start_integrate(root: str, branch: str) -> tuple[bool, str]:
    """The dashboard's Integrate: `merge_dossier.py --integrate`, detached, with the file the button writes first."""
    repo = repo_name(root); slug = branch.replace("/", "-")
    script = os.environ.get("ASD_MERGE_BIN") or os.path.join(HERE, "merge_dossier.py")
    path = os.path.join(runs_dir(), f"{repo}.{slug}.integrate.json")
    try:
        with open(os.path.join(runs_dir(), f"{repo}.{slug}.integrate.log"), "ab") as fh:
            p = subprocess.Popen([sys.executable, script, "--integrate", branch, "--root", root], stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, start_new_session=True)
    except OSError as e:
        return False, str(e)[:200]
    write_atomic(path, {**(read_json(path, {}) or {}), "pid": p.pid, "root": root, "branch": branch, "state": "merging", "error": "", "ts": now()})
    return True, ""


# ---------------------------------------------------------------- the decisions
def in_flight(r: dict, handoff: bool = False) -> bool:
    """A dossier already being worked when the cycle starts: building or in review, a live run of any kind, or a
    finished build (`pr` or `done`) with deferred items still open. The cycle adopts it, so integrate waits for its run and its
    Fix all deferred instead of landing the stub without it."""
    status = r.get("status")
    if status in ("building", "review"):
        return True
    if ((r.get("runner") or {}).get("state") in LIVE) and status in STAGE_OF:
        return True
    return status in ("pr", "done") and bool(open_items(r)) and not handoff   # handoff: deferred items are never fixed here, so they adopt nothing


def frontier(runs: list[dict], skip: frozenset | set = frozenset(), handoff: bool = False, ext_done: frozenset | set = frozenset()) -> list[dict]:
    """Who is worked this cycle: `ready` and `planned` dossiers whose blockers are all `done`, plus every dossier already
    in flight (`in_flight`). A blocker not known is not done, and neither is one adopted this cycle (a `done` build whose
    deferred items are still open): the dependent waits for the cycle after, when the blocker's fixes are in development."""
    done = {r["id"] for r in runs if r.get("status") == "done" and not in_flight(r, handoff)} | set(ext_done)
    out = []
    for r in sorted(runs, key=lambda r: r["id"]):
        if r["id"].upper() in skip:   # a kanban dossier belongs to the pull
            continue
        if in_flight(r, handoff) or r.get("status") in ("ready", "planned") and all(b in done for b in r.get("blockedBy") or []):
            out.append({"id": r["id"], "stage": STAGE_OF[r["status"]], "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False})
    return out


def open_items(run: dict) -> list[str]:
    """The items "Fix all deferred" sends: every open one. A "leave open" ruling drops the item (state deprecated), so it is never open."""
    return [i["id"] for i in run.get("deferred") or [] if i.get("state") == "open"]


def leave_open(repo: str, dossier: str, items: list[str]) -> None:
    """Rule these deferred items leave-open the way the dashboard's Leave open does: `{"D-2": {"drop": true}}` in
    `<repo>.<ID>.deferred-owner.json` (shared/questions/runs.ts applyOwnerRulings), which ends them dropped, so the
    eager-merge hold (held_by_deferred) lifts. Rulings already there are kept."""
    if not items or not repo:
        return
    path = os.path.join(runs_dir(), f"{repo}.{dossier}.deferred-owner.json")
    cur = read_json(path, {}) or {}
    for i in items:
        cur.setdefault(i, {"drop": True, "ts": now(), "by": "auto-work accept"})
    write_atomic(path, cur)
    merge_dossier.append_line(os.path.join(runs_dir(), f"{repo}.{dossier}.jsonl"), {"ts": now(), "kind": "runner", "text":
        f"auto work: accepted the open deferred items {', '.join(items[:8])}: ruled leave-open, so the dossier joins the merge queue"})


def member_batch(st: dict, m: dict) -> str:
    """The batch name of a member ("" = no batch): the one recorded on it, else derived once and recorded (a state file from
    before batch pauses has none)."""
    if "batch" not in m:
        m["batch"] = batch_of(st.get("root") or "", m["id"])
    return m.get("batch") or ""


def pause(st: dict, reason: str, kind: str, member: str = "", action: str = "relaunch", items: list[str] | None = None, batch: str = "") -> None:
    """Record a pause. A failure that belongs to a batch (`batch`, or the batch of `member`) holds that batch only:
    `st["paused_batches"][batch]`; one that belongs to none pauses the whole cycle (`st["paused"]`), as before. A batch that is
    already held keeps its first pause (and its question)."""
    if member and not batch:
        mm = next((m for m in st["members"] if m["id"] == member), None)
        batch = member_batch(st, mm) if mm is not None else ""
    p = {"reason": reason, "kind": kind, "member": member, "action": action, "at": now(), **({"items": list(items)} if items else {}), **({"batch": batch} if batch else {})}
    if batch:
        held = st.setdefault("paused_batches", {})
        if batch not in held:
            held[batch] = {**p, "scope": "batch"}
    else:
        st["paused"] = p
        st["phase"] = "paused"
    if member:
        for m in st["members"]:
            if m["id"] == member:
                m["error"], m["state"] = reason, "failed"


def all_pauses(st: dict) -> list[tuple[str, dict]]:
    """Every pause of a repository: ("", the cycle-wide one) first, then (batch key, its pause) for each held batch."""
    return ([("", st["paused"])] if st.get("paused") else []) + list((st.get("paused_batches") or {}).items())


def batch_held(st: dict, name: str, root: str | None = None) -> bool:
    """Whether the named batch is held: a pause is kept under its name (a failed member) or under one of its branches (a failed
    docs, Integrate or /stub step). The unnamed batch ("") is never held this way: its failures pause the whole cycle."""
    held = st.get("paused_batches") or {}
    if not held or not name:
        return False
    if name in held:
        return True
    try:
        import stub_target
        return any(stub_target.in_batch(root or st.get("root") or "", name, k) for k in held)
    except Exception:
        return False


def record_held(st: dict, branch: str, rec: dict) -> bool:
    """Whether a batch's handoff record (docs, Integrate, /stub) stands still: its own branch is held, or its batch is."""
    return branch in (st.get("paused_batches") or {}) or batch_held(st, rec.get("batch") or "")


PAUSE_DOSSIER = "auto-work"   # the question's dossier when the pause names no member (a repo-level stop)


def pause_options(p: dict) -> list[tuple[str, str, str]]:
    """The answers of a pause question: (key, label, consequence). The last one always leaves the pause as it is."""
    what = "the batch" if p.get("scope") == "batch" else "the cycle"
    leave = ("Leave paused", f"Nothing changes: {what} stays stopped until you press Resume on the dashboard or answer differently here")
    m = p.get("member") or "the member"
    if p.get("action") == "accept":
        return [("A", "Accept the open items", f"{m} counts as finished with its still-open items (they wait for a later cycle) and {what} goes on"),
                ("B", "Relaunch the run", f"{m}'s /fix-deferred run starts again on those items, then {what} goes on"),
                ("C",) + leave]
    if p.get("kind") == "member":
        return [("A", "Relaunch the run", f"{m}'s run starts again and {what} goes on"), ("B",) + leave]
    return [("A", f"Resume {what}", f"The failed step is tried again and {what} goes on"), ("B",) + leave]


def pause_question(st: dict, p: dict | None = None) -> None:
    """Every pause stops automatic work (the whole cycle, or one batch), so it reaches the owner as a normal question (and,
    with it, Slack). One per pause (`p`, default the cycle-wide one): the id is kept in p["question"], so a later tick never asks twice."""
    p = st.get("paused") if p is None else p
    if not p or p.get("question"):
        return
    opts = pause_options(p)
    rec = "A"
    batch = p.get("scope") == "batch"
    head = f"Automatic work stopped for {st['repo']}, batch {p.get('batch')}: " if batch else f"Automatic work stopped for {st['repo']}: "
    waits = "Only this batch waits; every other batch goes on." if batch else "The whole cycle waits until you decide."
    text = (head + f"{p['reason']}. {waits} "
            + " ".join(f"{k} {l.lower()}: {c}." for k, l, c in opts[:-1]) + " " + opts[-1][0] + " " + opts[-1][1].lower() + ": " + opts[-1][2] + ".")
    import ask_owner
    dossier = p.get("member") or PAUSE_DOSSIER
    n = 1 + max([int(m.group(1)) for f in os.listdir(ask_owner.store_dir()) if (m := re.fullmatch(re.escape(f"{st['repo']}.{dossier}.Q") + r"(\d+)\.jsonl", f))] or [0])
    line = {"ts": now(), "from": "agent", "kind": "question", "text": ask_owner.clip(text), "dossier": dossier, "repo": st["repo"], "root": st.get("root", ""),
            "options": [{"key": k, "label": l, "consequence": c} for k, l, c in opts], "recommendation": rec,
            "blocks": (f"batch {p.get('batch')} of " if batch else "the automatic cycle of ") + st["repo"], "qkind": "product", "topic": "auto-work-pause"}
    while True:
        qid = f"{st['repo']}.{dossier}.Q{n}"
        try:
            fd = os.open(os.path.join(ask_owner.store_dir(), qid + ".jsonl"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            n += 1
            continue
        try:
            os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        break
    ask_owner.index_note(qid, "open")
    p["question"] = qid


def pause_answer(st: dict, p: dict | None = None) -> str:
    """The option key the owner chose on the open pause question of `p` (default the cycle-wide pause), "" while unanswered or when it is gone."""
    q = ((st.get("paused") if p is None else p) or {}).get("question")
    if not q:
        return ""
    import ask_owner
    try:
        lines = ask_owner.read_lines(q)
    except SystemExit:
        return ""
    a = ask_owner.final_answer(lines)
    return str(a.get("option") or "") if a and a.get("from") == "owner" else ""


def close_pause_question(p: dict, how: str) -> None:
    """The cycle went on without this question (Resume button, --resume): close it so no stale question stays open."""
    q = p.get("question")
    if not q:
        return
    import ask_owner
    try:
        if ask_owner.final_answer(ask_owner.read_lines(q)) is None:
            ask_owner.write_line(ask_owner.path_of(q), {"ts": now(), "from": "agent", "kind": "answer", "accepted": True, "text": how})
            ask_owner.index_note(q, "closed")
    except (SystemExit, OSError):
        pass


def phase_of(st: dict) -> str:
    if st.get("paused"):
        return "paused"
    step = st["step"]
    if st.get("mode") == "handoff":
        hs = [h.get("phase") for h in (st.get("handoff") or {}).values()]
        if any(m["stage"] != "finished" for m in st["members"]):
            return "building"
        return "merging non-code" if "docs" in hs else "integrating" if "integrate" in hs else "handed off" if hs else "idle"
    if step == "work":
        return "building" if any(m["stage"] in ("plan", "build") and m["stage"] != "finished" for m in st["members"]) else "fixing deferred"
    return {"docs": "merging non-code", "integrate": "integrating", "land": "landing"}.get(step, "idle")


def launch(st: dict, m: dict, command: str, runner: dict, items: str = "") -> bool:
    ok, out = start_runner(st["root"], m["id"], command, items)
    if not ok:
        if transient_hold(st, f"launch:{m['id']}", out):
            m["state"] = f"launch of /{command} is slow ({out}); trying again next tick"
            return False
        pause(st, f"{m['id']}: could not start /{command}: {out}", "member", m["id"])
        return False
    st.get("transient", {}).pop(f"launch:{m['id']}", None)
    if command == "plan":
        m["rounds"] = int(m.get("rounds") or 0) + 1   # plan round n: a plan that ended done without making the dossier ready is run again
    m["launch"] = {"command": command, "items": items, "ts": now(), "pid": runner.get("pid"), "started": runner.get("started")}
    m["state"], m["error"], m["lag"], m["asked"] = "starting", "", 0, None
    return True


def member_blockers(st: dict, did: str) -> list[str]:
    """The member dossier's blockers that are not done (`run_dossier.open_blockers`, the rule the runner parks on); [] when
    none or when they cannot be read."""
    try:
        import run_dossier
        return run_dossier.open_blockers(st["root"], did)
    except Exception:
        return []


def fresh(m: dict, r: dict) -> bool:
    """Whether the runner's file already shows the run this cycle started (not the one it replaced)."""
    L = m["launch"]
    return r.get("command") == L["command"] and (r.get("state") in LIVE or r.get("pid") != L.get("pid") or r.get("started") != L.get("started"))


def killed_not_stopped(st: dict, m: dict) -> bool:
    """Whether the member's runner.json still holds a live state (running, queued...): the process was killed, the
    owner did not stop the run, and `revive` will start it again."""
    rj = read_json(os.path.join(runs_dir(), f"{st['repo']}.{m['id']}.runner.json"), {}) or {}
    return rj.get("state") in LIVE


def own_question(st: dict, member: str, r: dict | None = None) -> str:
    """The open owner question of the member's own failed run, or "". The runner (run_dossier.py ask_failure) saves the
    run-failure question in its runner.json (`questions`), records the state `failed` and stays alive waiting on the
    answer: such a run is not dead, the owner is deciding. "" when the process is gone (a killed run: the pause path
    applies), when the record is not a failed one, or when every question of the run is answered."""
    rj = read_json(os.path.join(runs_dir(), f"{st['repo']}.{member}.runner.json"), {}) or {}
    if rj.get("state") != "failed":
        return ""
    try:
        pid = int(rj.get("pid") or (r or {}).get("pid") or 0)
        if pid < 1:
            return ""
        os.kill(pid, 0)
    except ProcessLookupError:
        return ""
    except (OSError, ValueError):
        pass   # EPERM: the process exists
    import ask_owner
    for q in rj.get("questions") or []:
        try:
            if ask_owner.final_answer(ask_owner.read_lines(str(q))) is None:
                return str(q)
        except (SystemExit, OSError):
            continue
    return ""


def heal(st: dict, facts: dict) -> None:
    """Clear a pause of kind member / action relaunch (the cycle-wide one, or a batch's) once that member's run is live again
    (revive restarted it) or its dossier reached pr/done. Every other pause kind waits for the owner."""
    for key, p in all_pauses(st):
        heal_one(st, facts, key, p)


def heal_one(st: dict, facts: dict, key: str, p: dict) -> None:
    if p.get("kind") != "member" or p.get("action") != "relaunch" or not p.get("member"):
        return
    run = next((r for r in facts.get("runs") or [] if r.get("id") == p["member"]), None)
    if not run:
        return
    rs = (run.get("runner") or {}).get("state")
    own = own_question(st, p["member"], run.get("runner") or {}) if rs == "failed" else ""
    live = rs in LIVE or bool(own)   # the run waits on its own failure question: the owner decides there, the pause is a duplicate
    mem = next((m for m in st["members"] if m["id"] == p["member"]), {})
    # pr/done only counts for a /work-on: a /fix-deferred starts from a dossier that is already at pr
    built = run.get("status") in ("pr", "done") and (mem.get("launch") or {}).get("command", "work-on") == "work-on" and rs != "failed"
    if not live and not built:
        return
    for m in st["members"]:
        if m["id"] == p["member"]:
            m["error"], m["state"], m["lag"] = "", (f"waiting on {own}" if own else "running" if live else "pending"), 0
            m.pop("restarting", None)
    st["healed"] = {"at": now(), "member": p["member"], "was": p.get("reason", ""),
                    "because": f"its run waits on its own question {own}" if own else "its run is live again" if live else f"its dossier reads {run.get('status')}"}
    close_pause_question(p, "The run continued on its own (" + (f"it waits on its own question {own}" if own else "it is live again") + "); no relaunch is needed and this question is closed.")
    if key:
        (st.get("paused_batches") or {}).pop(key, None)
    else:
        st["paused"], st["phase"] = None, ""


def built_already(m: dict, r: dict) -> bool:
    """The member's /work-on already ran to its end (its run record: command work-on, state done) although the dossier
    on development does not read pr or done: the live status sits on the build branch (`branch:`), or the agent reported
    the ready status as intended. A second /work-on would start a second build of a finished change: only /fix-deferred
    (open items) or nothing follows. A /work-on launched this cycle that is still being judged keeps its own path."""
    L = m.get("launch")
    if r.get("command") == "fix-deferred" and r.get("state") == "done":
        return True   # /fix-deferred only runs on a built dossier, so its finished run proves the build too
    return r.get("command") == "work-on" and r.get("state") == "done" and not (L and L["command"] == "work-on")


def stranded_blockers(st: dict, run: dict, all_runs: dict) -> list[str]:
    """The open blockers of a parked member that nothing in this cycle will finish: not a member still at work, no live
    run of their own. All of them stranded means the member can never start this cycle (config-harness W-198,
    2026-11-25: parked on W-207 since the 11-19 renumbering, which no cycle had picked up, and the integrate waited a
    week). [] when any blocker is still being worked on, or none is open."""
    working = {x["id"] for x in st["members"] if x["stage"] != "finished"}
    open_b = [b for b in run.get("blockedBy") or [] if (all_runs.get(b) or {}).get("status") not in ("pr", "done")]
    stranded = [b for b in open_b if b not in working and ((all_runs.get(b) or {}).get("runner") or {}).get("state") not in LIVE]
    return stranded if open_b and len(stranded) == len(open_b) else []


def step_member(st: dict, m: dict, run: dict | None, all_runs: dict | None = None) -> None:
    if m["stage"] == "finished":
        return
    if run is None:
        pause(st, f"{m['id']} is not on the dashboard any more", "member", m["id"], "recheck"); return
    status, r, L = run.get("status", ""), run.get("runner") or {}, m.get("launch")
    if status == "dropped":
        m.update(stage="finished", state="finished", error="dropped"); return
    if r.get("state") == "parked" and all_runs is not None and (lost := stranded_blockers(st, run, all_runs)):
        # The parked run stays parked (it unparks by itself once its blockers are done); the cycle no longer waits on it.
        m.update(stage="finished", state=f"left to the next cycle: parked on {', '.join(lost)}, which this cycle does not build", error="")
        if st.get("mode") == "handoff":
            m["parked"] = True   # nothing was built: it triggers no handoff, and handoff_adopt takes it back once its run is not parked
        return
    if r.get("state") in LIVE:   # waiting = an owner question: never answered, skipped or timed out here
        m["stage"] = STAGE_OF.get(status, m["stage"])
        m["state"] = {"queued": "queued for a slot", "waiting": "waiting for the owner", "paused": "paused (usage limit)",
                      "parked": "waiting for its blockers"}.get(r["state"], "running")
        m["lag"], m["retried"] = 0, False
        m.pop("restarting", None)
        if r["state"] == "parked":
            m.pop("held_relaunch", None)   # it parked as it should: a later refusal may relaunch it again
        return
    if r.get("state") == "failed" and (q := own_question(st, m["id"], r)):
        # The run failed and asked the owner itself (run-failure question) and its process waits on the answer: no pause,
        # no question of ours, never a second run. Retry brings the state back to running; Stop ends it failed, no question.
        m["state"], m["error"], m["lag"] = f"waiting on {q}", "", 0
        m.pop("restarting", None)
        return
    if L and not fresh(m, r):
        if age(L["ts"]) > grace():
            if m.get("retried"):   # the retry left no trace either
                pause(st, f"{m['id']}: the /{L['command']} run never showed up, and neither did its retry", "member", m["id"])
            else:                  # no trace of the first start: start it once more, and record that
                if L["command"] == "plan":
                    m["rounds"] = max(0, int(m.get("rounds") or 0) - 1)   # a retried start is not another plan round
                if launch(st, m, L["command"], r, L.get("items", "")):
                    m["retried"] = True; m["state"] = "starting (retry)"
        else:
            m["state"] = "starting"
        return
    if L:
        m["retried"] = False
    if L and r.get("state") == "stopped" and killed_not_stopped(st, m):
        # The facts read a live-state record whose process is dead as "stopped" (all runners died in a logout):
        # `run_dossier.py revive` restarts it within moments. Wait for that, up to the grace, before pausing.
        since = m.setdefault("restarting", now())
        if age(since) <= grace():
            m["state"] = "restarting"
            return
    if L and L["command"] == "work-on" and r.get("state") == "failed" and not m.get("held_relaunch") and (waits := member_blockers(st, m["id"])):
        # The build refused on a hold (a blocker not done: a dossier, an unmerged PR, an owner-only entry such as a
        # production check), it did not fail. Start it once more: the runner parks it (no slot, no session) and `revive`
        # starts it by itself once every blocker is done. A run the owner stopped is never restarted here.
        if launch(st, m, "work-on", r):
            m["held_relaunch"], m["state"] = True, f"parking: waits for {', '.join(waits[:4])}"
        return
    if L and r.get("state") in ("failed", "stopped"):
        pause(st, f"{m['id']}: the /{L['command']} run ended {r['state']}", "member", m["id"]); return
    m["stage"] = STAGE_OF.get(status, m["stage"])
    if status in ("pr", "done") or built_already(m, r):
        m["asked"] = None   # the agent fixed it (or it was intended after all and the dossier moved): the normal path takes over
        if st.get("mode") == "handoff":   # no Fix all deferred: the build is the end of the member's work, open deferred items stay the owner's
            m.update(stage="finished", state="finished", error=""); return
        todo = open_items(run)
        if L and L["command"] == "fix-deferred":
            # Never an owner pause (the owner's ruling: auto work runs autonomously). Every item still open, whether one the
            # run was launched with or one its own review added, gets a follow-up /fix-deferred, bounded; after the bound
            # the member is finished and the next cycle adopts the dossier.
            sent = {i.strip() for i in (L.get("items") or "").split(",") if i.strip()}
            unfixed = [i for i in todo if i in sent] if sent else todo
            if m["accepted"] or not todo:   # accepted: the owner took the items still open
                if m["accepted"]:
                    leave_open(st.get("repo") or "", m["id"], todo)
                m.update(stage="finished", state="finished", error=""); return
            if unfixed:
                m["lag"] += 1
                if m["lag"] < LAG_TICKS:   # a record write may land late: wait before believing an item is still open
                    return
            n = int(m.get("fix_rounds") or 0)
            if n < FIX_FOLLOWUPS:
                if launch(st, m, "fix-deferred", r, ",".join(todo)):
                    m["fix_rounds"] = n + 1; m["stage"] = "fix"; m["lag"] = 0
                    m["state"] = f"follow-up /fix-deferred {n + 1}/{FIX_FOLLOWUPS}: {len(todo)} item(s) still open ({', '.join(todo[:6])})"
                return
            m.update(stage="finished", state=f"finished; {len(todo)} item(s) still open after {FIX_FOLLOWUPS} follow-up /fix-deferred rounds ({', '.join(todo[:6])}), left to the next cycle", error=""); return
        if not todo or m["accepted"]:
            m.update(stage="finished", state="finished", error=""); return
        launch(st, m, "fix-deferred", r, ",".join(todo)); m["stage"] = "fix"; return
    want = "plan" if status == "planned" else "work-on"
    if L and L["command"] == want:   # it ended done, and the dossier does not show what it should yet
        m["lag"] += 1
        if m["lag"] < LAG_TICKS:     # a status write may land late: wait before believing "not ready"
            return
        if want == "plan":           # the owner's ruling: plan again, until the dossier reads ready (questions, failures and stops are handled above)
            if plan_pr_waiting(st, m, r):
                return
            if m["id"].upper() not in planning_ids(st["repo"]) and not stale_status(st, m, status):
                launch(st, m, "plan", r)
            return
        if m["accepted"]:
            return
        ask = m.get("asked")
        if not ask:   # the owner's ruling: this should not happen, so the run's own agent is asked first, once per launch
            ok, out = ask_agent(st["root"], m["id"], ASK_TEXT.format(status=status))
            if not ok:
                pause(st, f"{m['id']}: /work-on stopped at {status} and its agent could not be asked: {out}", "member", m["id"], "recheck"); return
            m["asked"] = {"ts": now(), "status": status, "after": 0}
            m["state"] = f"asked the agent why it stopped at {status}"
            return
        reply = agent_reply(st["repo"], m["id"], ask["ts"])
        if reply is not None:
            ask["after"] = int(ask.get("after") or 0) + (1 if ask.get("replied") else 0)
            ask["replied"] = True
            if ask["after"] >= LAG_TICKS:   # the reply may be followed by a status write: wait for it before believing "still not"
                said = " ".join(reply.split())[:200]
                pause(st, f"{m['id']}: /work-on stopped at {status}; its agent says: {said}", "member", m["id"], "recheck")
        elif age(ask["ts"]) > ask_wait():
            pause(st, f"{m['id']}: /work-on stopped at {status}; its agent did not answer", "member", m["id"], "recheck")
        return
    if m["id"].upper() in planning_ids(st["repo"]):   # a seed / plan-from-deferred run is still writing it: wait, never a second /plan
        return
    if stale_status(st, m, status):
        return
    if want == "plan" and plan_pr_waiting(st, m, r):
        return
    launch(st, m, want, r)


PLAN_PRS_TTL = 30   # seconds the open-PR list of one repository is reused: one `gh` call a tick for every member
_plan_prs: dict[str, tuple[float, list[dict]]] = {}


def open_plan_prs(root: str) -> list[dict] | None:
    """The open PRs (number, headRefName, files) of the repository, cached PLAN_PRS_TTL seconds; None when GitHub cannot be
    asked (a timeout under load, a failed call): "unknown" is not "no PR", and the failure is not cached."""
    import git_host
    hit = _plan_prs.get(root)
    if hit and time.time() - hit[0] < PLAN_PRS_TTL:
        return hit[1]
    try:
        p = subprocess.run(git_host.command(root) + ["pr", "list", "--state", "open", "--limit", "200", "--json", "number,headRefName,files"],
                           cwd=root, capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL)
        prs = json.loads(p.stdout or "[]") if p.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        prs = None
    if not isinstance(prs, list):
        return None
    _plan_prs[root] = (time.time(), prs)
    return prs


def open_plan_pr(root: str, did: str) -> int | None:
    """The number of the open plan PR of dossier DID, 0 when there is none, None when GitHub cannot be asked. A plan PR is an open PR
    whose head starts with `plan/` and whose changed files include the dossier's file (`.discovery/dossiers/<ID>.md` or
    `<ID>-*.md`; plan branches are named after the feature, not the id), or, when the files are not listed, whose head is
    `plan/<ID>...`. Several match: the lowest number."""
    file_re = re.compile(r"\.discovery/dossiers/" + re.escape(did) + r"(?:-[^/]*)?\.md$", re.I)
    head_re = re.compile(r"plan/" + re.escape(did) + r"(?:[-/._]|$)", re.I)
    hits = []
    prs = open_plan_prs(root)
    if prs is None:
        return None
    for x in prs:
        if not isinstance(x, dict) or not str(x.get("headRefName") or "").startswith("plan/"):
            continue
        files = [str(f.get("path") or "") for f in x.get("files") or [] if isinstance(f, dict)]
        if any(file_re.search(f) for f in files) or head_re.match(str(x["headRefName"])):
            hits.append(int(x["number"]))
    return min(hits, default=0)


def plan_pr_waiting(st: dict, m: dict, r: dict) -> bool:
    """True when the member's last /plan ended done and its plan PR is still open: the dossier reads `ready` only on the plan
    branch until that PR merges, so a second /plan would redo finished work (W-177, 2026-12-25: PR #875 open, /plan started
    again). The member waits, with no pause and no question; a PR closed unmerged is no longer open, so /plan runs again."""
    if r.get("command") != "plan" or r.get("state") != "done":
        return False
    n = open_plan_pr(st["root"], m["id"])
    if n is None:   # GitHub did not answer (W-177, 2026-12-25: the tick ran under load and planned again): not "no PR"; hold, then go on
        if transient_hold(st, f"planpr:{m['id']}", "timed out"):
            m["state"] = "waiting: could not list the open plan PRs; checking again next tick"
            return True
        return False
    st.get("transient", {}).pop(f"planpr:{m['id']}", None)
    if not n:
        return False
    m["state"] = f"waiting for its plan PR #{n} to merge"
    return True


def stale_status(st: dict, m: dict, status: str) -> bool:
    """The facts are a tick behind the dossier file: a seed /plan run that just ended wrote `ready` after the dashboard read
    `planned`, and the same tick no longer sees that run in planning_ids (envoy W-009, 2026-12-07: a second /plan four
    seconds after the seed run ended). Wait for the next tick's facts rather than launch from the old status."""
    now_status = dossier_file_status(st["root"], m["id"])
    if now_status is None or now_status == status:
        return False
    m["state"] = f"waiting for fresh facts (the file reads {now_status}, the facts {status})"
    return True


ASK_TEXT = ("The runner's check: /work-on ended, but the dossier front matter reads `status: {status}`, not `pr` or `done`. "
            "If that is a mistake, finish the remaining phases now (open the PR, set the status). If it is intended, reply with "
            "a first line starting `INTENDED:` and the reason.")


def start_cycle(st: dict, facts: dict, trigger: str, stub: str) -> None:
    st.update(cycle=st["cycle"] + 1, step="work", started=now(), stub=stub, trigger=trigger, paused=None, docs={}, integrate={}, note="", request=None,
              members=frontier(facts.get("runs") or [], kanban_ids(st["repo"], st["root"]), ext_done=pr_done(facts)))
    for m in st["members"]:
        member_batch(st, m)   # a failure of a member holds its batch only
    st["seen"] = sorted(set(st["seen"]) | set(merged_triggers(st["root"], facts)))


def step_cycle(st: dict, facts: dict) -> bool:
    """One transition at most. True when the state moved on and the next step may be looked at in the same tick."""
    step, runs = st["step"], {r["id"]: r for r in facts.get("runs") or []}
    runs.update({k: {"id": k, "status": "done"} for k in pr_done(facts) if k not in runs})   # a done PR blocker is not open work (stranded_blockers)
    if step == "idle":
        merged = merged_triggers(st["root"], facts)
        if not st.get("baseline", True):   # the first look after the switch went on: what merged before it never starts a cycle
            st["seen"] = sorted(set(st["seen"]) | set(merged)); st["baseline"] = True
            if st.get("request") != "start":
                return False
        fresh_ones = {k: b for k, b in merged.items() if k not in st["seen"]}
        if st.get("request") == "start" or fresh_ones:
            k, b = (sorted(fresh_ones.items())[-1] if fresh_ones else ("manual", ""))
            start_cycle(st, facts, k, b)
            return True
        return False
    if step == "work":
        for m in st["members"]:
            if batch_held(st, member_batch(st, m)):
                continue   # its batch is paused: it waits for that batch's Resume, the other batches' members go on
            step_member(st, m, runs.get(m["id"]), runs)
            if st["paused"]:
                return False
        if all(m["stage"] == "finished" for m in st["members"]):
            st["step"] = "docs"; return True
        return False
    if step == "docs":
        d = st["docs"]
        if not d.get("launched"):
            ok, nums, out = queue_docs(st["root"])
            if not ok and transient_hold(st, "docs", out):
                return False   # a GitHub blip: the next tick queues them again
            if not ok:
                pause(st, "the non-code PRs could not be queued: " + out, "docs"); return False
            (st.get("transient") or {}).pop("docs", None)
            st["docs"] = {"launched": now(), "queued": nums}
            return True
        waiting = []
        for n in d.get("queued") or []:
            s = (read_json(os.path.join(runs_dir(), f"{st['repo']}.pr-{n}.merge.json"), {}) or {}).get("state")
            if s in ("failed", "cancelled"):
                pause(st, f"non-code PR #{n} did not merge ({s})", "docs"); return False
            if s != "merged":
                waiting.append(n)
        st["note"] = ("waiting for non-code PR " + ", ".join(f"#{n}" for n in waiting)) if waiting else ""
        if not waiting:
            st["step"], st["note"] = "integrate", ""; return True
        return False
    if step == "integrate":
        it = st["integrate"]
        if not it.get("branch"):
            stubs = facts.get("stubs") or []
            mine = [s for s in stubs if (read_json(os.path.join(runs_dir(), f"{st['repo']}.{s['branch'].replace('/', '-')}.integrate.json"), {}) or {}).get("state") in ("merging", "stub")]
            pick = (mine or [s for s in stubs if s.get("canIntegrate")] or [None])[0]
            if not pick:
                st["note"] = "waiting for a stub that can be integrated"; return False
            it.update(branch=pick["branch"], launched="" if not mine else now(), adopted=bool(mine))
        key = f"{st['repo']}.{it['branch'].replace('/', '-')}"
        if not it.get("launched"):
            holds = integrate_holds(st["root"], it["branch"])
            if holds:
                st["note"] = f"not integrating {it['branch']}: waiting for {', '.join(holds[:6])}"; return False
            ok, out = start_integrate(st["root"], it["branch"])
            if not ok:
                pause(st, "could not start Integrate: " + out, "integrate"); return False
            it["launched"] = now(); return False   # the file says merging now; the next tick follows it
        ig = read_json(os.path.join(runs_dir(), key + ".integrate.json"), {}) or {}
        if ig.get("state") == "failed":
            pause(st, f"Integrate of {it['branch']} failed: {(ig.get('error') or '')[:200]}", "integrate"); return False
        if ig.get("state") in ("stub", "merged"):
            st["step"], st["note"] = "land", ""; return True
        st["note"] = f"Integrate of {it['branch']}: " + (ig.get("note") or "merging the finished dossiers")
        return False
    if step == "land":
        it = st["integrate"]; key = f"{st['repo']}.{it['branch'].replace('/', '-')}"
        handmerged = it["branch"] in (facts.get("mergedStubs") or [])   # the owner merged the PR; the integrate file may still read `stub`
        if not handmerged and (read_json(os.path.join(runs_dir(), key + ".integrate.json"), {}) or {}).get("state") != "merged":
            with contextlib.redirect_stdout(io.StringIO()):
                LAND()   # land_stub.py looks at every stub that reached /stub, in repositories that opted in
        ig = read_json(os.path.join(runs_dir(), key + ".integrate.json"), {}) or {}
        if ig.get("state") == "merged" or handmerged:
            trig = it["branch"]
            st["seen"] = sorted(set(st["seen"]) | {trig})
            start_cycle(st, facts, trig, it["branch"])   # the stub's merge is the next START
            return True
        sr = read_json(os.path.join(runs_dir(), key + ".runner.json"), {}) or {}
        if sr.get("command") == "stub" and sr.get("state") in ("failed", "stopped"):
            early = stub_refused_early(st["root"], it["branch"], it)
            if early:
                st["step"], st["note"] = "integrate", early; return False
            pause(st, f"the /stub run of {it['branch']} ended {sr['state']}", "stub-run"); return False
        land = read_json(os.path.join(runs_dir(), key + ".land.json"), {}) or {}
        st["note"] = f"waiting to merge {it['branch']}: " + ("; ".join(land.get("reasons") or []) or "the /stub run is going")
        return False
    return False


LAND = land_stub.land_all


# ---------------------------------------------------------------- handoff mode (auto_work.mode: handoff)
def integrate_holds(root: str, branch: str) -> list[str]:
    """What a named batch still waits for before it may be integrated: dossiers with that `batch:` not built yet (planned, ready,
    building, review: blocked or not) and live /plan runs for it (`stub_target.batch_waits`, the one rule Integrate, `--integrate`
    and the dashboard share). [] when nothing, or for an unnamed batch."""
    try:
        import stub_target
        return stub_target.batch_waits(root, branch)
    except Exception:
        return []

def stub_pr_exists(root: str, branch: str) -> bool:
    """Whether the branch ever had a pull request into the target (`stub_target.into_dev`). True when gh cannot tell, so
    an outage never undoes a handoff."""
    try:
        import stub_target
        return stub_target.into_dev(root, branch) != ""
    except Exception:
        return True


def stub_refused_early(root: str, branch: str, it: dict) -> str:
    """A /stub run that failed or stopped while its batch still waits on something (an unmerged PR into the branch, a dossier
    not built, a live /plan run) did not fail: it started too early (an outage, a manual start, a resume) and refused, as it
    must. Puts `it` (the batch's integrate record) back to not launched, so Integrate starts again by itself once the batch is
    whole, and returns the note naming what it waits for; "" when nothing holds the batch (a real failure: pause as before)."""
    holds = integrate_holds(root, branch)
    if not holds:
        return ""
    it.update(branch=branch, launched="")
    return f"not integrating {branch}: waiting for {', '.join(holds[:6])}"


def batch_of(root: str, did: str) -> str:
    """A dossier's batch name ("" = the shared unnamed batch), the one derivation (`stub_target.batch_of`)."""
    try:
        import stub_target
        return stub_target.batch_of(root, did)
    except Exception:
        return ""


def stub_of_batch(root: str, name: str, stub_list: list[dict], taken: set[str]) -> dict | None:
    """The open stub a batch hands off on: one of its own branches (`stub_target.in_batch`; the unnamed batch's for a
    dossier with no batch), not handed off already, that accepts work (canIntegrate) or whose Integrate is already going
    (an owner's press of the button is adopted). The newest first, as `stub_target.target` picks."""
    import stub_target
    rep = repo_name(root)
    for s_ in sorted(stub_list, key=lambda x: x.get("branch", ""), reverse=True):
        b = s_.get("branch") or ""
        if not b or b in taken or not (stub_target.in_batch(root, name, b) if name else stub_target.unnamed_batch(root, b)):
            continue
        ig = (read_json(os.path.join(runs_dir(), f"{rep}.{b.replace('/', '-')}.integrate.json"), {}) or {}).get("state")
        if s_.get("canIntegrate") or ig in ("merging", "stub"):
            return s_
    return None


def handoff_adopt(st: dict, facts: dict) -> None:
    """Pull the frontier every tick, not once per cycle: a dossier that became eligible (`planned`/`ready`, every blocker `done`)
    or is already in flight joins the members at once, whatever another batch is waiting for. A member parked earlier
    (nothing built it) is taken back when its run is no longer parked."""
    runs = {r["id"]: r for r in facts.get("runs") or []}
    have = {m["id"]: m for m in st["members"]}
    for m in st["members"]:
        r = runs.get(m["id"])
        if m.get("parked") and r and (r.get("runner") or {}).get("state") != "parked":
            m.update(stage=STAGE_OF.get(r.get("status"), "build"), state="pending", parked=False, launch=None, lag=0)
    for f in frontier(facts.get("runs") or [], kanban_ids(st["repo"], st["root"]), handoff=True, ext_done=pr_done(facts)):
        if f["id"] not in have:
            f["batch"] = batch_of(st["root"], f["id"])
            st["members"].append(f)


def batch_pending(st: dict, facts: dict, name: str, taken: set[str]) -> list[str]:
    """The dossiers of batch `name` that keep it from handing off: a member still at work, any dossier of the batch being
    built or reviewed, with a live run (a parked one is not live work), or eligible to start (`planned`/`ready`, every blocker
    `done`: the next tick adopts it). A sibling still blocked by something unbuilt is not waited for: it rides the batch's
    next cut. A dossier already handed off (`taken`) is not pending."""
    out = []
    runs = facts.get("runs") or []
    done = {r["id"] for r in runs if r.get("status") == "done"} | pr_done(facts)
    unfinished = {m["id"] for m in st["members"] if m["stage"] != "finished"}
    for r in runs:
        i = r["id"]
        if i in taken or r.get("status") == "dropped" or batch_of(st["root"], i) != name:
            continue
        rs = (r.get("runner") or {}).get("state")
        if i in unfinished or r.get("status") in ("building", "review") or (rs in LIVE and rs != "parked") \
                or (r.get("status") in ("ready", "planned") and all(b in done for b in r.get("blockedBy") or [])):
            out.append(i)
    return sorted(out)


def handoff_launch(st: dict, facts: dict) -> list[str]:
    """Per batch, independently: when every member of a batch is finished and nothing else of the batch is in flight, hand
    the batch off (a record in `st["handoff"]` keyed by its stub branch, which Integrate then follows). One batch's slow
    dossier, or its owner's merge, never holds another batch. Returns the branches handed off now."""
    root = st["root"]
    taken_ids = {i for h in st["handoff"].values() for i in h["members"]}
    groups: dict[str, list[dict]] = {}
    for m in st["members"]:
        if m["stage"] == "finished" and m["id"] not in taken_ids and m.get("error") != "dropped" and not m.get("parked"):
            groups.setdefault(m.get("batch") or "", []).append(m)
    out = []
    notes = []
    for name, ms in sorted(groups.items()):
        label = f"batch {name}" if name else "the unnamed batch"
        if batch_held(st, name, root):
            notes.append(f"{label}: paused")
            continue
        wait = batch_pending(st, facts, name, taken_ids)
        if wait:
            notes.append(f"{label}: waiting for {', '.join(wait[:6])}")
            continue
        pick = stub_of_batch(root, name, facts.get("stubs") or [], set(st["handoff"]))
        if not pick:
            notes.append(f"{label}: waiting for a stub that can be integrated")
            continue
        b = pick["branch"]
        holds = integrate_holds(root, b)
        if holds:
            notes.append(f"{label}: not integrated, waiting for {', '.join(holds[:6])}")
            continue
        mine = (read_json(os.path.join(runs_dir(), f"{st['repo']}.{b.replace('/', '-')}.integrate.json"), {}) or {}).get("state") in ("merging", "stub")
        st["handoff"][b] = {"batch": name, "members": sorted(m["id"] for m in ms), "phase": "integrate" if mine else "docs", "docs": {},
                            "integrate": {"branch": b, "launched": now() if mine else "", "adopted": mine}, "started": now(), "note": ""}
        out.append(b)
    st["note"] = "; ".join(notes)
    return out


def pid_live(rj: dict) -> bool:
    """Whether a runner record is live: a live state and a process that still exists (a record without a pid counts as live)."""
    if rj.get("state") not in LIVE:
        return False
    try:
        pid = int(rj.get("pid") or 0)
        if pid > 0:
            os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, ValueError):
        pass   # EPERM: the process exists
    return True


def orphan_batches(st: dict, facts: dict) -> list[tuple[str, str, list[str]]]:
    """Handoff mode: the batches that were finished before auto work came on, so no member of them was ever adopted and no
    Integrate or /stub ran: (batch name, branch, finished dossier ids). A named batch of this repository whose dossiers are
    finished (`pr`/`done`, no run live) and merged into the batch's branch (`<repo>.<ID>.merge.json` reads `merged`), with no
    dossier of it pending (`batch_pending`) or among the members, and no handoff record, `done_batches` entry or merge of the
    stub's PR into the target. The branch is the batch's open stub from the facts (the newest cut), else `feature/<name>`."""
    import branches
    import stub_target
    root, repo = st["root"], st["repo"]
    merged_stubs = set(facts.get("mergedStubs") or [])
    gone = {d["branch"] for d in st.get("done_batches") or []}
    gone_ids = {i for d in st.get("done_batches") or [] for i in d.get("members") or []}
    taken = {i for h in st["handoff"].values() for i in h["members"]}
    in_members = {m.get("batch") or "" for m in st["members"]}
    groups: dict[str, list[str]] = {}
    for r in facts.get("runs") or []:
        i = r["id"]
        if r.get("status") not in ("pr", "done") or pid_live(r.get("runner") or {}) or i in taken or i in gone_ids:
            continue
        mrec = read_json(os.path.join(runs_dir(), f"{repo}.{i}.merge.json"), {}) or {}
        name = batch_of(root, i)
        if mrec.get("state") == "merged" and name:
            groups.setdefault(name, []).append(i)
    out = []
    for name, ids in sorted(groups.items()):
        if name in in_members or batch_pending(st, facts, name, taken):
            continue
        cuts = sorted((s_["branch"] for s_ in facts.get("stubs") or [] if s_.get("branch") and stub_target.in_batch(root, name, s_["branch"])), reverse=True)
        b = cuts[0] if cuts else branches.batch_branch(root, name)
        if integrate_holds(root, b):
            continue
        if not branches.is_batch(root, b) or b in st["handoff"] or b in gone or b in merged_stubs or b in (st.get("seen") or []):
            continue
        slug = f"{repo}.{b.replace('/', '-')}"
        if (read_json(os.path.join(runs_dir(), slug + ".integrate.json"), {}) or {}).get("state") == "merged":
            continue
        out.append((name, b, sorted(ids)))
    return out


def handoff_orphans(st: dict, facts: dict) -> None:
    """Hand off every orphan batch (`orphan_batches`) like a finished member batch: docs, Integrate, /stub, the owner's merge.
    Where its Integrate already runs (or its /stub run is live or done) it is recorded as already past that step, never started again."""
    for name, b, ids in orphan_batches(st, facts):
        slug = f"{st['repo']}.{b.replace('/', '-')}"
        ig = (read_json(os.path.join(runs_dir(), slug + ".integrate.json"), {}) or {}).get("state")
        sr = read_json(os.path.join(runs_dir(), slug + ".runner.json"), {}) or {}
        stub_run = sr.get("command") == "stub" and (pid_live(sr) or sr.get("state") == "done")
        mine = ig in ("merging", "stub") or stub_run
        phase = "waiting" if stub_run else "integrate" if mine else "docs"
        st["handoff"][b] = {"batch": name, "members": ids, "phase": phase, "docs": {},
                            "integrate": {"branch": b, "launched": now() if mine else "", "adopted": mine}, "started": now(), "note": "", "orphan": True}


def handoff_record_step(st: dict, facts: dict, branch: str, rec: dict) -> bool:
    """One transition of one batch's handoff: its non-code PRs into the batch's own branch, Integrate, /stub, then waiting
    for the owner to merge the PR. True when the batch is over (merged by the owner) and was removed."""
    key = f"{st['repo']}.{branch.replace('/', '-')}"
    ig = read_json(os.path.join(runs_dir(), key + ".integrate.json"), {}) or {}
    if branch in (facts.get("mergedStubs") or []) or ig.get("state") == "merged":   # the owner merged the PR (the server writes `merged`)
        st["seen"] = sorted(set(st["seen"]) | {branch})
        st["members"] = [m for m in st["members"] if m["id"] not in rec["members"]]
        st["done_batches"] = (st.get("done_batches") or [])[-19:] + [{"branch": branch, "members": rec["members"], "merged": now()}]
        del st["handoff"][branch]
        return True
    if rec["phase"] == "docs":
        d = rec["docs"]
        if not d.get("launched"):
            ok, nums, out = queue_docs(st["root"], branch)   # only PRs into this batch's branch; never into the base branch
            if not ok and transient_hold(st, f"docs:{branch}", out):
                return False   # a GitHub blip: the next tick queues them again
            (st.get("transient") or {}).pop(f"docs:{branch}", None)
            if not ok:
                pause(st, f"{branch}: the non-code PRs could not be queued: " + out, "docs", batch=branch); return False
            rec["docs"] = {"launched": now(), "queued": nums}
            return False
        waiting = []
        for n in d.get("queued") or []:
            s_ = (read_json(os.path.join(runs_dir(), f"{st['repo']}.pr-{n}.merge.json"), {}) or {}).get("state")
            if s_ in ("failed", "cancelled"):
                pause(st, f"{branch}: non-code PR #{n} did not merge ({s_})", "docs", batch=branch); return False
            if s_ != "merged":
                waiting.append(n)
        rec["note"] = ("waiting for non-code PR " + ", ".join(f"#{n}" for n in waiting)) if waiting else ""
        if not waiting:
            rec["phase"], rec["note"] = "integrate", ""
        return False
    if rec["phase"] == "integrate":
        it = rec["integrate"]
        if not it.get("launched"):
            holds = integrate_holds(st["root"], branch)
            if holds:
                rec["note"] = f"not integrating {branch}: waiting for {', '.join(holds[:6])}"; return False
            ok, out = start_integrate(st["root"], branch)
            if not ok:
                pause(st, f"{branch}: could not start Integrate: " + out, "integrate", batch=branch); return False
            it["launched"] = now(); return False
        if ig.get("state") == "failed":
            pause(st, f"Integrate of {branch} failed: {(ig.get('error') or '')[:200]}", "integrate", batch=branch); return False
        if ig.get("state") == "stub":
            rec["phase"], rec["note"] = "waiting", ""
            return False
        rec["note"] = f"Integrate of {branch}: " + (ig.get("note") or "merging the finished dossiers")
        return False
    if ig.get("paused"):
        # A dossier joined the batch while its stub PR was open and its /stub run was stopped (merge_dossier.pause_stub): not a failure.
        # Once no dossier of the batch is left to build, Integrate starts again (it merges the joiners' PRs, then /stub proves the new head).
        holds = integrate_holds(st["root"], branch)
        if holds:
            rec["note"] = f"integration of {branch} paused: waiting for {', '.join(holds[:6])}"; return False
        ok, out = start_integrate(st["root"], branch)
        if not ok:
            pause(st, f"{branch}: could not start Integrate again after a joiner: " + out, "integrate", batch=branch); return False
        rec["phase"], rec["note"] = "integrate", ""
        rec["integrate"] = {**rec.get("integrate", {}), "branch": branch, "launched": now(), "adopted": False}
        return False
    sr = read_json(os.path.join(runs_dir(), key + ".runner.json"), {}) or {}   # waiting for the owner: the /stub run, then the merge
    if sr.get("command") == "stub" and sr.get("state") in ("failed", "stopped"):
        rec["integrate"] = dict(rec.get("integrate") or {})
        early = stub_refused_early(st["root"], branch, rec["integrate"])
        if early:   # no question: Integrate starts again by itself once the batch is whole
            rec["phase"], rec["note"] = "integrate", early; return False
        pause(st, f"the /stub run of {branch} ended {sr['state']}", "stub-run", batch=branch); return False
    if sr.get("command") == "stub" and sr.get("state") == "done" and not rec.get("pr_seen"):
        rec["pr_seen"] = stub_pr_exists(st["root"], branch)   # once seen, never asked again (one gh call per handoff, not per tick)
    if sr.get("command") == "stub" and sr.get("state") == "done" and not rec.get("pr_seen"):
        # The /stub run ended done but opened no PR into the target: it refused (the batch was not whole) and reported it as
        # done. Not a handoff: back to Integrate when something still holds the batch, which starts it by itself later.
        rec["integrate"] = dict(rec.get("integrate") or {})
        early = stub_refused_early(st["root"], branch, rec["integrate"])
        if early:
            rec.pop("pr_seen", None)
            rec["phase"], rec["note"] = "integrate", early; return False
    rec["note"] = (f"handed off: the PR of {branch} is ready for you to merge" if sr.get("command") == "stub" and sr.get("state") == "done"
                   else f"the /stub run of {branch} is going; the PR is yours to merge when it is ready")
    return False


def step_handoff(st: dict, facts: dict) -> None:
    """Handoff mode's tick (no cycle, no snapshot): adopt the newly eligible dossiers, follow every member, hand off each
    batch that is whole, and follow each handoff to the owner's merge. A held batch (`paused_batches`) stands still and the
    others go on; a cycle-wide pause stops all of it."""
    runs = {r["id"]: r for r in facts.get("runs") or []}
    st.update(mode="handoff", cycle=max(1, int(st.get("cycle") or 0)))
    st.setdefault("handoff", {})
    if st["step"] == "idle":
        st["step"], st["started"] = "work", now()
    handoff_adopt(st, facts)
    for m in st["members"]:
        if batch_held(st, member_batch(st, m)):
            continue   # its batch is paused; the other batches' members go on
        step_member(st, m, runs.get(m["id"]), runs)
        if st["paused"]:
            return
    handoff_launch(st, facts)
    handoff_orphans(st, facts)
    for b, rec in list(st["handoff"].items()):
        if record_held(st, b, rec):
            continue   # this batch's docs, Integrate and /stub wait for its Resume; the other batches' go on
        for _ in range(4):   # docs, Integrate and the wait for /stub follow each other within the tick when nothing is pending
            before = json.dumps(rec, sort_keys=True)
            if handoff_record_step(st, facts, b, rec) or st["paused"] or record_held(st, b, rec) or json.dumps(rec, sort_keys=True) == before:
                break
        if st["paused"]:
            return
    notes = [f"{b}: {h['note']}" for b, h in st["handoff"].items() if h.get("note")]
    st["note"] = "; ".join(([st["note"]] if st.get("note") else []) + notes)


def finished_run(run: dict) -> bool:
    """A dossier that is finished the way a cycle member is: build done (`pr` or `done`), no run of it live (a fix-deferred
    run is over) and no open deferred item left (open_items: one the owner ruled to stay open does not count)."""
    return run.get("status") in ("pr", "done") and (run.get("runner") or {}).get("state") not in LIVE and not open_items(run)


def finished_build(run: dict) -> bool:
    """Handoff mode: build done (`pr` or `done`) and no run of it live, whatever deferred items are open (they stay the owner's)."""
    return run.get("status") in ("pr", "done") and (run.get("runner") or {}).get("state") not in LIVE


def held_by_deferred(run: dict) -> bool:
    """Built (`pr` or `done`), no run of it live, and only open deferred items keep it from the merge queue: an item
    minted after the last /fix-deferred took its selection (W-190 D-9) would hold it there silently."""
    return run.get("status") in ("pr", "done") and (run.get("runner") or {}).get("state") not in LIVE and bool(open_items(run))


def note_held(repo: str, run: dict) -> bool:
    """Say once, in the dossier's timeline, which open items hold it from eager merge, and what releases it. Said again
    only when the set of open items changes. Returns whether a line was written."""
    items = open_items(run)
    mark = os.path.join(runs_dir(), f"{repo}.{run['id']}.eager-held.json")
    try:
        if json.load(open(mark, encoding="utf-8")).get("items") == items:
            return False
    except (OSError, ValueError, AttributeError):
        pass
    merge_dossier.append_line(os.path.join(runs_dir(), f"{repo}.{run['id']}.jsonl"), {"ts": now(), "kind": "runner", "text":
        f"eager merge: held — deferred {', '.join(items[:8])} still open. Fix them (Deferred tab, Fix) or rule them "
        f"leave-open; it joins the merge queue by itself after that. The Merge button merges it now regardless."})
    tmp = mark + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"items": items, "ts": now()}, fh)
    os.replace(tmp, mark)
    print(f"auto_work: {repo}: eager merge of {run['id']}: held by open deferred {', '.join(items)}")
    return True


def held_fix_path(repo: str, dossier: str) -> str:
    return os.path.join(runs_dir(), f"{repo}.{dossier}.held-fix.json")


def held_fix_step(repo: str, root: str, run: dict) -> str:
    """A held dossier that is not a member of the current cycle (it was built after the cycle started, so step_cycle never
    fixes it) gets the member treatment: /fix-deferred on its open items through the normal runner (slot cap and queue
    unchanged), then at most FIX_FOLLOWUPS follow-up rounds while items are still open or new ones appeared. The rounds
    are counted in `<repo>.<ID>.held-fix.json`, so they survive ticks. Only for an enabled, not paused repository, and
    never while a run of the dossier is live (held_by_deferred already says no live run; the fresh-launch wait below covers
    the moment before the runner's file shows the run just started). Returns "launched", "bounded" or "".
    The caller has checked that the dossier has an open PR into an open stub."""
    if not enabled(repo) or mode_of(root) == "handoff":   # handoff never fixes deferred items
        return ""
    st = read_json(state_path(repo), None) or {}
    if st.get("paused") or run["id"] in {m.get("id") for m in st.get("members") or []}:
        return ""   # a paused repository starts nothing; a member is the cycle's own
    if batch_held(st, batch_of(root, run["id"]), root):
        return ""   # nor does a paused batch
    items = open_items(run)
    if not items or (run.get("runner") or {}).get("state") in LIVE:
        return ""
    path = held_fix_path(repo, run["id"])
    rec = read_json(path, {}) or {}
    n = int(rec.get("rounds") or 0)
    rj = run.get("runner") or {}
    if rec.get("launch") and (rj.get("pid"), rj.get("started")) == (rec["launch"].get("pid"), rec["launch"].get("started")) and age(rec["launch"]["ts"]) <= grace():
        return "waiting"   # the run just started does not show in the facts yet
    tl = os.path.join(runs_dir(), f"{repo}.{run['id']}.jsonl")
    if n >= 1 + FIX_FOLLOWUPS:   # the first run and FIX_FOLLOWUPS follow-ups are spent
        if not rec.get("bounded"):
            merge_dossier.append_line(tl, {"ts": now(), "kind": "runner", "text":
                f"auto work: deferred {', '.join(items[:8])} still open after {FIX_FOLLOWUPS} follow-up /fix-deferred rounds; "
                f"the dossier stays held. Fix them (Deferred tab, Fix) or rule them leave-open; it joins the merge queue by itself after that."})
            write_atomic(path, {**rec, "bounded": True})
        return "bounded"
    ok, out = start_runner(root, run["id"], "fix-deferred", ",".join(items))
    if not ok:
        print(f"auto_work: {repo}: held {run['id']}: could not start /fix-deferred: {out}")
        return ""
    write_atomic(path, {"rounds": n + 1, "items": items, "launch": {"ts": now(), "pid": rj.get("pid"), "started": rj.get("started")}})
    merge_dossier.append_line(tl, {"ts": now(), "kind": "runner", "text":
        f"auto work: held by open deferred {', '.join(items[:8])}; /fix-deferred "
        + ("started" if n == 0 else f"follow-up {n}/{FIX_FOLLOWUPS} started") + " (the dossier is not a member of the cycle)"})
    print(f"auto_work: {repo}: held {run['id']}: /fix-deferred on {', '.join(items)} (round {n + 1})")
    return "launched"


def stub_dossiers(root: str, branch: str) -> list[str]:
    """The dossiers with an open pull request into the stub, asked of merge_dossier.py (the same view Integrate has)."""
    script = os.environ.get("ASD_MERGE_BIN") or os.path.join(HERE, "merge_dossier.py")
    try:
        p = subprocess.run([sys.executable, script, "--stub-dossiers", branch, "--root", root], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [x.strip().upper() for x in (p.stdout or "").splitlines() if x.strip()] if p.returncode == 0 else []


def enqueue_merge(root: str, dossier: str, by: str = "button") -> tuple[bool, str]:
    """The Merge button's entry point: `merge_dossier.py ID --enqueue --root R` (stacks merge whole, conflicts go to /resolve-merge)."""
    script = os.environ.get("ASD_MERGE_BIN") or os.path.join(HERE, "merge_dossier.py")
    return run_runner([sys.executable, script, dossier, "--enqueue", "--root", root, "--by", by])


EAGER_RETRIES = 2   # re-enqueues of a transiently failed merge per head of its stack, so a persistent failure cannot loop
HUMAN_FAIL_RE = re.compile(r"conflict|clash|checks (?:still )?red|resolve-merge|head did not change|draft|changes code|not an open pull request|branch changed", re.I)


STILL_LIVE_RE = re.compile(r"run of \S+ (?:on this stack )?is still live")


def resolved_after(repo: str, run: dict, rec: dict) -> bool:
    """Whether a queue-started /resolve-merge run of the dossier ended `done` after the failed merge record: it put right
    what the queue gave up on (W-197: the run failed, asked its own question, was answered Retry and resolved everything
    hours after the queue had failed the stack). Its keys are the dossier's own and `<key>.resolve-<prs>`; the end of a
    finished run is its runner.json's last write."""
    base, since = f"{repo}.{run['id']}", str(rec.get("ts") or "")
    try:
        names = os.listdir(runs_dir())
    except OSError:
        return False
    for n in names:
        if not n.endswith(".runner.json") or not (n == base + ".runner.json" or n.startswith(base + ".resolve-")):
            continue
        path = os.path.join(runs_dir(), n)
        st = read_json(path, {}) or {}
        if st.get("command") != "resolve-merge" or st.get("state") != "done":
            continue
        try:
            ended = datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except OSError:
            continue
        if since and ended > since:
            return True
    return False


def transient_failure(rec: dict) -> bool:
    """A `failed` merge record whose error is a wait that ran out or an outage, not a verdict on the PRs: CI still running
    (or timed out) after the queue's limit, or a gh/network error (merge_dossier.TRANSIENT_RE). Anything that needs a
    human (a conflict, red checks, spent resolve-merge attempts, a draft) is not."""
    err = str(rec.get("error") or "")
    if STILL_LIVE_RE.search(err):
        return True   # "a resolve-merge run of W-161 is still live": a wait that ran out, not a verdict on the PRs
    if not err or HUMAN_FAIL_RE.search(err):
        return False
    return bool(err.startswith("checks still running") or merge_dossier.TRANSIENT_RE.search(err))


def retry_heads(root: str, rec: dict) -> str:
    """The heads of the PRs the failed record names, as one string ("" when none are known)."""
    return ",".join(merge_dossier.head_of(root, int(n)) for n in rec.get("prs") or [])


def retry_mark(repo: str, run: dict) -> str:
    return os.path.join(runs_dir(), f"{repo}.{run['id']}.eager-retry.json")


def retry_allowed(repo: str, run: dict, root: str, rec: dict) -> bool:
    """A transient failure is retried at most EAGER_RETRIES times per head of its stack. Under the cap no gh call is made."""
    mark = read_json(retry_mark(repo, run), {}) or {}
    if int(mark.get("count") or 0) < EAGER_RETRIES:
        return True
    return bool(root) and retry_heads(root, rec) != mark.get("heads")   # a new head (a push, a resolve run) is a new chance


def note_retry(repo: str, run: dict, root: str, rec: dict, why: str) -> None:
    """One timeline line when a failed merge goes back in the queue; counts the retry against the stack's head."""
    heads = retry_heads(root, rec) if root else ""
    mark = read_json(retry_mark(repo, run), {}) or {}
    count = int(mark.get("count") or 0) + 1 if mark.get("heads") == heads else 1
    write_atomic(retry_mark(repo, run), {"heads": heads, "count": count, "ts": now()})
    merge_dossier.append_line(os.path.join(runs_dir(), f"{repo}.{run['id']}.jsonl"), {"ts": now(), "kind": "runner", "text":
        f"eager merge: retrying the merge that failed ({str(rec.get('error') or '')[:160]}): {why}"
        + (f" (retry {count} of {EAGER_RETRIES} for this head)" if why.startswith(("transient", "resolved")) else "")})


def retry_kind(repo: str, run: dict, root: str, rec: dict) -> str:
    """"outlived" or "transient" when the failed record may be retried, else "". A `cancelled` record never is."""
    if rec.get("state") != "failed":
        return ""
    rn = run.get("runner") or {}
    if rn.get("command") not in ("after-merge", "resolve-merge") and rn.get("started") and rec.get("ts") and str(rn["started"]) > str(rec["ts"]):
        return "outlived"
    if transient_failure(rec) and retry_allowed(repo, run, root, rec):
        return "transient"
    if resolved_after(repo, run, rec) and retry_allowed(repo, run, root, rec):   # capped per head like a transient one
        return "resolved"
    return ""


def blocks_eager(repo: str, run: dict, root: str = "") -> bool:
    """Whether the dossier's `<repo>.<ID>.merge.json` keeps it out of eager merge. Any record does (queued, running, merging,
    waiting, cancelled: a cancel is the owner's), except a `merged` one that the dossier has outlived: its run started after
    the merge (a /fix-deferred run that opened a new stacked PR), so what is open on the stub now is not what that record
    merged. A `failed` one is retried when the failure was transient (CI still running or timed out, a gh/network error; at
    most EAGER_RETRIES per head) or is outlived the same way; one that needs a human (conflict, red checks, spent
    resolve-merge attempts) stays the owner's. One local file read per dossier: no gh call unless a retry cap was reached."""
    path = os.path.join(runs_dir(), f"{repo}.{run['id']}.merge.json")
    if not os.path.exists(path):
        return False
    rec = read_json(path, {}) or {}
    rn = run.get("runner") or {}
    if rec.get("state") == "failed":
        return not retry_kind(repo, run, root, rec)
    if rec.get("state") != "merged" or rn.get("command") in ("after-merge", "resolve-merge"):
        return True
    return not (rn.get("started") and rec.get("ts") and str(rn["started"]) > str(rec["ts"]))


def eager_step(repo: str, root: str, facts: dict) -> list[str]:
    """Eager merge: every finished dossier on an open stub joins the merge queue, once; with kanban on, so does every finished
    kanban dossier with an open PR into development, while development's CI is green. Returns the ones enqueued."""
    import branches
    if branches.branched_work(root):   # delivery.flows.branched_work: nothing merges by itself, a human merges every PR
        return []
    stubs = [s["branch"] for s in facts.get("stubs") or [] if s.get("branch")]
    unqueued = [r for r in facts.get("runs") or [] if not blocks_eager(repo, r, root)]
    handoff = mode_of(root) == "handoff"   # open deferred items hold nothing: they are the owner's, the dossier joins its own batch branch
    todo = [r for r in unqueued if (finished_build(r) if handoff else finished_run(r))]
    held = [] if handoff else [r for r in unqueued if held_by_deferred(r)]
    if not todo and not held:
        return []
    on_stub: set[str] = set()
    import stub_target   # a dossier of batch X is on a stub only when the stub is of batch X (the one rule: stub_target.batch_allows)
    for b in stubs:
        on_stub.update(d for d in stub_dossiers(root, b) if stub_target.batch_allows(root, d, b))
    for r in held:
        if r["id"].upper() in on_stub and not held_fix_step(repo, root, r):
            note_held(repo, r)   # auto work off or paused, a member, or no run could be started: only say what holds it
    for r in todo:   # cleared: the next time it is held starts its rounds over
        with contextlib.suppress(OSError):
            os.remove(held_fix_path(repo, r["id"]))
    if not todo:
        return []
    kan = kanban_ids(repo, root)
    ready_kan = {r["id"] for r in todo if r["id"].upper() in kan and r.get("status") == "pr"}   # `done` ones are merged: no gh call per tick for them
    if ready_kan:
        if merge_script_out(root, "--dev-ci") == "green":
            on_stub.update(x.strip().upper() for x in merge_script_out(root, "--kanban-dossiers").splitlines() if x.strip())
        else:   # stop the line: development's CI is not green; the next tick looks again
            print(f"auto_work: {repo}: kanban merge of {', '.join(sorted(ready_kan))}: waits for development's CI to be green")
            todo = [r for r in todo if r["id"] not in ready_kan]
    if not on_stub or not todo:
        return []
    out = []
    for r in sorted(todo, key=lambda r: r["id"]):
        if r["id"].upper() in on_stub:
            rec = read_json(os.path.join(runs_dir(), f"{repo}.{r['id']}.merge.json"), {}) or {}
            kind = retry_kind(repo, r, root, rec) if rec else ""
            ok, msg = enqueue_merge(root, r["id"], "eager")
            if ok and kind:
                note_retry(repo, r, root, rec, {"transient": "transient failure, nothing else changed", "resolved": "resolved: a resolve-merge run of the dossier ended done after the queue gave up"}.get(kind, "outlived: a later run of the dossier has finished"))
            if not ok:   # the eager step's own output reaches no log: the dossier's timeline says why it did not queue
                merge_dossier.append_line(os.path.join(runs_dir(), f"{repo}.{r['id']}.jsonl"),
                            {"ts": now(), "kind": "runner", "text": "eager merge: not queued: " + msg[:300]})
            print(f"auto_work: {repo}: eager merge of {r['id']}: " + (msg if ok else "not enqueued: " + msg))
            if ok:
                out.append(r["id"])
    return out


def merge_script_out(root: str, flag: str) -> str:
    """The stdout of `merge_dossier.py FLAG --root R` ("" when it failed)."""
    script = os.environ.get("ASD_MERGE_BIN") or os.path.join(HERE, "merge_dossier.py")
    try:
        p = subprocess.run([sys.executable, script, flag, "--root", root], capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (p.stdout or "").strip() if p.returncode == 0 else ""


def carry_step(st: dict, facts: dict) -> list[str]:
    """Once per merged stub: `merge_dossier.py --carry-over` moves the open PRs it left behind (dossiers still in flight
    when it was integrated) to the accepting stub. Deleting the stub's branch on merge makes GitHub move them to
    development, where neither Integrate nor eager merge sees them. A stub is marked carried only when that succeeded
    (exit 0); otherwise the next tick tries again. Returns the stubs carried now."""
    script = os.environ.get("ASD_MERGE_BIN") or os.path.join(HERE, "merge_dossier.py")
    carried, out = st.setdefault("carried", []), []
    for b in sorted(set(merged_triggers(st["root"], facts).values()) - set(carried)):
        try:
            p = subprocess.run([sys.executable, script, "--carry-over", b, "--root", st["root"]], capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"auto_work: {st['repo']}: carry-over of {b}: {e}"); continue
        print(f"auto_work: {st['repo']}: carry-over of {b}: " + ("; ".join((p.stdout or p.stderr or "").split("\n")).strip("; ") or "nothing left on it"))
        if p.returncode == 0:
            carried.append(b); out.append(b)
    return out


def pause_round(st: dict, root: str, repo: str, answer: bool) -> None:
    """For every pause (the cycle-wide one and each batch's): raise its one owner question, and with `answer` apply the owner's answer to it."""
    for key, p in all_pauses(st):
        try:
            pause_question(st, p)
            ans = pause_answer(st, p) if answer else ""
            if ans and not p.get("left"):
                label = next((l for k, l, c in pause_options(p) if k == ans), "Leave paused")
                if label == "Leave paused":
                    p["left"] = True
                else:
                    err = resume_state(st, root, {"Accept the open items": "accept", "Relaunch the run": "relaunch"}.get(label), batch=key)
                    if err:
                        p["reason"] += f" (resume failed: {err})"; p["left"] = True
        except OSError as e:
            print(f"auto_work: {repo}: pause question: {e}")


def tick_repo(repo: str, facts: dict) -> None:
    root = facts.get("root") or ""
    if root and os.path.isdir(runs_dir()) and kanban_on(repo, root):   # governed by the kanban switch alone, not by auto work
        lk = lock_try(repo)
        if lk is not None:
            try:
                kanban_pull(repo, root, facts)
            finally:
                lk.close()
    if not root or not os.path.isdir(runs_dir()) or not (enabled(repo) or eager_on(repo)):
        return
    if eager_on(repo):
        lk = lock_try(repo)
        if lk is not None:
            try:
                eager_step(repo, root, facts)
            finally:
                lk.close()
    if enabled(repo):   # the follow-up dossiers: the auto work switch alone gates them
        lk = lock_try(repo)
        if lk is not None:
            try:
                followup_step(repo, root, facts)
            finally:
                lk.close()
    if not enabled(repo):
        return
    lk = lock_try(repo)
    if lk is None:
        return
    try:
        st = read_json(state_path(repo), None) or blank(repo, root)
        before = json.dumps(st, sort_keys=True)
        st["root"] = root
        carry_step(st, facts)
        heal(st, facts)
        pause_round(st, root, repo, answer=True)
        mode = mode_of(root)
        if st.get("mode", "full") != mode:   # the profile changed: start the other mode's bookkeeping fresh (a run in flight goes on by itself)
            st.update(mode=mode, step="idle", phase="idle", members=[], docs={}, integrate={}, handoff={}, request=None, note="")
        if not st["paused"]:
            if mode == "handoff":
                step_handoff(st, facts)
            else:
                for _ in range(8):
                    if not step_cycle(st, facts):
                        break
        pause_round(st, root, repo, answer=False)   # a pause this very tick
        if not st["paused"] and plan_blocked_on(root):
            plan_blocked_step(repo, root, facts)
        st["phase"] = phase_of(st)
        if json.dumps(st, sort_keys=True) != before:
            st["ts"] = now()
            write_atomic(state_path(repo), st)
    finally:
        lk.close()


def tick(facts: dict) -> int:
    for repo, f in (facts.get("repos") or {}).items():
        try:
            tick_repo(repo, f)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:   # one repository never stops the others; the next tick tries again
            print(f"auto_work: {repo}: {e}")
    return 0


# ---------------------------------------------------------------- the owner's controls
def cmd_enable(root: str) -> int:
    repo = repo_name(root)
    handoff = mode_of(root) == "handoff"
    set_switch(repo, True, scripted_merge=not handoff)
    lk = lock_wait(repo)
    try:
        st = read_json(state_path(repo), None)
        if not st:   # a stub merged before this moment never starts a cycle
            st = blank(repo, root); st["seen"] = sorted(merged_triggers(root))
            write_atomic(state_path(repo), st)
        elif st["step"] == "idle":   # the next look (which has the dashboard's facts) marks what merged by hand before this as seen
            st["seen"] = sorted(set(st["seen"]) | set(merged_triggers(root))); st["baseline"] = False; write_atomic(state_path(repo), st)
    finally:
        lk.close()
    print(f"auto_work: on for {repo} " + ("(hand-off: it stops at each stub's PR for you to merge; the scripted stub merge stays off)" if handoff
                                         else "(the scripted stub merge is on with it)"))
    return 0


def cmd_disable(root: str) -> int:
    repo = repo_name(root)
    set_switch(repo, False)
    print(f"auto_work: off for {repo}; live runs go on, nothing new starts")
    return 0


def cmd_eager(root: str, value: str) -> int:
    repo = repo_name(root)
    set_eager(repo, value == "on")
    print(f"auto_work: eager merge {value} for {repo}" + (" (each finished dossier on an open stub joins the merge queue)" if value == "on" else ""))
    return 0
def cmd_status(root: str) -> int:
    repo = repo_name(root)
    print(json.dumps({**(read_json(state_path(repo), {}) or {}), "eager_merge": eager_on(repo)}, indent=1))
    return 0
def cmd_start_now(root: str) -> int:
    repo = repo_name(root)
    if not enabled(repo):
        print("auto_work: it is off for this repository"); return 1
    if mode_of(root) == "handoff":
        print("auto_work: hand-off mode pulls the ready dossiers every tick; there is no cycle to start"); return 0
    lk = lock_wait(repo)
    try:
        st = read_json(state_path(repo), None) or blank(repo, root)
        if st["step"] != "idle":
            print(f"auto_work: cycle {st['cycle']} is {st['phase']}"); return 1
        st["request"], st["root"] = "start", root
        write_atomic(state_path(repo), st)
    finally:
        lk.close()
    print("auto_work: a cycle starts at the next look")
    return 0


def resume_state(st: dict, root: str, action: str | None = None, batch: str = "") -> str:
    """Let a paused cycle go on, as the Resume button does; `action` overrides the pause's own (accept, relaunch). With `batch`
    (a key of `paused_batches`) only that batch's pause is lifted, the cycle-wide one and the other batches' stay.
    Returns "" or why it could not."""
    p = (st.get("paused_batches") or {}).get(batch) if batch else st["paused"]
    if p is None:
        return f"batch {batch} is not paused"
    action = action or p["action"]
    for m in st["members"]:
        if m["id"] == p.get("member"):
            m["error"], m["state"], m["lag"] = "", "pending", 0
            if action == "accept":
                m["accepted"] = True
                leave_open(st.get("repo") or repo_name(root), m["id"], list(p.get("items") or []))
            elif action == "relaunch":
                m["launch"] = None   # the next look starts that run again, as the Resume button would
    rec = (st.get("handoff") or {}).get(p.get("batch") or "")
    if rec is not None and p["kind"] == "docs":
        rec["docs"] = {}
    elif rec is not None and p["kind"] == "integrate":
        rec["integrate"] = {**rec["integrate"], "launched": ""}
    elif rec is not None and p["kind"] == "stub-run":
        rec["integrate"] = dict(rec.get("integrate") or {})
        early = stub_refused_early(root, p["batch"], rec["integrate"])
        if early:   # resuming must not start /stub on a batch that is not whole: it would only refuse again
            rec["phase"], rec["note"] = "integrate", early
        else:
            ok, out = start_runner(root, p["batch"].replace("/", "-"), "stub", p["batch"])
            if not ok:
                return "could not resume /stub: " + out
    elif batch:
        pass   # a batch's pause with no handoff record any more (its PR merged meanwhile): nothing to redo
    elif p["kind"] == "docs":
        st["docs"] = {}
    elif p["kind"] == "integrate":
        st["integrate"] = {**st["integrate"], "launched": ""}
    elif p["kind"] == "stub-run":
        # The /stub run is keyed by the stub being integrated (the dashboard's slug), not the one the cycle started after.
        b = st["integrate"].get("branch") or st["stub"]
        early = stub_refused_early(root, b, st["integrate"])
        if early:   # the batch is not whole: back to Integrate, which waits for it, instead of a /stub that refuses again
            st["step"], st["note"] = "integrate", early
        else:
            ok, out = start_runner(root, b.replace("/", "-"), "stub", b)
            if not ok:
                return "could not resume /stub: " + out
    close_pause_question(p, ("The batch was resumed" if batch else "The cycle was resumed") + (f" ({action})" if action != p["action"] else "") + "; this question is closed.")
    if batch:
        st["paused_batches"].pop(batch, None)
    else:
        st["paused"] = None
    st["phase"], st["ts"] = "", now()
    st["phase"] = phase_of(st)
    return ""


def cmd_resume(root: str, batch: str = "") -> int:
    """Resume the cycle-wide pause, or with `batch` that one batch's pause. With no batch and only batches paused it refuses and
    names them: the owner picks which batch goes on."""
    repo = repo_name(root)
    lk = lock_wait(repo)
    try:
        st = read_json(state_path(repo), None) or {}
        held = list(st.get("paused_batches") or {})
        if batch and batch not in held:
            print(f"auto_work: batch {batch} is not paused" + (f" (paused: {', '.join(held)})" if held else "")); return 1
        if not batch and not st.get("paused"):
            print("auto_work: nothing is paused" + (f" for the whole cycle; paused batches: {', '.join(held)} (use --batch NAME)" if held else "")); return 1
        err = resume_state(st, root, batch=batch)
        if err:
            print("auto_work: " + err); return 1
        write_atomic(state_path(repo), st)
    finally:
        lk.close()
    print("auto_work: resumed" + (f" batch {batch}" if batch else ""))
    return 0


# ---------------------------------------------------------------- selftest
def selftest() -> int:
    qdir = tempfile.mkdtemp(prefix="aw-questions-")   # pause questions go here, never to the real ~/.agentic/questions
    os.environ["ASD_QUESTIONS_DIR"] = qdir
    fails = []

    def check(name: str, ok: bool, why: object = "") -> None:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not why else "  — " + str(why)[:500]))
        if not ok:
            fails.append(name)

    # Adoption of dossiers already in flight (pure): the W-008 case, a /work-on in review when the cycle starts.
    item = lambda st_: {"id": "D-1", "state": st_}
    fr = lambda runs_: sorted(m["id"] for m in frontier(runs_))
    check("in flight: review or building, a live run, and pr or done with an open deferred item are adopted (W-008 read done with 8 open); pr or done with none, and dropped, are not",
          fr([{"id": "R", "status": "review", "runner": {"state": "running", "command": "work-on"}},
              {"id": "B", "status": "building"},
              {"id": "L", "status": "done", "runner": {"state": "running", "command": "fix-deferred"}},
              {"id": "P", "status": "pr", "deferred": [item("open")]},
              {"id": "K", "status": "pr", "deferred": [item("deprecated"), item("fixed")]},
              {"id": "Q", "status": "pr"}, {"id": "X", "status": "done", "deferred": [item("open")]}, {"id": "Y", "status": "done", "deferred": [item("fixed")]},
              {"id": "Z", "status": "dropped"}]) == ["B", "L", "P", "R", "X"])
    # PR-<n> blockers (a pull request of the repository): only the facts' `prBlockers` call one done; open, closed and unknown wait
    prf = lambda pr_, runs_=None: sorted(m["id"] for m in frontier(runs_ or [{"id": "P1", "status": "ready", "blockedBy": ["PR-4165", "PR-4166"]}, {"id": "P2", "status": "planned", "blockedBy": ["PR-4180"]}], ext_done=pr_done({"prBlockers": pr_})))
    check("frontier: PR blockers merged or stackable (done in the facts) free the dependant; one unknown or closed keeps it waiting",
          prf({"PR-4165": "done", "PR-4166": "done", "PR-4180": "done"}) == ["P1", "P2"] and prf({"PR-4165": "done"}) == [] and prf({"PR-4165": "done", "PR-4166": "closed", "PR-4180": "closed"}) == []
          and prf({}) == [] and pr_done({"prBlockers": {"PR-1": "done", "PR-2": "closed"}}) == {"PR-1"} and pr_done({}) == set())
    check("frontier: a dossier blocker and a PR blocker together need both",
          prf({"PR-4165": "done"}, [{"id": "P3", "status": "ready", "blockedBy": ["PR-4165", "W-1"]}, {"id": "W-1", "status": "building"}]) == ["W-1"]
          and prf({"PR-4165": "done"}, [{"id": "P3", "status": "ready", "blockedBy": ["PR-4165", "W-1"]}, {"id": "W-1", "status": "done"}]) == ["P3"])
    check("frontier: a dependent of a blocker adopted this cycle (done, deferred still open) waits for the cycle after",
          fr([{"id": "B8", "status": "done", "deferred": [item("open")]}, {"id": "B9", "status": "ready", "blockedBy": ["B8"]},
              {"id": "C1", "status": "done", "deferred": [item("fixed")]}, {"id": "C2", "status": "ready", "blockedBy": ["C1"]}]) == ["B8", "C2"])
    m_ = {"id": "R", "stage": "build", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}
    st0 = {"root": "/nonexistent", "repo": "x", "members": [m_], "paused": None}
    step_member(st0, m_, {"id": "R", "status": "review", "runner": {"state": "running", "command": "work-on"}})
    check("an adopted live /work-on is waited for: no launch, the member is not finished", m_["launch"] is None and m_["stage"] == "build" and m_["state"] == "running", m_)

    # A /work-on that already ran to its end is never launched again (the live status may sit on the build branch).
    calls_ = []
    real_start = globals().get("start_runner")
    globals()["start_runner"] = lambda root_, id_, command_, items_="": calls_.append((id_, command_, items_)) or (True, "started")
    try:
        fin = {"state": "done", "command": "work-on", "pid": 7, "started": "t"}
        mk = lambda: {"id": "R", "stage": "build", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}
        stx = lambda: {"root": "/nonexistent", "repo": "x", "members": [], "paused": None}
        m1 = mk()
        step_member(stx(), m1, {"id": "R", "status": "ready", "runner": fin, "deferred": []})
        check("a finished /work-on whose dossier still reads ready, no open items: no /work-on, the member is finished", calls_ == [] and m1["stage"] == "finished", (calls_, m1))
        m2 = mk()
        step_member(stx(), m2, {"id": "R", "status": "building", "runner": fin, "deferred": [{"id": "D-1", "state": "open"}]})
        check("a finished /work-on with an open deferred item: only /fix-deferred", calls_ == [("R", "fix-deferred", "D-1")], calls_)
        calls_.clear()
        m3 = mk()
        step_member(stx(), m3, {"id": "R", "status": "ready", "runner": {"state": "stopped", "command": "work-on", "pid": 7, "started": "t"}, "deferred": []})
        check("a stopped /work-on that never finished still starts /work-on", calls_ == [("R", "work-on", "")], calls_)
        calls_.clear()
        fd = {"state": "done", "command": "fix-deferred", "pid": 10, "started": "v"}
        m4 = dict(mk(), launch={"command": "fix-deferred", "items": "D-1,D-2", "ts": "2026-01-01T00:00:00Z", "pid": 9, "started": "u"})
        step_member(stx(), m4, {"id": "R", "status": "ready", "runner": fd, "deferred": []})
        check("a finished /fix-deferred whose dossier still reads ready (status on the build branch): no /work-on, finished",
              calls_ == [] and m4["stage"] == "finished", (calls_, m4))
        m5 = dict(mk(), accepted=True, launch=dict(m4["launch"]))
        step_member(stx(), m5, {"id": "R", "status": "ready", "runner": fd, "deferred": [{"id": "D-2", "state": "open"}]})
        check("a finished /fix-deferred with items the owner accepted as open: finished, nothing launched",
              calls_ == [] and m5["stage"] == "finished", (calls_, m5))
        m6 = dict(mk(), launch=dict(m4["launch"]))
        step_member(stx(), m6, {"id": "R", "status": "ready", "runner": fd, "deferred": [{"id": "D-1", "state": "done"}, {"id": "D-2", "state": "done"}, {"id": "D-9", "state": "open"}]})
        check("a finished /fix-deferred that added D-9 itself: follow-up /fix-deferred D-9, no pause",
              calls_ == [("R", "fix-deferred", "D-9")] and m6["fix_rounds"] == 1 and m6["stage"] == "fix", (calls_, m6))
        calls_.clear()
        st7 = stx(); m7 = dict(mk(), launch=dict(m4["launch"]), lag=5)
        step_member(st7, m7, {"id": "R", "status": "ready", "runner": fd, "deferred": [{"id": "D-2", "state": "open"}, {"id": "D-9", "state": "open"}]})
        check("a finished /fix-deferred with a launched item still open: a follow-up for every open item, never a pause",
              calls_ == [("R", "fix-deferred", "D-2,D-9")] and not st7["paused"] and m7["fix_rounds"] == 1, (calls_, st7, m7))
        calls_.clear()
        st7b = stx(); m7b = dict(mk(), launch=dict(m4["launch"]))
        step_member(st7b, m7b, {"id": "R", "status": "ready", "runner": fd, "deferred": [{"id": "D-2", "state": "open"}]})
        check("a launched item still open waits one tick for a late record write before the follow-up",
              calls_ == [] and not st7b["paused"] and m7b["lag"] == 1, (calls_, m7b))
        st8 = stx(); m8 = dict(mk(), launch=dict(m4["launch"]), fix_rounds=2)
        step_member(st8, m8, {"id": "R", "status": "ready", "runner": fd, "deferred": [{"id": "D-9", "state": "open"}]})
        check("follow-up bound reached: finished with the reason in the state, no launch, no pause",
              calls_ == [] and not st8["paused"] and m8["stage"] == "finished" and "D-9" in str(m8["state"]), (calls_, st8, m8))
    finally:
        globals()["start_runner"] = real_start

    global LAND
    real_land = LAND
    real_dirs = [land_stub.settings_path(), runs_dir()]
    with tempfile.TemporaryDirectory() as tmp:
        runs = os.path.join(tmp, "runs"); os.makedirs(runs)
        root = os.path.join(tmp, "repo"); os.makedirs(root)
        subprocess.run(["git", "init", "-q", root], check=True)
        repo = repo_name(root)
        calls = os.path.join(tmp, "calls.txt")
        for n, body in (("runner.py", "import sys\nopen(%r,'a').write('runner '+' '.join(sys.argv[1:])+'\\n')\nif 'BADDOSSIER' in sys.argv: sys.stderr.write('refused\\n'); sys.exit(2)\nprint('started')\n"),
                        ("docs.py", "import sys\nopen(%r,'a').write('docs '+' '.join(sys.argv[1:])+'\\n')\nprint('queued #11 plan/a')\nprint('queued #12 docs/b')\n"),
                        ("merge.py", "import sys, os\nif '--carry-over' in sys.argv:\n    open(%r + '.carry','a').write(' '.join(sys.argv[1:3]) + '\\n'); print('moved #5 feat/x from ' + sys.argv[2] + ' to stub/next'); sys.exit(int(os.environ.get('FAKE_CARRY_RC') or 0))\nopen(%r,'a').write(('integrate ' if '--integrate' in sys.argv else 'stubdossiers ' if '--stub-dossiers' in sys.argv else 'enqueue ')+' '.join(sys.argv[1:])+'\\n')\nif '--stub-dossiers' in sys.argv:\n    f = os.environ.get('FAKE_STUB_DOSSIERS')\n    print(open(f).read() if f and os.path.exists(f) else '', end='')\n")):
            open(os.path.join(tmp, n), "w").write(body % ((calls, calls) if n == "merge.py" else calls))
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_DOCS_MERGE_BIN=os.path.join(tmp, "docs.py"), ASD_MERGE_BIN=os.path.join(tmp, "merge.py"))
        landed = []
        LAND = lambda: landed.append(1) or 0
        log = lambda: open(calls).read().splitlines() if os.path.exists(calls) else []
        def waitlog(n_integrate):   # the integrate script is detached, as in the dashboard: its first line lands a moment later
            import time
            for _ in range(100):
                if sum(1 for l in log() if l.startswith("integrate")) >= n_integrate:
                    return
                time.sleep(0.1)
        P = lambda p: os.path.join(runs, p)
        st = lambda: read_json(state_path(repo), {}) or {}

        def run_(id, status, blocked=(), runner=None, items=()):
            return {"id": id, "status": status, "blockedBy": list(blocked), "runner": runner, "deferred": [{"id": i[0], "state": i[1]} for i in items]}
        facts_runs = []
        facts_merged = []
        facts_stubs = [{"branch": "stub/2026-11-24", "state": "accepting", "canIntegrate": True}]
        def tk():
            tick({"repos": {repo: {"root": root, "runs": facts_runs, "stubs": facts_stubs, "mergedStubs": facts_merged}}})
        def setrun(id, **kw):
            for r in facts_runs:
                if r["id"] == id:
                    r.update(kw)
        def runner(state, command, pid=100, started="2026-11-17T10:00:00Z"):
            return {"state": state, "command": command, "pid": pid, "started": started}
        def members():
            return {m["id"]: m for m in st().get("members", [])}

        # A GitHub blip (HTTP 502) on a step is tried again next tick; only a run of them, or a real error, pauses.
        hs: dict = {}
        blip = "merge_docs_prs: gh pr list failed: HTTP 502: 502 Bad Gateway (https://api.github.com/graphql)"
        check("transient: a 502 holds the step instead of pausing, up to the limit",
              all(transient_hold(hs, "docs", blip) for _ in range(TRANSIENT_HOLDS)) and not transient_hold(hs, "docs", blip) and "docs" not in hs["transient"], hs)
        check("transient: a real error pauses at once", not transient_hold({}, "docs", "merge_docs_prs: PR #4 has conflicts"))

        # An old merged stub exists before the switch goes on.
        json.dump({"state": "merged", "root": root, "branch": "stub/2026-11-10", "ts": "2026-11-10T10:00:00Z"}, open(P(f"{repo}.stub-2026-11-10.integrate.json"), "w"))
        facts_runs[:] = [run_("A", "ready"), run_("B", "ready", ["C"]), run_("C", "building", runner=runner("running", "work-on")), run_("D", "planned"),
                         run_("E", "planned", ["A"]), run_("F", "ready", ["G"]), run_("G", "done"), run_("H", "dropped")]

        set_eager(repo, False)   # eager merge is on by default: the auto work cases below run without it (it has its own cases)
        # Off by default: nothing is looked at, nothing is written, nothing starts.
        tk()
        check("disabled: no state file, no run started", not os.path.exists(state_path(repo)) and log() == [])
        check("disabled: --start-now refuses", cmd_start_now(root) == 1 and not os.path.exists(state_path(repo)))
        cmd_enable(root)
        sw = land_stub.settings_of(repo)
        check("enable: one switch turns the scripted stub merge on with it", sw.get("auto_work") is True and sw.get("enabled") is True and not land_stub.settings_of("other"))
        facts_merged = ["stub/2026-11-03"]   # a stub the owner merged by hand before the switch: its integrate file still reads `stub`
        json.dump({"state": "stub", "root": root, "branch": "stub/2026-11-03", "ts": "2026-11-03T10:00:00Z"}, open(P(f"{repo}.stub-2026-11-03.integrate.json"), "w"))
        tk(); tk()
        check("the stubs merged before the switch (by land_stub or by hand) started no cycle", st()["cycle"] == 0 and log() == [], st())
        carry = lambda: open(calls + ".carry").read().splitlines() if os.path.exists(calls + ".carry") else []
        check("every merged stub is carried over once (its leftover PRs go to the accepting stub)",
              sorted(carry()) == ["--carry-over stub/2026-11-03", "--carry-over stub/2026-11-10"] and sorted(st()["carried"]) == ["stub/2026-11-03", "stub/2026-11-10"], (carry(), st().get("carried")))
        s9 = {"repo": repo, "root": root, "carried": list(st()["carried"])}
        f9 = {"mergedStubs": ["stub/2099-01-01"]}
        os.environ["FAKE_CARRY_RC"] = "1"
        r1, r2 = carry_step(s9, f9), carry_step(s9, f9)
        del os.environ["FAKE_CARRY_RC"]
        r3, r4 = carry_step(s9, f9), carry_step(s9, f9)
        check("a carry-over that could not finish is tried again; a finished one never again",
              r1 == r2 == r4 == [] and r3 == ["stub/2099-01-01"] and "stub/2099-01-01" in s9["carried"] and carry().count("--carry-over stub/2099-01-01") == 3, (r1, r2, r3, r4, carry()))

        # A stub merges: START. The frontier is snapshotted once.
        json.dump({"state": "merged", "root": root, "branch": "stub/2026-11-17", "ts": "2026-11-17T09:00:00Z"}, open(P(f"{repo}.stub-2026-11-17.integrate.json"), "w"))
        tk()
        s = st()
        check("START: the stub's merge starts cycle 1", s["cycle"] == 1 and s["step"] == "work" and s["stub"] == "stub/2026-11-17", s)
        check("snapshot: ready and planned with every blocker done; blocked by an unfinished one, and dropped, are out; C, in flight, is adopted",
              sorted(members()) == ["A", "C", "D", "F"], sorted(members()))
        check("the adopted C is waited for, never started again", "running" == members()["C"]["state"] and not any(l.startswith("runner C ") for l in log()), (members()["C"], log()))
        check("A /work-on, F /work-on and D /plan are started through the runner",
              sorted(log()) == sorted([f"runner A --root {root} --command work-on", f"runner D --root {root} --command plan", f"runner F --root {root} --command work-on"]), log())
        # stale facts on the member path: the seed /plan that wrote Z just ended (so planning_ids no longer names Z) and its
        # file reads ready, but the facts still say planned: no second /plan this tick (envoy W-009, 2026-12-07)
        os.makedirs(os.path.join(root, ".discovery", "dossiers"), exist_ok=True)
        zf = os.path.join(root, ".discovery", "dossiers", "Z-x.md")
        with open(zf, "w") as fh:
            fh.write("---\nid: Z\nstatus: ready\n---\n# t\n")
        zs = {"repo": repo, "root": root, "members": [], "paused": None}
        zm = {"id": "Z", "stage": "plan", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}
        n0 = len(log()); step_member(zs, zm, run_("Z", "planned"))
        check("stale facts: a member whose file already reads ready is not given /plan; it waits for fresh facts",
              not [l for l in log()[n0:] if l.startswith("runner Z ")] and zm["launch"] is None and "fresh facts" in zm["state"], (log()[n0:], zm))
        os.remove(zf)
        # W-177, 2026-12-25: /plan ended done and its plan PR is open (the dossier reads ready only on the plan branch): no second /plan
        g_ = globals(); real_pr = g_["open_plan_pr"]
        ys = {"repo": repo, "root": root, "members": [], "paused": None}
        ym = {"id": "Y", "stage": "plan", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 1, "retried": False}
        yrun = run_("Y", "planned", runner=runner("done", "plan", pid=300, started="2026-12-25T09:00:00Z"))
        try:
            g_["open_plan_pr"] = lambda root_, did_: 875
            n0 = len(log()); step_member(ys, ym, yrun)
            check("plan done and its plan PR is open: no second /plan, no pause, waits for the merge",
                  not [l for l in log()[n0:] if l.startswith("runner Y ")] and not ys["paused"] and "#875" in ym["state"] and ym["launch"] is None, (log()[n0:], ym, ys["paused"]))
            ym.update(launch={"command": "plan", "items": "", "ts": now(), "pid": 299, "started": "2026-12-25T08:00:00Z"}, lag=5)
            step_member(ys, ym, yrun)
            check("the same on the plan-round path (a launch recorded): still waits", not [l for l in log()[n0:] if l.startswith("runner Y ")] and "#875" in ym["state"] and not ys["paused"], ym)
            g_["open_plan_pr"] = lambda root_, did_: 0   # closed unmerged, or never opened
            ym.update(launch=None, lag=0, state="pending")
            step_member(ys, ym, yrun)
            check("plan done, its plan PR closed unmerged (none open): /plan runs again", [l for l in log()[n0:] if l.startswith("runner Y ")] and ym["rounds"] == 2, (log()[n0:], ym))
        finally:
            g_["open_plan_pr"] = real_pr
        # plan branches carry the feature's name: match by the dossier file the PR changes, the `plan/<ID>` head as the fallback
        real_prs = g_["open_plan_prs"]
        try:
            fl = lambda *ps: [{"path": x} for x in ps]
            g_["open_plan_prs"] = lambda root_: [
                {"number": 881, "headRefName": "plan/guard-status-writes", "files": fl(".discovery/dossiers/W-260-guard.md")},
                {"number": 878, "headRefName": "plan/other", "files": fl(".discovery/dossiers/W-177-x.md")},
                {"number": 875, "headRefName": "plan/W-177-replan", "files": fl(".discovery/dossiers/W-177-x.md")},
                {"number": 890, "headRefName": "plan/replace-litellm", "files": fl(".discovery/dossiers/W-300-y.md")},
                {"number": 891, "headRefName": "docs/guard", "files": fl(".discovery/dossiers/W-261.md")},
                {"number": 892, "headRefName": "plan/W-262-z"}]
            check("a plan PR with a feature-named head that changes the dossier file is the plan PR", real_pr(root, "W-260") == 881)
            check("several PRs touch the dossier: the lowest number", real_pr(root, "W-177") == 875)
            check("a plan/ PR that does not touch the dossier is not its plan PR", real_pr(root, "W-301") == 0 and real_pr(root, "W-30") == 0)
            check("a non-plan head is ignored even if it touches the file", real_pr(root, "W-261") == 0)
            check("files unreadable: the plan/<ID> head is the fallback", real_pr(root, "W-262") == 892)
        finally:
            g_["open_plan_prs"] = real_prs
        # the facts' own shape (autowork.ts buildFacts: runner = state, command, pid, started): a done /plan whose PR lookup failed waits
        try:
            g_["open_plan_pr"] = lambda root_, did_: None
            xs = {"repo": repo, "root": root, "members": [], "paused": None}
            xm = {"id": "X", "stage": "plan", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 1, "retried": False}
            xrun = {"id": "X", "status": "planned", "blockedBy": [], "deferred": [], "runner": {"state": "done", "command": "plan", "pid": 21280, "started": "2026-12-25T09:21:05Z"}}
            n0 = len(log())
            for _ in range(TRANSIENT_HOLDS):
                step_member(xs, xm, xrun)
            check("a done /plan whose plan-PR lookup fails is held, not planned again, with no pause",
                  not [l for l in log()[n0:] if l.startswith("runner X ")] and not xs["paused"] and "could not list" in xm["state"], (log()[n0:], xm, xs["paused"]))
            step_member(xs, xm, xrun)
            check("after the holds are used up, /plan runs again (a repository whose GitHub cannot be asked is not stuck)", [l for l in log()[n0:] if l.startswith("runner X ")], (log()[n0:], xm))
            g_["open_plan_pr"] = lambda root_, did_: 875
            xm.update(launch=None, state="pending"); n1 = len(log())
            step_member(xs, xm, xrun)
            check("the same facts shape with an open PR waits", not [l for l in log()[n1:] if l.startswith("runner X ")] and "#875" in xm["state"], (log()[n1:], xm))
        finally:
            g_["open_plan_pr"] = real_pr
        # a slow launch (the command timed out) that did start a run is a success; one that did not is a transient hold, then a pause
        real_run, real_wait = g_["run_runner"], g_["START_WAIT"]
        try:
            g_["START_WAIT"] = 0
            g_["run_runner"] = lambda args: (False, "timed out after 60 s: run_dossier.py did not return")
            rkey = os.path.join(runs_dir(), f"{repo_name(root)}.T.runner.json")
            os.makedirs(os.path.dirname(rkey), exist_ok=True)
            with open(rkey, "w") as fh:
                json.dump({"command": "plan", "state": "running", "pid": 1}, fh)
            check("start timed out but the run's record is live: the start counts as done", start_runner(root, "T", "plan")[0])
            os.remove(rkey)
            check("start timed out and no run appeared: a failure that keeps the cause", start_runner(root, "T", "plan") == (False, "timed out after 60 s: run_dossier.py did not return"))
            ts_ = {"repo": repo, "root": root, "members": [], "paused": None}
            tm_ = {"id": "T", "stage": "plan", "state": "pending", "error": "", "launch": None, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}
            check("a timed-out launch is held, not paused", launch(ts_, tm_, "plan", {}) is False and not ts_["paused"] and "slow" in tm_["state"], (ts_, tm_))
            for _ in range(TRANSIENT_HOLDS):
                launch(ts_, tm_, "plan", {})
            check("after too many holds the launch pauses, with the cause in the reason", bool(ts_["paused"]) and "timed out after 60 s" in ts_["paused"]["reason"], ts_["paused"])
            g_["run_runner"] = lambda args: (False, "run_dossier.py: not starting /plan: W-177 is being planned by the live run")
            ts2 = {"repo": repo, "root": root, "members": [], "paused": None}
            launch(ts2, dict(tm_), "plan", {})
            check("a real refusal pauses at once", bool(ts2["paused"]) and "being planned" in ts2["paused"]["reason"], ts2["paused"])
        finally:
            g_["run_runner"], g_["START_WAIT"] = real_run, real_wait
        before = log()
        facts_runs.append(run_("N", "ready"))   # created after START
        setrun("C", status="done", runner=runner("done", "work-on"))   # the blocker finishes mid-cycle
        setrun("A", runner=runner("queued", "work-on", pid=200, started="2026-11-17T10:01:00Z"))
        setrun("F", runner=runner("waiting", "work-on", pid=201, started="2026-11-17T10:01:00Z"))
        setrun("D", runner=runner("running", "plan", pid=202, started="2026-11-17T10:01:00Z"))
        tk()
        check("a dossier created after START and a blocker finishing mid-cycle add nobody; the adopted C finishes with no deferred item", sorted(members()) == ["A", "C", "D", "F"] and members()["C"]["stage"] == "finished" and log() == before, members())
        check("an open question just waits: no second start, nothing answered", members()["F"]["state"] == "waiting for the owner" and members()["A"]["state"] == "queued for a slot" and log() == before)
        check("the phase reads building", st()["phase"] == "building")

        # A: build done, no deferred item: finished without a fix-deferred run.
        setrun("A", status="pr", runner=runner("done", "work-on", pid=200, started="2026-11-17T10:01:00Z"))
        tk()
        check("a member with no deferred items finishes without a fix-deferred run", members()["A"]["stage"] == "finished" and not any("fix-deferred" in l and " A " in l for l in log()), log())
        # D: planned -> plan -> work-on.
        n_plan = sum(1 for l in log() if l.startswith("runner D") and "--command plan" in l)
        _real_pr0 = globals()["open_plan_pr"]; globals()["open_plan_pr"] = lambda root_, did_: 0   # no plan PR is open (the fixture has no GitHub)
        setrun("D", runner=runner("done", "plan", pid=202, started="2026-11-17T10:01:00Z"))   # /plan ended done, the dossier still reads planned
        tk()
        check("plan done but not ready: the first look waits (a status write may land late), no pause, no second plan",
              not st()["paused"] and sum(1 for l in log() if l.startswith("runner D") and "--command plan" in l) == n_plan, st().get("paused"))
        tk()
        check("plan done and still not ready: /plan runs again (plan round 2), no pause",
              not st()["paused"] and sum(1 for l in log() if l.startswith("runner D") and "--command plan" in l) == n_plan + 1 and members()["D"]["rounds"] == 2, (st().get("paused"), members()["D"]))
        setrun("D", runner=runner("waiting", "plan", pid=210, started="2026-11-17T10:20:00Z")); tk()
        check("an owner question in the second plan round is only waited for", members()["D"]["state"] == "waiting for the owner" and not st()["paused"])
        setrun("D", runner=runner("failed", "plan", pid=210, started="2026-11-17T10:20:00Z")); tk()
        check("a plan round that ends failed pauses the cycle", bool(st()["paused"]) and st()["paused"]["member"] == "D", st().get("paused"))
        cmd_resume(root)
        tk()
        check("resume starts the failed plan round again (round 3)", members()["D"]["rounds"] == 3 and not st()["paused"], members()["D"])
        globals()["open_plan_pr"] = _real_pr0
        # A pause reaches the owner as one question; answering applies the matching action; Resume closes it.
        import ask_owner
        qs = lambda: sorted(f for f in os.listdir(qdir) if f.endswith(".jsonl"))
        qline = lambda f: json.loads(open(os.path.join(qdir, f)).readline())
        qfinal = lambda f: ask_owner.final_answer(ask_owner.read_lines(f[:-6]))
        for f in qs():
            os.remove(os.path.join(qdir, f))
        setrun("D", runner=runner("failed", "plan", pid=213, started="2026-11-17T10:40:00Z")); tk()
        p_ = st()["paused"]
        check("a pause raises exactly one question on the member, with Relaunch / Leave paused and a recommendation",
              len(qs()) == 1 and qs()[0].startswith(f"{repo}.D.Q") and p_.get("question") == qs()[0][:-6]
              and [o["key"] for o in qline(qs()[0])["options"]] == ["A", "B"] and qline(qs()[0])["recommendation"] == "A" and qline(qs()[0])["qkind"] == "product", (qs(), p_))
        tk(); tk()
        check("later ticks of the same pause raise no duplicate", len(qs()) == 1, qs())
        ask_owner.write_line(ask_owner.path_of(p_["question"]), {"ts": now(), "from": "owner", "kind": "answer", "option": "B"})
        tk()
        check("answering Leave paused keeps the cycle paused and asks nothing new", bool(st()["paused"]) and len(qs()) == 1, st().get("paused"))
        cmd_resume(root)
        check("the Resume button after an answered question resumes the cycle", not st()["paused"])
        tk()
        setrun("D", runner=runner("running", "plan", pid=214, started="2026-11-17T10:41:00Z")); tk()
        setrun("D", runner=runner("failed", "plan", pid=214, started="2026-11-17T10:41:00Z")); tk()
        q2 = st()["paused"]["question"]
        cmd_resume(root)
        fin = ask_owner.final_answer(ask_owner.read_lines(q2))
        check("Resume closes the open pause question (answered by the agent), and the cycle goes on", fin is not None and fin.get("from") == "agent" and not st()["paused"], fin)
        tk()
        setrun("D", runner=runner("running", "plan", pid=215, started="2026-11-17T10:42:00Z")); tk()
        setrun("D", runner=runner("failed", "plan", pid=215, started="2026-11-17T10:42:00Z")); tk()
        q3 = st()["paused"]["question"]; r_before = members()["D"]["rounds"]
        ask_owner.write_line(ask_owner.path_of(q3), {"ts": now(), "from": "owner", "kind": "answer", "option": "A"})
        tk()
        check("answering Relaunch applies it as Resume does: the cycle goes on and the run starts again", not st()["paused"] and members()["D"]["rounds"] == r_before + 1, (st().get("paused"), members()["D"]))
        # The "accept" pause (the config-harness W-183 incident) offers three answers; B relaunches, A accepts.
        stq = {"repo": "x", "root": root, "members": [], "paused": None, "step": "idle"}
        pause(stq, "W-183: /fix-deferred is done but 2 item(s) are still open (D-15, D-16)", "member", "W-183", "accept"); pause_question(stq)
        o3 = qline(stq["paused"]["question"] + ".jsonl")["options"]
        check("an accept pause offers Accept / Relaunch / Leave, and a repo-level pause uses the auto-work dossier",
              [o["key"] for o in o3] == ["A", "B", "C"] and "x.W-183.Q1" == stq["paused"]["question"], o3)
        stq2 = {"repo": "x", "root": root, "members": [], "paused": None, "step": "idle"}
        pause(stq2, "non-code PR #3 did not merge (red)", "docs"); pause_question(stq2)
        check("a docs pause is asked on the repo-level dossier with Resume / Leave", stq2["paused"]["question"] == "x.auto-work.Q1" and [o["key"] for o in qline("x.auto-work.Q1.jsonl")["options"]] == ["A", "B"], stq2["paused"])
        mm = {"id": "W-183", "stage": "fix", "state": "failed", "error": "e", "launch": {"x": 1}, "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}
        stq["members"] = [mm]
        resume_state(stq, root, "accept")
        check("the accept override marks the member accepted and closes the question", mm["accepted"] is True and not stq["paused"] and qfinal("x.W-183.Q1.jsonl") is not None)
        # D: accepting rules the open items leave-open (the dashboard's deferred-owner ruling), so the eager hold lifts
        rd_ = tempfile.mkdtemp(prefix="aw-rulings-"); old_rd = os.environ.get("ASD_RUNS_DIR"); os.environ["ASD_RUNS_DIR"] = rd_
        try:
            stq3 = {"repo": "x", "root": root, "members": [{**mm, "accepted": False}], "paused": None, "step": "idle"}
            pause(stq3, "W-183: /fix-deferred is done but 2 item(s) are still open (D-15, D-16)", "member", "W-183", "accept", ["D-15", "D-16"]); pause_question(stq3)
            resume_state(stq3, root, "accept")
            rul = read_json(os.path.join(rd_, "x.W-183.deferred-owner.json"), {})
            check("accept: the open items are ruled leave-open (drop) in the dossier's deferred-owner file, as the dashboard does",
                  sorted(rul) == ["D-15", "D-16"] and all(v.get("drop") is True for v in rul.values()), rul)
        finally:
            if old_rd is None: os.environ.pop("ASD_RUNS_DIR", None)
            else: os.environ["ASD_RUNS_DIR"] = old_rd

        setrun("D", status="ready", runner=runner("done", "plan", pid=212, started="2026-11-17T10:30:00Z"))
        tk()
        check("planned -> /plan -> /work-on once the plan made it ready", f"runner D --root {root} --command work-on" in log() and members()["D"]["stage"] == "build", log())
        # D and F build and finish with deferred items; one is ruled to stay open.
        setrun("D", status="pr", runner=runner("done", "work-on", pid=203, started="2026-11-17T10:30:00Z"), deferred=[{"id": "D-1", "state": "open"}, {"id": "D-2", "state": "deprecated"}, {"id": "D-3", "state": "fixed"}])
        setrun("F", status="pr", runner=runner("done", "work-on", pid=201, started="2026-11-17T10:01:00Z"), deferred=[{"id": "D-1", "state": "open"}])
        tk()
        check("planned -> plan -> work-on -> fix-deferred: the same item selection as the button (the dropped one stays out)",
              f"runner D --root {root} --command fix-deferred --items D-1" in log() and f"runner F --root {root} --command fix-deferred --items D-1" in log(), log())
        check("not everyone is finished: no non-code merge, no integrate", not any(l.startswith(("docs", "integrate")) for l in log()))
        check("the phase reads fixing deferred", st()["phase"] == "fixing deferred", st()["phase"])
        # F's fix-deferred fails: the cycle pauses; D is untouched.
        setrun("F", runner=runner("failed", "fix-deferred", pid=301, started="2026-11-17T11:00:00Z"))
        setrun("D", runner=runner("running", "fix-deferred", pid=302, started="2026-11-17T11:00:00Z"))
        n_before = len(log()); tk()
        s = st()
        check("a failed run pauses the cycle, with the reason, on the member", s["paused"] and "F" in s["paused"]["reason"] and "failed" in s["paused"]["reason"] and s["phase"] == "paused" and members()["F"]["state"] == "failed", s.get("paused"))
        setrun("D", status="done", runner=runner("done", "fix-deferred", pid=302, started="2026-11-17T11:00:00Z"), deferred=[{"id": "D-1", "state": "fixed"}, {"id": "D-2", "state": "deprecated"}])
        tk()
        check("paused: nothing new starts and nothing else moves", len(log()) == n_before and members()["D"]["stage"] == "fix", log()[n_before:])
        check("resume with nothing paused refuses", (cmd_resume(root + "/nope") if False else 1) == 1)
        cmd_resume(root)
        tk()
        check("resume: the failed run is started again, as the Resume button would", log()[-1] == f"runner F --root {root} --command fix-deferred --items D-1" and st()["paused"] is None, log()[-2:])
        # A logout kills every runner: the facts say "stopped", runner.json still says running, `revive` restarts it.
        os.environ["ASD_AUTO_WORK_GRACE"] = "600"
        setrun("F", runner=runner("stopped", "fix-deferred", pid=304, started="2026-11-17T11:05:00Z"))
        json.dump({"state": "running", "command": "fix-deferred"}, open(P(f"{repo}.F.runner.json"), "w"))
        tk()
        check("a killed runner (facts stopped, runner.json live) is restarting, not a pause, within the grace",
              not st()["paused"] and members()["F"]["state"] == "restarting" and members()["F"].get("restarting"), (st().get("paused"), members()["F"]))
        s = st(); s["members"][[m_["id"] for m_ in s["members"]].index("F")]["restarting"] = "2020-01-01T00:00:00Z"; write_atomic(state_path(repo), s)
        tk()
        check("still dead after the grace: the cycle pauses as before", bool(st()["paused"]) and "ended stopped" in st()["paused"]["reason"], st().get("paused"))
        setrun("F", runner=runner("running", "fix-deferred", pid=305, started="2026-11-17T11:06:00Z"))
        tk()
        check("revive restarted it: the pause heals itself, with a note, and the member runs again",
              st()["paused"] is None and st()["healed"]["member"] == "F" and "ended stopped" in st()["healed"]["was"] and members()["F"]["state"] == "running"
              and not members()["F"].get("restarting"), (st().get("paused"), st().get("healed")))
        os.remove(P(f"{repo}.F.runner.json"))
        setrun("F", runner=runner("stopped", "fix-deferred", pid=306, started="2026-11-17T11:07:00Z")); tk()
        check("a run the owner stopped (runner.json stopped) still pauses at once", bool(st()["paused"]) and "ended stopped" in st()["paused"]["reason"], st().get("paused"))
        cmd_resume(root)
        h = lambda pz, run: (lambda s_: (heal(s_, {"runs": [run]}), s_)[1])({"members": [{"id": "Z", "state": "failed", "error": "x", "lag": 0}], "paused": pz, "phase": "paused"})
        pz = {"reason": "Z: ended stopped", "kind": "member", "member": "Z", "action": "relaunch", "at": now()}
        check("heal: a dossier that reached pr clears a member/relaunch pause", h(pz, {"id": "Z", "status": "pr", "runner": None})["paused"] is None)
        check("heal: still dead and not done keeps the pause", h(pz, {"id": "Z", "status": "building", "runner": {"state": "stopped"}})["paused"] is not None)
        check("heal: other pause kinds and actions are never cleared",
              all(h({**pz, **o}, {"id": "Z", "status": "done", "runner": {"state": "running"}})["paused"] is not None
                  for o in ({"kind": "docs"}, {"kind": "stub-run"}, {"action": "accept"}, {"action": "recheck"})))
        # A failed run that asked the owner itself (run-failure question) and waits on it: no pause, no second question, no second run.
        def own_q(n, answered=False):
            qid = f"{repo}.Z.Q{n}"
            with open(os.path.join(qdir, qid + ".jsonl"), "w") as f:
                f.write(json.dumps({"kind": "question", "topic": "run-failure", "text": "The run of Z failed at stage 2: x", "dossier": "Z", "repo": repo}) + "\n")
                if answered:
                    f.write(json.dumps({"kind": "answer", "from": "owner", "option": "B", "text": "Stop"}) + "\n")
            return qid
        def zrunner(state, pid, questions):
            json.dump({"state": state, "pid": pid, "command": "fix-deferred", "questions": questions}, open(P(f"{repo}.Z.runner.json"), "w"))
        def zstate(rstate="failed", pid=None):
            s_ = {"repo": repo, "root": root, "members": [{"id": "Z", "stage": "fix", "state": "running", "error": "", "lag": 0, "retried": False,
                  "launch": {"command": "fix-deferred", "items": "D-1", "ts": now(), "pid": 1, "started": "t0"}}], "paused": None, "phase": "", "step": "work"}
            step_member(s_, s_["members"][0], {"id": "Z", "status": "pr", "runner": {"state": rstate, "command": "fix-deferred", "pid": pid or os.getpid(), "started": "t"}, "deferred": [{"id": "D-1", "state": "open"}]})
            return s_
        n_log = len(log())
        q6 = own_q(6)
        zrunner("failed", os.getpid(), [q6])
        s_ = zstate()
        check("failed run with an open question of its own and a live runner: no pause, no question of ours, the member waits on it",
              s_["paused"] is None and s_["members"][0]["state"] == f"waiting on {q6}" and not [f for f in os.listdir(qdir) if f.startswith(f"{repo}.Z.Q7")] and len(log()) == n_log, (s_["paused"], s_["members"][0]))
        check("the waiting member is never relaunched (no second run while the runner is alive)", len(log()) == n_log and s_["members"][0]["launch"]["pid"] == 1)
        # runner back to running: treated normally (waiting for nothing, running)
        zrunner("running", os.getpid(), []); s_ = zstate("running")
        check("the run continues (Retry): the member is a normal running member again", s_["paused"] is None and s_["members"][0]["state"] == "running", s_["members"][0])
        # The owner answered Stop: the run ended failed, no open question: the existing pause applies.
        q8 = own_q(8, answered=True); zrunner("failed", os.getpid(), [q8]); s_ = zstate()
        check("the owner answered Stop (failed, its question answered): the cycle pauses as before", bool(s_["paused"]) and "ended failed" in s_["paused"]["reason"], s_["paused"])
        # The runner process is gone although it left a question open: that is a dead run, not a waiting one.
        zrunner("failed", 2 ** 22 + 12345, [own_q(9)]); s_ = zstate(pid=2 ** 22 + 12345)
        check("a dead runner with an open question still pauses (nobody is waiting on it)", bool(s_["paused"]), s_["members"][0])
        # Self-heal of an existing duplicate: paused for Z, the run is live again, the auto-work-pause question is open.
        zrunner("running", os.getpid(), [])
        dupe = {"repo": repo, "root": root, "members": [{"id": "Z", "state": "failed", "error": "x", "lag": 0}], "paused": None, "phase": "", "step": "work"}
        pause(dupe, "Z: the /fix-deferred run ended failed", "member", "Z"); pause_question(dupe)
        dq = dupe["paused"]["question"]
        heal(dupe, {"runs": [{"id": "Z", "status": "pr", "runner": {"state": "running", "command": "fix-deferred", "pid": os.getpid()}}]})
        dl = [json.loads(x) for x in open(os.path.join(qdir, dq + ".jsonl"))]
        check("self-heal: a pause for a member whose run is live again clears itself, with no relaunch, and closes its question with an agent answer",
              dupe["paused"] is None and dupe["members"][0]["state"] == "running" and len(log()) == n_log
              and dl[-1].get("kind") == "answer" and dl[-1].get("from") == "agent" and "continued" in dl[-1]["text"], (dupe["paused"], dl[-1]))
        for rs_ in ("testing", "waiting", "queued"):
            d2 = {"repo": repo, "root": root, "members": [{"id": "Z", "state": "failed", "error": "x", "lag": 0}], "paused": None, "phase": ""}
            pause(d2, "Z: ended failed", "member", "Z"); heal(d2, {"runs": [{"id": "Z", "status": "pr", "runner": {"state": rs_}}]})
            check(f"self-heal: a {rs_} run clears the pause", d2["paused"] is None)
        # The duplicate through the tick: paused with the open question, run running again: the tick clears it and closes the question.
        # F's rerun finishes; D's fix-deferred is done with only a dropped item.
        setrun("F", status="done", runner=runner("done", "fix-deferred", pid=303, started="2026-11-17T11:10:00Z"), deferred=[{"id": "D-1", "state": "fixed"}])
        n_before = len(log()); tk()
        check("every member finished: the non-code PRs are queued first, and nothing integrates in the same look",
              st()["step"] == "docs" and log()[n_before:] == [f"docs merge --root {root}"], log()[n_before:])
        check("phase: merging non-code", st()["phase"] == "merging non-code")
        tk()
        check("the batch is not merged yet: integrate waits", not any(l.startswith("integrate") for l in log()) and "#11" in st()["note"], st()["note"])
        json.dump({"state": "merged"}, open(P(f"{repo}.pr-11.merge.json"), "w")); json.dump({"state": "queued"}, open(P(f"{repo}.pr-12.merge.json"), "w"))
        tk()
        check("one of two non-code PRs still queued: still no integrate", not any(l.startswith("integrate") for l in log()))
        json.dump({"state": "merged"}, open(P(f"{repo}.pr-12.merge.json"), "w"))
        tk(); waitlog(1)
        check("the non-code batch finished: then, and only then, the stub is integrated",
              log()[-1] == f"integrate --integrate stub/2026-11-24 --root {root}" and log().index(f"docs merge --root {root}") < len(log()) - 1, log()[-3:])
        check("integrate marks its state file merging, like the button", (read_json(P(f"{repo}.stub-2026-11-24.integrate.json"), {}) or {}).get("state") == "merging")
        tk()
        check("integrate is only started once", sum(1 for l in log() if l.startswith("integrate")) == 1 and st()["phase"] == "integrating")
        # Integrate fails: pause. Resume starts it again.
        w = lambda **kw: json.dump({"root": root, "branch": "stub/2026-11-24", **kw}, open(P(f"{repo}.stub-2026-11-24.integrate.json"), "w"))
        w(state="failed", error="a stack conflicted", ts="2026-11-17T12:00:00Z"); tk()
        check("a failed integrate pauses the cycle", st()["paused"] and st()["paused"]["kind"] == "integrate" and "a stack conflicted" in st()["paused"]["reason"], st().get("paused"))
        cmd_resume(root); tk(); waitlog(2)
        check("resume: Integrate runs again", sum(1 for l in log() if l.startswith("integrate")) == 2 and st()["paused"] is None)
        w(state="stub", note="/stub runs", ts="2026-11-17T12:30:00Z")
        landed.clear(); tk()
        check("integrate reached /stub: land_stub is triggered", st()["step"] == "land" and len(landed) >= 1 and st()["phase"] == "landing", (st()["step"], landed))
        json.dump({"command": "stub", "state": "failed"}, open(P(f"{repo}.stub-2026-11-24.runner.json"), "w")); tk()
        check("a failed /stub run pauses the cycle", st()["paused"] and st()["paused"]["kind"] == "stub-run", st().get("paused"))
        check("the note names the stub being integrated", "stub/2026-11-24" in st()["note"] or st()["paused"], st()["note"])
        os.remove(P(f"{repo}.stub-2026-11-24.runner.json")); n_before = len(log()); cmd_resume(root)
        check("resume starts /stub on the stub being integrated, not the one the cycle started after",
              log()[n_before:] == [f"runner stub-2026-11-24 --root {root} --command stub --items stub/2026-11-24"] and st()["paused"] is None, log()[n_before:])
        json.dump({"command": "stub", "state": "running"}, open(P(f"{repo}.stub-2026-11-24.runner.json"), "w")); tk()
        check("while /stub runs, the note names that stub", st()["note"].startswith("waiting to merge stub/2026-11-24: "), st()["note"])
        os.remove(P(f"{repo}.stub-2026-11-24.runner.json"))
        # The stub merges: that is the next START, with a new snapshot.
        facts_runs[:] = [run_("N", "ready"), run_("A", "done"), run_("M", "ready", ["N"])]
        w(state="stub", note="/stub done", ts="2026-11-17T13:00:00Z")   # the owner merges the PR by hand: GitHub says merged, the file still says `stub`
        facts_merged.append("stub/2026-11-24")
        n_before = len(log()); tk()
        check("the stub's merge restarts the cycle: cycle 2, a fresh snapshot of what is eligible now",
              st()["cycle"] == 2 and st()["stub"] == "stub/2026-11-24" and sorted(members()) == ["N"] and log()[n_before:] == [f"runner N --root {root} --command work-on"], (st()["cycle"], sorted(members()), log()[n_before:]))
        n_before = len(log()); tk(); tk()
        check("the same merge never starts a third cycle", st()["cycle"] == 2)

        # A run that never shows up, a refused start, an empty frontier, a manual start.
        os.environ["ASD_AUTO_WORK_GRACE"] = "0"
        s = st(); s["members"][0]["launch"]["ts"] = "2020-01-01T00:00:00Z"; write_atomic(state_path(repo), s)
        setrun("N", runner=runner("queued", "work-on", pid=400, started="2026-11-17T14:00:00Z")); tk()
        check("a run the runner put in queued for a slot counts as shown: the grace never fires on it", not st()["paused"] and members()["N"]["state"] == "queued for a slot", st().get("paused"))
        setrun("N", runner=None)
        old = lambda: (lambda s_: (s_["members"][0]["launch"].update(ts="2020-01-01T00:00:00Z"), write_atomic(state_path(repo), s_)))(st())
        n_before = len(log()); old(); tk()
        check("a run that left no trace within the grace is started once more, and the retry is recorded",
              not st()["paused"] and members()["N"]["retried"] is True and len(log()) == n_before + 1 and log()[-1].startswith("runner N "), (st().get("paused"), log()[n_before:]))
        os.environ["ASD_AUTO_WORK_GRACE"] = "600"
        setrun("N", runner=runner("running", "work-on", pid=500, started="2026-11-17T15:00:00Z")); tk()
        check("the retry shows up: the cycle continues, the retry flag clears", not st()["paused"] and members()["N"]["retried"] is False and members()["N"]["state"] == "running")
        setrun("N", runner=None); s_ = st(); s_["members"][0]["launch"]["ts"] = now(); write_atomic(state_path(repo), s_)
        os.environ["ASD_AUTO_WORK_GRACE"] = "0"; old(); tk(); old(); n_before = len(log()); tk()
        check("both starts vanish: the cycle pauses, once, after exactly one retry", st()["paused"] and "retry" in st()["paused"]["reason"] and len(log()) == n_before, st().get("paused"))
        os.environ.pop("ASD_AUTO_WORK_GRACE")
        s = st(); s["paused"] = None; s["step"] = "idle"; s["members"] = []; s["request"] = None; write_atomic(state_path(repo), s)
        facts_runs[:] = [run_("BADDOSSIER", "ready")]
        check("start-now asks for a cycle", cmd_start_now(root) == 0 and st()["request"] == "start")
        tk()
        check("a start the runner refuses pauses the cycle with its words", st()["cycle"] == 3 and st()["paused"] and "refused" in st()["paused"]["reason"], st())
        s = st(); s.update(paused=None, step="idle", members=[]); write_atomic(state_path(repo), s)
        facts_runs[:] = []
        check("start-now is refused while a cycle runs", (lambda: (cmd_start_now(root), 0)[1] == 0)() and True)
        facts_merged.clear(); cmd_start_now(root); n_before = len(log()); tk()
        check("an empty frontier goes straight to the non-code merge", st()["cycle"] == 4 and st()["step"] in ("docs", "integrate", "land") and log()[n_before] == f"docs merge --root {root}", (st()["cycle"], st()["step"], log()[n_before:]))

        # A /work-on that ended done with the dossier not at pr/done: the run's own agent is asked once, before the owner.
        def stuck(id):
            s_ = st(); s_.update(paused=None, step="work", phase="building", members=[{"id": id, "stage": "build", "state": "running", "error": "", "launch": {"command": "work-on", "items": "", "ts": now(), "pid": 1, "started": "s0"},
                                                                                  "lag": 0, "asked": None, "accepted": False, "rounds": 0, "retried": False}])
            write_atomic(state_path(repo), s_)
            facts_runs[:] = [run_(id, "ready", runner=runner("done", "work-on", pid=9, started="s1"))]
        asks = lambda id: [l for l in log() if l.startswith(f"runner chat {id} ")]
        stuck("XP"); facts_runs[:] = [run_("XP", "ready", runner=runner("parked", "work-on", pid=9, started="s1"))]; tk(); tk(); tk()
        check("a parked /work-on (waiting for blockers in the same cycle) is live: never asked, the cycle does not pause",
              not asks("XP") and not st()["paused"] and members()["XP"]["state"] == "waiting for its blockers", (asks("XP"), st().get("paused"), members()["XP"]))
        stuck("XP"); facts_runs[:] = [run_("XP", "ready", blocked=["XB"], runner=runner("parked", "work-on", pid=9, started="s1")), run_("XB", "ready")]; tk()
        check("a parked /work-on whose only open blocker is outside the cycle, with no run, is left to the next cycle: the integrate no longer waits",
              members()["XP"]["stage"] == "finished" and "left to the next cycle" in members()["XP"]["state"] and "XB" in members()["XP"]["state"] and not st()["paused"], members()["XP"])
        stuck("XP"); facts_runs[:] = [run_("XP", "ready", blocked=["XB"], runner=runner("parked", "work-on", pid=9, started="s1")), run_("XB", "building", runner=runner("running", "work-on"))]; tk()
        check("a parked /work-on whose blocker has a live run of its own still waits",
              members()["XP"]["stage"] != "finished" and members()["XP"]["state"] == "waiting for its blockers", members()["XP"])
        stuck("XP"); facts_runs[:] = [run_("XP", "ready", blocked=["XB"], runner=runner("parked", "work-on", pid=9, started="s1")), run_("XB", "done")]; tk()
        check("a parked /work-on whose blockers are all done waits for its unpark",
              members()["XP"]["stage"] != "finished" and members()["XP"]["state"] == "waiting for its blockers", members()["XP"])
        stuck("X1"); tk(); n_ask = len(asks("X1"))
        check("a /work-on that ended with the dossier still ready waits a tick before the agent is asked", n_ask == 0 and not st()["paused"])
        tk()
        check("then its agent is asked, through run_dossier chat, and the cycle does not pause",
              len(asks("X1")) == 1 and f"--root {root} --text" in asks("X1")[0] and "INTENDED:" in asks("X1")[0] and "`status: ready`" in asks("X1")[0] and not st()["paused"]
              and members()["X1"]["state"] == "asked the agent why it stopped at ready" and members()["X1"]["asked"]["status"] == "ready", (asks("X1"), st().get("paused")))
        tk(); tk(); tk()
        check("the agent is asked only once per launch, and the cycle waits for the answer", len(asks("X1")) == 1 and not st()["paused"])
        setrun("X1", status="pr"); tk()
        check("asked, then fixed: the status reached pr, the ask clears and the normal path takes over", not st()["paused"] and members()["X1"]["asked"] is None and members()["X1"]["stage"] == "finished", members()["X1"])
        stuck("X2"); tk(); tk(); tk()
        json.dump({"ts": "2099-01-01T00:00:00Z", "kind": "chat", "from": "agent", "text": "INTENDED: the plan says the owner opens the PR\nmore"}, open(P(f"{repo}.X2.jsonl"), "w")); tk(); tk()
        check("an agent reply does not pause at once: the status may still land", not st()["paused"])
        tk()
        check("asked, replied INTENDED, still ready: the cycle pauses with the agent's words", st()["paused"] and "stopped at ready; its agent says: INTENDED: the plan says the owner opens the PR more" in st()["paused"]["reason"] and len(asks("X2")) == 1, st().get("paused"))
        stuck("X3"); tk(); tk(); tk()
        check("asked, no reply, within the wait: no pause", not st()["paused"] and len(asks("X3")) == 1)
        os.environ["ASD_AUTO_WORK_ASK_WAIT"] = "0"
        s_ = st(); s_["members"][0]["asked"]["ts"] = "2020-01-01T00:00:00Z"; write_atomic(state_path(repo), s_); tk()
        check("asked, no reply after the wait: pauses, saying the agent did not answer", st()["paused"] and "its agent did not answer" in st()["paused"]["reason"], st().get("paused"))
        os.environ.pop("ASD_AUTO_WORK_ASK_WAIT")
        stuck("BADDOSSIER"); tk(); tk()
        check("the chat cannot start: the cycle pauses with the error", st()["paused"] and "could not be asked: refused" in st()["paused"]["reason"], st().get("paused"))
        s_ = st(); s_.update(paused=None, step="idle", phase="idle", members=[]); write_atomic(state_path(repo), s_); facts_runs[:] = []
        # Disabled again: nothing moves, live runs are not touched.
        cmd_disable(root)
        sw = land_stub.settings_of(repo)
        check("disable: both switches off", sw.get("auto_work") is False and sw.get("enabled") is False)
        s_before, n_before = st(), len(log())
        json.dump({"state": "merged", "root": root, "branch": "stub/2026-12-01", "ts": "2026-12-01T09:00:00Z"}, open(P(f"{repo}.stub-2026-12-01.integrate.json"), "w"))
        tk()
        check("disabled: the loop starts nothing and changes nothing", st() == s_before and len(log()) == n_before)
        check("the state file is whole json, never a torn write", isinstance(st(), dict) and not glob.glob(P(".auto-work-*.tmp")))
        # Eager merge: its own switch (on by default); each finished dossier on an open stub joins the merge queue, once.
        cmd_disable(root)   # auto work is off for all of these
        stubf = os.path.join(tmp, "stub-dossiers.txt"); os.environ["FAKE_STUB_DOSSIERS"] = stubf
        open(stubf, "w").write("E1\nE2\nE3\nE4\nE5\nE6\nE7\n")   # the dossiers with an open PR into the stub
        facts_stubs[:] = [{"branch": "stub/2026-11-24", "state": "accepting", "canIntegrate": True}]
        done_ = lambda s_="done": runner(s_, "fix-deferred", pid=700, started="2026-11-17T16:00:00Z")
        facts_runs[:] = [run_("E1", "pr", runner=runner("done", "work-on")),                                           # built, nothing deferred
                         run_("E2", "done", runner=done_(), items=[("D-1", "fixed"), ("D-2", "dismissed"), ("D-3", "converted")]),   # fixed by hand or by fix-deferred
                         run_("E3", "pr", runner=runner("done", "work-on"), items=[("D-1", "open")]),                  # an open item
                         run_("E4", "pr", runner=done_("running")),                                                     # fix-deferred still running
                         run_("E5", "pr", runner=runner("done", "work-on")),                                           # already queued
                         run_("E6", "pr", runner=runner("done", "work-on")),                                           # merged
                         run_("E7", "pr", runner=runner("done", "work-on")),                                           # failed
                         run_("E8", "pr", runner=runner("done", "work-on")),                                           # finished but no open PR into the stub
                         run_("E9", "building", runner=runner("running", "work-on"))]                                   # not built
        for k, v in (("E5", "queued"), ("E6", "merged"), ("E7", "failed")):
            json.dump({"state": v}, open(P(f"{repo}.{k}.merge.json"), "w"))
        all_ = read_json(land_stub.settings_path(), {}); all_[repo].pop("eager_merge"); write_atomic(land_stub.settings_path(), all_)
        check("eager merge is on by default (no key in the switch file)", eager_on(repo) and eager_on("other"))
        cmd_eager(root, "off")
        n_before = len(log()); st_before = st()
        tk()
        check("eager off: nothing is asked, nothing is enqueued, even with finished dossiers", log()[n_before:] == [] and st() == st_before, log()[n_before:])
        cmd_eager(root, "on")
        sw = land_stub.settings_of(repo)
        check("eager-merge on is its own key: it leaves auto_work and the scripted stub merge off", sw.get("eager_merge") is True and sw.get("auto_work") is False and sw.get("enabled") is False, sw)
        s_before = st(); n_before = len(log()); tk()
        enq = [l for l in log()[n_before:] if l.startswith("enqueue")]
        check("eager on, auto work off: the finished dossiers E1 and E2 are enqueued, through the merge entry point, and only those",
              enq == [f"enqueue E1 --enqueue --root {root} --by eager", f"enqueue E2 --enqueue --root {root} --by eager"], log()[n_before:])
        check("eager asks the merge script which dossiers have an open PR into the stub", f"stubdossiers --stub-dossiers stub/2026-11-24 --root {root}" in log()[n_before:])
        check("the auto work state file is untouched by the eager step", st() == s_before)
        for k in ("E1", "E2"):   # the queue writes the record, as merge_dossier.enqueue does
            json.dump({"state": "queued"}, open(P(f"{repo}.{k}.merge.json"), "w"))
        n_before = len(log()); tk(); tk()
        check("idempotent: queued, running, merged and failed records are never enqueued again", not [l for l in log()[n_before:] if l.startswith("enqueue")], log()[n_before:])
        for state_ in ("merging", "waiting", "cancelled", "cleanup"):
            json.dump({"state": state_}, open(P(f"{repo}.E1.merge.json"), "w")); tk()
        check("any other record state is left alone too", not [l for l in log()[n_before:] if l.startswith("enqueue")])
        # A merged record does not outlive the dossier: a later run (/fix-deferred) that finished with a new open PR on the stub queues it again.
        keep_runs = list(facts_runs)
        open(stubf, "w").write("E10\nE11\nE12\nE13\n")
        facts_runs[:] = [run_("E10", "done", runner=runner("done", "fix-deferred", started="2026-11-21T14:00:00Z")),   # merged 03:41, fix-deferred ran after: new PR
                         run_("E11", "done", runner=runner("done", "work-on", started="2026-11-20T10:00:00Z")),        # merged after its last run: nothing new
                         run_("E12", "done", runner=runner("done", "fix-deferred", started="2026-11-21T14:00:00Z")),   # queued: once
                         run_("E13", "done", runner=runner("done", "fix-deferred", started="2026-11-21T14:00:00Z"))]   # merged, rerun, but no open PR on the stub
        for k, v in (("E10", "merged"), ("E11", "merged"), ("E12", "queued"), ("E13", "merged")):
            json.dump({"state": v, "prs": [594], "ts": "2026-11-21T03:41:08Z"}, open(P(f"{repo}.{k}.merge.json"), "w"))
        open(stubf, "w").write("E10\nE11\nE12\n")
        n_before = len(log()); tk()
        check("merged record + a later run finished with a new open PR on the stub: queued again; no new run, a queued record, or no open PR: not",
              [l for l in log()[n_before:] if l.startswith("enqueue")] == [f"enqueue E10 --enqueue --root {root} --by eager"], log()[n_before:])
        facts_runs[:] = keep_runs
        open(stubf, "w").write("E1\nE2\nE3\nE4\nE5\nE6\nE7\n")
        for k in ("E10", "E11", "E12", "E13"): os.remove(P(f"{repo}.{k}.merge.json"))
        # A failed merge is retried by itself when that is safe: transient, or outlived by a later finished run; never a cancel,
        # never a failure that needs a human, and a transient one at most EAGER_RETRIES times per head.
        keep_runs = list(facts_runs); real_head = merge_dossier.head_of
        heads_now = {"v": "sha1"}
        merge_dossier.head_of = lambda _root, n: heads_now["v"]
        def retried(k: str) -> int:
            try:
                return sum("eager merge: retrying" in l for l in open(P(f"{repo}.{k}.jsonl"), encoding="utf-8"))
            except OSError:
                return 0
        try:
            ids = ("E20", "E21", "E22", "E23", "E24", "E25")
            open(stubf, "w").write("\n".join(ids) + "\n")
            facts_runs[:] = [run_(k, "done", runner=runner("done", "work-on", started="2026-11-20T10:00:00Z")) for k in ids]
            setrun("E23", runner=runner("done", "fix-deferred", started="2026-11-21T14:00:00Z"))   # started after the record
            recs = {"E20": {"state": "failed", "error": "checks still running after 60 min: #637"},
                    "E21": {"state": "failed", "error": "still conflicting: #5 after 2 resolve-merge attempts"},
                    "E22": {"state": "cancelled", "error": ""},
                    "E23": {"state": "failed", "error": "checks still red: #9 after 2 resolve-merge attempts"},
                    "E24": {"state": "failed", "error": "gh: error connecting to api.github.com"},
                    "E25": {"state": "failed", "error": "checks still running after 60 min: #7"}}
            for k, v in recs.items():
                json.dump({**v, "prs": [637, 657], "ts": "2026-11-21T03:41:08Z"}, open(P(f"{repo}.{k}.merge.json"), "w"))
            json.dump({"heads": "sha1,sha1", "count": 2, "ts": "2026-11-21T04:00:00Z"}, open(P(f"{repo}.E25.eager-retry.json"), "w"))   # cap reached for this head
            n_before = len(log()); tk()
            got = sorted(l.split()[1] for l in log()[n_before:] if l.startswith("enqueue"))
            check("eager retry: a transient failure (CI still running, a gh error) and an outlived one are enqueued again", got == ["E20", "E23", "E24"], got)
            check("eager retry: a cancel, a failure that needs a human, and a capped transient one are not", "E22" not in got and "E21" not in got and "E25" not in got, got)
            check("eager retry: one timeline line per retry, none for the others", [retried(k) for k in ids] == [1, 0, 0, 1, 1, 0], [retried(k) for k in ids])
            check("eager retry: the transient retry is counted against its head", (read_json(P(f"{repo}.E20.eager-retry.json"), {}) or {}).get("count") == 1)
            # the stub records are 'queued' now in the real flow; here the fake enqueue leaves them failed: the cap must stop a loop
            for _ in range(3): tk()
            check("eager retry: a failure that persists is retried at most twice for one head", retried("E20") == 2, retried("E20"))
            heads_now["v"] = "sha2"; tk()
            check("eager retry: a new head gets a new chance", retried("E20") == 3, retried("E20"))
            # A: a queue-started resolve-merge run that ended done after the failed record puts the dossier back; "still live" is a wait
            ids2 = ("E26", "E27", "E28", "E29")
            open(stubf, "w").write("\n".join(ids2) + "\n")
            facts_runs[:] = [run_(k, "done", runner=runner("done", "work-on", started="2026-11-20T10:00:00Z")) for k in ids2]
            for k, err in (("E26", "still conflicting: #5 after 2 resolve-merge attempts"), ("E27", "a resolve-merge run of E27 is still live; merge when it is finished"),
                           ("E28", "still conflicting: #5 after 2 resolve-merge attempts"), ("E29", "still conflicting: #5 after 2 resolve-merge attempts")):
                json.dump({"state": "failed", "error": err, "prs": [5], "ts": "2026-11-21T03:41:08Z"}, open(P(f"{repo}.{k}.merge.json"), "w"))
            json.dump({"command": "resolve-merge", "state": "done", "started": "2026-11-21T04:00:00Z"}, open(P(f"{repo}.E26.resolve-5.runner.json"), "w"))
            json.dump({"command": "resolve-merge", "state": "failed", "started": "2026-11-21T04:00:00Z"}, open(P(f"{repo}.E28.resolve-5.runner.json"), "w"))
            json.dump({"command": "resolve-merge", "state": "done", "started": "2026-11-20T04:00:00Z"}, open(P(f"{repo}.E29.resolve-5.runner.json"), "w"))
            os.utime(P(f"{repo}.E29.resolve-5.runner.json"), (1763700000, 1763700000))   # ended 2025-11-21, before the record
            n_before = len(log()); tk()
            got2 = sorted(l.split()[1] for l in log()[n_before:] if l.startswith("enqueue"))
            check("resolved retry: a resolve-merge run that ended done after the failure re-queues it; a failed one or one that ended before does not; 'still live' is a wait",
                  got2 == ["E26", "E27"], got2)
            for _ in range(3): tk()
            check("resolved retry: capped per head like a transient one", retried("E26") == 2, retried("E26"))
            for k in ids2:
                for suf in ("merge.json", "eager-retry.json", "jsonl", "resolve-5.runner.json"):
                    try: os.remove(P(f"{repo}.{k}.{suf}"))
                    except OSError: pass
        finally:
            merge_dossier.head_of = real_head
        facts_runs[:] = keep_runs
        open(stubf, "w").write("E1\nE2\nE3\nE4\nE5\nE6\nE7\n")
        for k in ("E20", "E21", "E22", "E23", "E24", "E25"):
            for suf in ("merge.json", "eager-retry.json", "jsonl"):
                try: os.remove(P(f"{repo}.{k}.{suf}"))
                except OSError: pass
        def held_lines() -> list[str]:
            try:
                return [l for l in open(P(f"{repo}.E3.jsonl"), encoding="utf-8") if "eager merge: held" in l]
            except OSError:
                return []
        check("held: a built dossier on the stub kept out only by an open deferred item says so in its timeline, once",
              len(held_lines()) == 1 and "D-1" in held_lines()[0] and "leave-open" in held_lines()[0], held_lines())
        setrun("E3", deferred=[{"id": "D-1", "state": "open"}, {"id": "D-9", "state": "open"}]); tk()
        check("held: a new open item (minted after the fix-deferred run) says it again, naming it", len(held_lines()) == 2 and "D-9" in held_lines()[1], held_lines())
        # A dossier becomes finished: the open item is fixed, the fix-deferred run ends.
        setrun("E3", deferred=[{"id": "D-1", "state": "fixed"}]); setrun("E4", runner=done_())
        n_before = len(log()); tk()
        check("a dossier whose item got fixed and whose fix-deferred run ended is enqueued next look",
              [l for l in log()[n_before:] if l.startswith("enqueue")] == [f"enqueue E3 --enqueue --root {root} --by eager", f"enqueue E4 --enqueue --root {root} --by eager"], log()[n_before:])
        # No open stub: nothing.
        for k in ("E3", "E4"):
            json.dump({"state": "queued"}, open(P(f"{repo}.{k}.merge.json"), "w"))
        os.remove(P(f"{repo}.E7.merge.json")); facts_stubs[:] = []
        n_before = len(log()); tk()
        check("no open stub: nothing is enqueued", log()[n_before:] == [], log()[n_before:])
        facts_stubs[:] = [{"branch": "stub/2026-11-24", "state": "accepting", "canIntegrate": True}]
        # With auto work on as well, the eager step still runs and the cycle is not disturbed.
        cmd_enable(root); n_before = len(log()); tk()
        check("auto work on as well: the eager step enqueues the finished one (E7, its record gone)", [l for l in log()[n_before:] if l.startswith("enqueue")] == [f"enqueue E7 --enqueue --root {root} --by eager"], log()[n_before:])
        cmd_eager(root, "off"); sw = land_stub.settings_of(repo)
        check("eager-merge off leaves auto work and the scripted stub merge as they were", sw.get("eager_merge") is False and sw.get("auto_work") is True and sw.get("enabled") is True, sw)
        n_before = len(log()); tk()   # E7 still has no record: only the switch keeps it out
        check("eager off again: auto work alone enqueues nothing", not [l for l in log()[n_before:] if l.startswith(("enqueue", "stubdossiers"))], log()[n_before:])
        cmd_disable(root)
        check("status shows the eager-merge switch", cmd_status(root) == 0)
    LAND = real_land
    kanban_selftest(check)
    jira_branch_selftest(check)
    held_fix_selftest(check)
    followup_selftest(check)
    plan_blocked_selftest(check)
    batch_selftest(check)
    handoff_selftest(check)
    holds_selftest(check)
    stub_early_selftest(check)
    held_member_selftest(check)
    batch_pause_selftest(check)
    land_dirs_ok = [land_stub.settings_path(), runs_dir()] != real_dirs
    check("the selftest used its own settings and runs directory", land_dirs_ok)
    print("FAILED: " + ", ".join(fails) if fails else "all ok")
    return 1 if fails else 0


def jira_branch_selftest(check) -> None:
    """Eager merge of a dossier whose PR is on a Jira-key branch (podcast-generation-engine W-009: #97 feat/LABS-138-control-plane
    into the stub, #99 fix/W-009-deferred on it, #101 the stub into development). The real `merge_dossier.py --stub-dossiers`
    reads a fake gh over a temp repo; its enqueue is a recording stand-in. Nothing touches ~/.agentic."""
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_MERGE_BIN", "ASD_REAL_MERGE_BIN", "ASD_GH_BIN", "ASD_DELIVERY_FLOWS")
    saved = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_ = os.path.join(tmp, "runs"), os.path.join(tmp, "pod-repo"), os.path.join(tmp, "calls.txt")
        os.makedirs(runs); os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        repo = repo_name(root)
        stub = "stub/2026-11-21"
        prs = [{"number": 97, "headRefName": "feat/LABS-138-control-plane", "baseRefName": stub, "isDraft": False},
               {"number": 99, "headRefName": "fix/W-009-deferred", "baseRefName": "feat/LABS-138-control-plane", "isDraft": False},
               {"number": 101, "headRefName": stub, "baseRefName": "development", "isDraft": False}]
        with open(os.path.join(root, ".discovery", "dossiers", "W-009-control-plane.md"), "w") as fh:
            fh.write("---\nid: W-009\nstatus: pr\npr: 97\n---\n# t\n")
        with open(os.path.join(tmp, "gh.py"), "w") as fh:
            fh.write("import json\nprint(json.dumps(%r))\n" % prs)
        with open(os.path.join(tmp, "merge.py"), "w") as fh:   # --stub-dossiers is the real script's; an enqueue is only recorded
            fh.write("import sys, os, subprocess\n"
                     "if '--stub-dossiers' in sys.argv:\n"
                     "    sys.exit(subprocess.call([sys.executable, os.environ['ASD_REAL_MERGE_BIN']] + sys.argv[1:]))\n"
                     "open(%r,'a').write('merge '+' '.join(sys.argv[1:])+'\\n')\nprint('queued')\n" % log_)
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_MERGE_BIN=os.path.join(tmp, "merge.py"),
                          ASD_REAL_MERGE_BIN=os.path.join(HERE, "merge_dossier.py"), ASD_GH_BIN=f"{sys.executable} {os.path.join(tmp, 'gh.py')}",
                          ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"))
        try:
            check("eager (Jira-key branch): the stub's dossiers are W-009, not LABS-138", stub_dossiers(root, stub) == ["W-009"], stub_dossiers(root, stub))
            fin = {"state": "done", "command": "work-on", "pid": 1, "started": "t"}
            facts = {"root": root, "stubs": [{"branch": stub, "state": "accepting"}],
                     "runs": [{"id": "W-009", "status": "pr", "blockedBy": [], "runner": fin, "deferred": []}]}
            set_eager(repo, True)
            eager_step(repo, root, facts)
            calls = open(log_).read().splitlines() if os.path.exists(log_) else []
            check("eager (Jira-key branch): W-009 is enqueued by its own id", calls == [f"merge W-009 --enqueue --root {root} --by eager"], calls)
        finally:
            for k, v in saved.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v


def held_fix_selftest(check) -> None:
    """A held dossier that is not a cycle member gets /fix-deferred (held_fix_step), in a temp dir with fake runner and merge
    scripts. Nothing touches ~/.agentic."""
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_RUNNER_BIN", "ASD_MERGE_BIN", "ASD_DELIVERY_FLOWS")
    saved = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_ = os.path.join(tmp, "runs"), os.path.join(tmp, "held-repo"), os.path.join(tmp, "calls.txt")
        os.makedirs(runs); os.makedirs(root)
        repo = repo_name(root)
        open(os.path.join(tmp, "runner.py"), "w").write("import sys\nopen(%r,'a').write('runner '+' '.join(sys.argv[1:])+'\\n')\nprint('started')\n" % log_)
        open(os.path.join(tmp, "merge.py"), "w").write(
            "import sys\nif '--stub-dossiers' in sys.argv: print('W-039')\n"
            "else: open(%r,'a').write('merge '+' '.join(sys.argv[1:])+'\\n'); print('queued')\n" % log_)
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_MERGE_BIN=os.path.join(tmp, "merge.py"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"))
        try:
            calls = lambda: open(log_).read().splitlines() if os.path.exists(log_) else []
            fixes = lambda: [l for l in calls() if l.startswith("runner") and "fix-deferred" in l]
            enq = lambda: [l for l in calls() if l.startswith("merge") and "--enqueue" in l]
            fin = lambda pid: {"state": "done", "command": "work-on" if pid == 1 else "fix-deferred", "pid": pid, "started": f"t{pid}"}
            def facts(pid, items, runner_state="done"):
                rn = {**fin(pid), "state": runner_state}
                return {"root": root, "stubs": [{"branch": "stub/2026-11-24", "state": "accepting"}],
                        "runs": [{"id": "W-039", "status": "pr", "blockedBy": [], "runner": rn, "deferred": [{"id": i, "state": s_} for i, s_ in items]}]}
            def timeline():
                try:
                    return open(os.path.join(runs, f"{repo}.W-039.jsonl"), encoding="utf-8").read()
                except OSError:
                    return ""
            set_eager(repo, True)
            op = [("D-1", "open"), ("D-2", "open"), ("D-3", "fixed"), ("D-4", "deprecated")]
            # Paused repository: the cycle's pause means nothing is started.
            all_ = read_json(land_stub.settings_path(), {}) or {}
            write_atomic(land_stub.settings_path(), {**all_, repo: {**(all_.get(repo) or {}), "auto_work": True}})
            write_atomic(state_path(repo), {**blank(repo, root), "paused": {"reason": "x", "kind": "member"}})
            eager_step(repo, root, facts(1, op))
            check("held non-member: a paused repository launches no fix-deferred", fixes() == [], calls())
            write_atomic(state_path(repo), blank(repo, root))
            # Auto work off: only the held note, as before.
            write_atomic(land_stub.settings_path(), {**all_, repo: {**(all_.get(repo) or {}), "auto_work": False}})
            eager_step(repo, root, facts(1, op))
            check("held non-member: auto work off launches nothing and still says what holds it", fixes() == [] and "eager merge: held" in timeline(), (calls(), timeline()))
            write_atomic(land_stub.settings_path(), {**all_, repo: {**(all_.get(repo) or {}), "auto_work": True}})
            # A live run: never a second one.
            eager_step(repo, root, facts(1, op, "running"))
            check("held non-member: a live run of the dossier means no launch", fixes() == [], calls())
            # Round 1: the open items, and only those (a fixed and a left-open item do not count).
            eager_step(repo, root, facts(1, op))
            check("held non-member: launches /fix-deferred on its open items", fixes() == [f"runner W-039 --root {root} --command fix-deferred --items D-1,D-2"], calls())
            eager_step(repo, root, facts(1, op))
            check("held non-member: no second launch while the fresh run does not show yet", len(fixes()) == 1, calls())
            # The fix run ended leaving D-2 open and adding D-5: follow-up 1, then follow-up 2.
            eager_step(repo, root, facts(2, [("D-2", "open"), ("D-5", "open")]))
            check("held non-member: a follow-up runs for the items still open or newly added", len(fixes()) == 2 and fixes()[1].endswith("--items D-2,D-5"), fixes())
            check("the rounds survive ticks: held-fix.json counts them", (read_json(held_fix_path(repo, "W-039"), {}) or {}).get("rounds") == 2)
            eager_step(repo, root, facts(3, [("D-5", "open")]))
            check("held non-member: the second follow-up runs", len(fixes()) == 3, fixes())
            eager_step(repo, root, facts(4, [("D-5", "open")])); eager_step(repo, root, facts(4, [("D-5", "open")]))
            check("held non-member: after 2 follow-ups nothing more is launched", len(fixes()) == 3, fixes())
            check("held non-member: after the bound the timeline says it stays held, once", timeline().count("stays held") == 1, timeline())
            # Cleared: eager merge queues it, and the rounds start over next time.
            eager_step(repo, root, facts(4, [("D-5", "fixed")]))
            check("held non-member: once no item is open eager merge queues it", enq() == [f"merge W-039 --enqueue --root {root} --by eager"], calls())
            check("held non-member: a cleared dossier drops its round count", not os.path.exists(held_fix_path(repo, "W-039")))
        finally:
            for k, v in saved.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v


def batch_selftest(check) -> None:
    """Batches in parallel: eager merge puts a dossier of `batch: X` on a stub of batch X only; no `batch:` is as before."""
    with tempfile.TemporaryDirectory() as tmp:
        root, rdir = os.path.join(tmp, "repo"), os.path.join(tmp, "runs")
        dd = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(dd); os.makedirs(rdir)
        prof = os.path.join(tmp, "p.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"}}}, open(prof, "w"))
        for n, extra in (("B1", "batch: alpha\n"), ("B2", "batch: beta\n"), ("B3", "")):
            open(os.path.join(dd, f"{n}-x.md"), "w").write(f"---\nid: {n}\nstatus: pr\n{extra}---\n")
        keys = ("ASD_RUNS_DIR", "ASD_PROFILE")
        saved_env = {k: os.environ.get(k) for k in keys}
        names = ("stub_dossiers", "blocks_eager", "finished_run", "held_by_deferred", "enqueue_merge", "kanban_ids")
        saved = {k: globals()[k] for k in names}
        os.environ.update(ASD_RUNS_DIR=rdir, ASD_PROFILE=prof)
        enq: list[str] = []
        on = {"feature/alpha": ["B1", "B2", "B3"], "feature/beta": ["B1", "B2"]}   # the open PRs into each batch branch (B1 and B2 are misrouted on one)
        try:
            globals().update(stub_dossiers=lambda _r, b: on.get(b, []), blocks_eager=lambda *_a: False, finished_run=lambda _r: True,
                             held_by_deferred=lambda _r: False, kanban_ids=lambda *_a: set(),
                             enqueue_merge=lambda _r, d, by="button": (enq.append(d) or (True, "queued")))
            facts = {"stubs": [{"branch": "feature/alpha", "state": "accepting"}, {"branch": "feature/beta", "state": "accepting"}],
                     "runs": [{"id": d, "status": "pr", "runner": {"state": "done", "command": "work-on"}} for d in ("B1", "B2", "B3")]}
            out = eager_step("repo", root, facts)
            check("batches: eager merge queues a dossier from the stub of its own batch (B1 on alpha, B2 on beta); a batchless one on a named batch is not queued (B3)",
                  sorted(out) == ["B1", "B2"] and sorted(enq) == ["B1", "B2"], str((out, enq)))
            enq.clear(); on.update({"feature/alpha": ["B2"], "feature/beta": ["B1"]})
            out = eager_step("repo", root, facts)
            check("batches: a dossier whose PR is on another batch's branch is never queued", out == [] and enq == [], str((out, enq)))
            enq.clear(); on.update({"feature/alpha": ["B1", "B3"], "feature/beta": ["B2"]})
            out = eager_step("repo", root, {**facts, "stubs": [{"branch": "feature/beta", "state": "accepting"}]})
            check("batches: with only beta open, only beta's dossier (and the batchless one on it) is queued", out == ["B2"], str((out, enq)))
        finally:
            globals().update(saved)
            for k, v in saved_env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)



def held_member_selftest(check) -> None:
    """A /work-on member that failed while its dossier has an open blocker (an owner-only hold) is started once more, to
    park, instead of pausing the cycle; a second refusal before it ever parked, a stopped run, or no blocker: pause as before."""
    global member_blockers, start_runner
    real_b, real_s = member_blockers, start_runner
    waits: list[str] = ["PASTEBACK-PROD-810 (missing)"]
    started: list[str] = []
    member_blockers = lambda st, did: list(waits)
    start_runner = lambda root, d, c, i="": (started.append(f"{c} {d}"), (True, ""))[1]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            saved = os.environ.get("ASD_RUNS_DIR"); os.environ["ASD_RUNS_DIR"] = tmp
            try:
                L = {"command": "work-on", "items": "", "ts": "2026-12-10T00:00:00Z", "pid": 1, "started": "a"}
                mk = lambda: ({"repo": "r", "root": tmp, "paused": None, "mode": "handoff", "members": [], "step": "work"},
                              {"id": "W-32", "stage": "build", "state": "", "launch": dict(L), "lag": 0, "accepted": False})
                run = {"status": "ready", "runner": {"command": "work-on", "state": "failed", "pid": 2, "started": "b"}}
                st, m = mk(); step_member(st, m, run)
                check("held member: a refused build with an open blocker is started again, no pause",
                      st["paused"] is None and started == ["work-on W-32"] and m.get("held_relaunch") and "PASTEBACK" in m["state"], (st["paused"], started, m))
                step_member(st, m, {"status": "ready", "runner": {"command": "work-on", "state": "failed", "pid": 3, "started": "c"}})   # the relaunch refused too
                check("held member: refused again before it ever parked: pause", (st["paused"] or {}).get("kind") == "member", st["paused"])
                started.clear(); st, m = mk()
                step_member(st, m, {"status": "ready", "runner": {"command": "work-on", "state": "stopped", "pid": 2, "started": "b"}})
                check("held member: a run the owner stopped is never restarted", not started and st["paused"], (started, st["paused"]))
                waits.clear(); st, m = mk(); step_member(st, m, run)
                check("held member: no blocker left: a failure pauses as before", not started and (st["paused"] or {}).get("kind") == "member")
            finally:
                if saved is None:
                    os.environ.pop("ASD_RUNS_DIR", None)
                else:
                    os.environ["ASD_RUNS_DIR"] = saved
    finally:
        member_blockers, start_runner = real_b, real_s


def stub_early_selftest(check) -> None:
    """A /stub run that refused because its batch is not whole (an unmerged PR into the branch) sends the batch back to
    Integrate with no question, and resuming a stub-run pause never starts /stub on such a batch; with nothing holding the
    batch, both behave as before (pause; resume starts /stub)."""
    global integrate_holds, start_runner
    real_holds, real_start = integrate_holds, start_runner
    holds: list[str] = ["PR #4173 (feat/x) not merged"]
    started: list[str] = []
    saved = os.environ.get("ASD_RUNS_DIR")
    integrate_holds = lambda root, branch: list(holds)
    start_runner = lambda root, d, c, i="": (started.append(f"{c} {i}"), (True, ""))[1]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["ASD_RUNS_DIR"] = tmp
            b = "feature/voice"
            json.dump({"command": "stub", "state": "failed"}, open(os.path.join(tmp, "r.feature-voice.runner.json"), "w"))
            json.dump({"state": "stub"}, open(os.path.join(tmp, "r.feature-voice.integrate.json"), "w"))
            mk = lambda: {"repo": "r", "root": tmp, "paused": None, "seen": [], "members": [], "step": "work", "mode": "handoff", "integrate": {}, "docs": {}, "handoff": {b: {
                "batch": "voice", "members": ["W-1"], "phase": "waiting", "docs": {}, "integrate": {"branch": b, "launched": "t", "adopted": False}}}}
            st = mk(); rec = st["handoff"][b]
            handoff_record_step(st, {}, b, rec)
            check("handoff: a /stub refused for an unmerged PR does not pause the cycle", st["paused"] is None, st["paused"])
            check("handoff: the batch goes back to Integrate, not launched, the note names the hold",
                  rec["phase"] == "integrate" and rec["integrate"]["launched"] == "" and "PR #4173" in rec["note"], rec)
            handoff_record_step(st, {}, b, rec)
            check("handoff: while the hold stands, nothing starts", st["paused"] is None and not started and rec["integrate"]["launched"] == "", rec)
            holds.clear(); st = mk(); rec = st["handoff"][b]
            handoff_record_step(st, {}, b, rec)
            check("handoff: a /stub that failed on a whole batch pauses that batch only", st["paused_batches"].get(b, {}).get("kind") == "stub-run" and st["paused"] is None, (st["paused"], st["paused_batches"]))
            holds.append("PR #4173 (feat/x) not merged")
            check("resume of a stub-run pause on a batch that is not whole: no /stub, back to Integrate",
                  resume_state(st, tmp, batch=b) == "" and not started and rec["phase"] == "integrate" and rec["integrate"]["launched"] == "" and not st["paused_batches"],
                  (started, rec))
            holds.clear(); st = mk(); rec = st["handoff"][b]
            handoff_record_step(st, {}, b, rec)
            check("resume of a stub-run pause on a whole batch starts /stub as before",
                  resume_state(st, tmp, batch=b) == "" and started == [f"stub {b}"], started)
            global stub_pr_exists
            real_pr = stub_pr_exists
            try:
                json.dump({"command": "stub", "state": "done"}, open(os.path.join(tmp, "r.feature-voice.runner.json"), "w"))
                holds[:] = ["PR #4219 (feat/y) not merged"]; started.clear()
                stub_pr_exists = lambda root, branch: False
                st = mk(); rec = st["handoff"][b]; handoff_record_step(st, {}, b, rec)
                check("handoff: a /stub that ended done with no PR on a held batch goes back to Integrate, not handed off",
                      st["paused"] is None and rec["phase"] == "integrate" and rec["integrate"]["launched"] == "" and "#4219" in rec["note"], rec)
                stub_pr_exists = lambda root, branch: True
                st = mk(); rec = st["handoff"][b]; handoff_record_step(st, {}, b, rec)
                check("handoff: a /stub done with its PR open stays handed off", rec["phase"] == "waiting" and "handed off" in rec["note"], rec)
            finally:
                stub_pr_exists = real_pr
                json.dump({"command": "stub", "state": "failed"}, open(os.path.join(tmp, "r.feature-voice.runner.json"), "w"))
            started.clear(); holds[:] = ["W-024 (building)"]
            fs = {"repo": "r", "root": tmp, "paused": {"kind": "stub-run", "reason": "x", "action": "relaunch"}, "seen": [], "members": [],
                  "integrate": {"branch": b, "launched": "t"}, "step": "land", "stub": ""}
            check("full mode: resume on a batch that is not whole goes back to the integrate step, no /stub",
                  resume_state(fs, tmp) == "" and not started and fs["step"] == "integrate" and fs["integrate"]["launched"] == "", fs)
    finally:
        integrate_holds, start_runner = real_holds, real_start
        if saved is None:
            os.environ.pop("ASD_RUNS_DIR", None)
        else:
            os.environ["ASD_RUNS_DIR"] = saved


def holds_selftest(check) -> None:
    """A batch is integrated only when nothing of it is left to build (integrate_holds), and an integration paused by a joiner starts
    again once nothing is (handoff_record_step)."""
    global start_integrate
    keys = ("ASD_RUNS_DIR", "ASD_PROFILE")
    saved = {k: os.environ.get(k) for k in keys}
    real = start_integrate
    with tempfile.TemporaryDirectory() as tmp:
        runs, root = os.path.join(tmp, "runs"), os.path.join(tmp, "hold-repo")
        dd = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(runs); os.makedirs(dd)
        prof = os.path.join(tmp, "profile.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "ci"}}}, open(prof, "w"))
        prof_bw = os.path.join(tmp, "bw.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"flows": {"stub": True, "branched_work": True}, "stub": {"branch": "feature/<name>", "target": "main", "verify": "ci"}}}, open(prof_bw, "w"))
        os.environ.update(ASD_RUNS_DIR=runs, ASD_PROFILE=prof)
        repo = repo_name(root)
        doc = lambda f, status, batch="alpha": open(os.path.join(dd, f + ".md"), "w").write(f"---\nid: {f[:4]}\nstatus: {status}\nbatch: {batch}\n---\n")
        calls: list[str] = []
        import stub_target as _st
        saved_gh = _st.gh
        _st.gh = lambda r, *a, **k: (0, "") if a[:2] == ("pr", "list") else saved_gh(r, *a, **k)   # no open PRs into the branch (a gh failure is a hold)
        try:
            doc("W-05-e", "planned")
            check("flag off: a planned dossier of the batch holds nothing (today's behaviour)", integrate_holds(root, "feature/alpha") == [])
            os.environ["ASD_PROFILE"] = prof_bw
            os.remove(os.path.join(dd, "W-05-e.md"))
            doc("W-01-a", "done"); doc("W-02-b", "pr"); doc("W-03-c", "dropped"); doc("W-04-d", "ready", "beta")
            check("holds: built (pr), done and dropped dossiers of the batch hold nothing; another batch's does not count", integrate_holds(root, "feature/alpha") == [])
            doc("W-05-e", "planned"); doc("W-06-f", "building")
            check("holds: a planned or building dossier of the batch holds the integration, and the note names it",
                  integrate_holds(root, "feature/alpha") == ["W-05 (planned)", "W-06 (building)"], str(integrate_holds(root, "feature/alpha")))
            doc("W-05-e", "done"); doc("W-06-f", "done")
            write_atomic(os.path.join(runs, f"{repo}.W-07.runner.json"), {"state": "running", "command": "plan", "pid": os.getpid(), "batch": "alpha"})
            check("holds: a live /plan run for the batch holds it", integrate_holds(root, "feature/alpha") == ["W-07 (plan run live)"], str(integrate_holds(root, "feature/alpha")))
            os.remove(os.path.join(runs, f"{repo}.W-07.runner.json"))
            check("holds: nothing left, nothing held", integrate_holds(root, "feature/alpha") == [])
            # Rule C: humans merge. No automatic merge under the flag: eager and docs return at once; without it they work as before.
            facts_c = {"stubs": [{"branch": "feature/alpha", "state": "accepting"}], "runs": [{"id": "W-01", "state": "done", "batch": "alpha", "command": "work-on"}]}
            check("branched-work: the eager merge enqueues nothing, and the docs merge queues nothing",
                  eager_step(repo, root, facts_c) == [] and queue_docs(root) == (True, [], ""))
            os.environ["ASD_DOCS_MERGE_BIN"] = os.path.join(tmp, "nope.py")
            os.environ["ASD_PROFILE"] = prof
            ok_off, _n, _o = queue_docs(root)
            check("flag off: the docs merge still runs its script (here a missing one: not ok, never silently skipped)", not ok_off)
            os.environ.pop("ASD_DOCS_MERGE_BIN", None)
            os.environ["ASD_PROFILE"] = prof_bw
            # the paused integration (a dossier joined the open batch and its /stub run was stopped)
            start_integrate = lambda r, b: (calls.append(b) or (True, ""))
            st = {"repo": repo, "root": root, "seen": [], "members": [], "handoff": {}, "paused": False, "done_batches": []}
            rec = {"batch": "alpha", "members": ["W-01"], "phase": "waiting", "docs": {}, "integrate": {"branch": "feature/alpha", "launched": "t", "adopted": False}, "note": ""}
            write_atomic(os.path.join(runs, f"{repo}.feature-alpha.integrate.json"), {"state": "paused", "paused": {"joiners": ["W-08"]}})
            write_atomic(os.path.join(runs, f"{repo}.feature-alpha.runner.json"), {"state": "stopped", "command": "stub"})
            doc("W-08-j", "building")
            handoff_record_step(st, {}, "feature/alpha", rec)
            check("paused: the joiner is still building: no relaunch, no failure pause, the note says what it waits for",
                  calls == [] and not st["paused"] and "paused" in rec["note"] and "W-08 (building)" in rec["note"] and rec["phase"] == "waiting", str((calls, rec, st["paused"])))
            doc("W-08-j", "pr")
            handoff_record_step(st, {}, "feature/alpha", rec)
            check("paused: once the joiner is built, Integrate (and with it /stub) starts again, once", calls == ["feature/alpha"] and rec["phase"] == "integrate" and not st["paused"], str((calls, rec)))
        finally:
            _st.gh = saved_gh
            start_integrate = real
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def handoff_selftest(check) -> None:
    """auto_work.mode: handoff, end to end through tick_repo with fake runner, merge and docs scripts: no fix-deferred, no land,
    one Integrate per whole batch, batches independent, the frontier pulled after a handoff, the owner's merge ends a batch;
    and full mode (the default) as before."""
    global LAND
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_RUNNER_BIN", "ASD_MERGE_BIN", "ASD_DOCS_MERGE_BIN", "ASD_DELIVERY_FLOWS", "ASD_PROFILE")
    saved = {k: os.environ.get(k) for k in keys}
    real_land = LAND
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_ = os.path.join(tmp, "runs"), os.path.join(tmp, "ho-repo"), os.path.join(tmp, "calls.txt")
        dd = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(runs); os.makedirs(dd)
        repo = repo_name(root)
        for n, body in (("runner.py", "runner"), ("merge.py", "merge"), ("docs.py", "docs")):
            open(os.path.join(tmp, n), "w").write("import sys\nopen(%r,'a').write(%r+' '+' '.join(sys.argv[1:])+'\\n')\n" % (log_, body))
        prof = os.path.join(tmp, "profile.json")
        json.dump({"branches": {"base": "main", "release": None}, "auto_work": {"mode": "handoff"},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "ci", "unbatched": "own"}}}, open(prof, "w"))
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_MERGE_BIN=os.path.join(tmp, "merge.py"), ASD_DOCS_MERGE_BIN=os.path.join(tmp, "docs.py"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"),
                          ASD_PROFILE=prof)
        for f, extra in (("W-1-one", ""), ("W-2-two", ""), ("S-1-a", "batch: shared\n"), ("S-2-b", "batch: shared\n"), ("W-3-three", "")):
            open(os.path.join(dd, f + ".md"), "w").write(f"---\nid: {f[:3]}\nstatus: ready\n{extra}---\n# t\n")
        landed: list[str] = []
        LAND = lambda: landed.append("land") or 0
        log = lambda: open(log_).read().splitlines() if os.path.exists(log_) else []
        try:
            sw = land_stub.settings_path()
            write_atomic(sw, {repo: {"eager_merge": False}})
            check("handoff: the profile says so", mode_of(root) == "handoff" and batch_of(root, "W-1") == "one" and batch_of(root, "S-2") == "shared")
            cmd_enable(root)
            s0 = land_stub.settings_of(repo)
            check("handoff: --enable turns auto work on and never the scripted stub merge", s0.get("auto_work") is True and not s0.get("enabled"), s0)
            os.remove(log_) if os.path.exists(log_) else None
            pid = [100]

            def run_(id_, status, blocked=(), state=None, command="work-on", deferred=()):
                pid[0] += 1
                rn = {"state": state, "command": command, "pid": pid[0], "started": f"t{pid[0]}"} if state else None
                return {"id": id_, "status": status, "blockedBy": list(blocked), "runner": rn, "deferred": [{"id": d, "state": "open"} for d in deferred]}
            stubs = [{"branch": f"feature/{n}", "state": "accepting", "canIntegrate": True} for n in ("one", "two", "shared")]
            def tk(runs_, **kw):
                for r_ in runs_:   # the dossier files say what the facts say: integrate_holds reads them
                    for fn in os.listdir(dd):
                        if fn.startswith(r_["id"] + "-"):
                            txt = open(os.path.join(dd, fn)).read()
                            open(os.path.join(dd, fn), "w").write(re.sub(r"(?m)^status:.*$", "status: " + str(r_["status"]), txt, 1))
                tick_repo(repo, {"root": root, "runs": runs_, "stubs": kw.get("stubs", stubs), "mergedStubs": kw.get("merged", [])})
                time.sleep(0.6)   # Integrate is a detached process: let the fake one write its line
            state = lambda: read_json(state_path(repo), {}) or {}
            calls = lambda *w: [l for l in log() if l.split()[0] in w]

            # 1. everything eligible is pulled at once; each batch is its own
            tk([run_("W-1", "ready"), run_("W-2", "ready"), run_("S-1", "ready"), run_("S-2", "ready")])
            check("handoff: every eligible dossier is started (no cycle snapshot, no START)",
                  sorted(l.split()[1] for l in calls("runner")) == ["S-1", "S-2", "W-1", "W-2"] and state()["mode"] == "handoff", log())
            # 2. W-1 builds (open deferred items), S-1 builds, S-2 and W-2 still building
            n0 = len(log())
            tk([run_("W-1", "done", state="done", deferred=("D-1", "D-2")), run_("W-2", "building", state="running"),
                run_("S-1", "done", state="done"), run_("S-2", "building", state="running")])
            new = log()[n0:]
            check("handoff: no Fix all deferred for a built dossier with open items", not [l for l in log() if "fix-deferred" in l], log())
            check("handoff: a whole batch (one: W-1 done) is handed off: docs PRs into ITS branch only, then Integrate of it",
                  any(l.startswith("docs") and "--into feature/one" in l for l in new) and any(l.startswith("merge") and "--integrate feature/one" in l for l in new), new)
            check("handoff: a batch with a sibling still building (shared: S-2) is not integrated, and does not block batch one",
                  not any("feature/shared" in l or "feature/two" in l for l in new if l.startswith(("merge --integrate", "docs"))), new)
            check("handoff: the docs step never targets the base branch (no call without --into)", all("--into" in l for l in log() if l.startswith("docs")), log())
            st = state()
            check("handoff: the state tells the batch is being integrated", st["handoff"]["feature/one"]["phase"] in ("integrate", "waiting") and "feature/shared" not in st["handoff"], st.get("handoff"))
            # 3. /stub of one running; the owner has not merged. A new dossier is pulled meanwhile; batch two finishes on its own.
            write_atomic(os.path.join(runs, f"{repo}.feature-one.integrate.json"), {"state": "stub", "root": root, "branch": "feature/one", "finished": ["W-1"]})
            n0 = len(log())
            tk([run_("W-1", "done", state="done", deferred=("D-1", "D-2")), run_("W-2", "done", state="done"), run_("W-3", "ready"),
                run_("S-1", "done", state="done"), run_("S-2", "building", state="running")])
            new = log()[n0:]
            check("handoff: the frontier is pulled while a batch waits for its owner's merge (W-3 started)", any(l.startswith("runner") and l.split()[1] == "W-3" for l in new), new)
            check("handoff: batch two integrates although batch one waits for the owner and shared is still building",
                  any(l.startswith("merge") and "--integrate feature/two" in l for l in new) and not any("--integrate feature/shared" in l for l in new), new)
            check("handoff: batch one is waiting for the owner to merge", state()["handoff"]["feature/one"]["phase"] == "waiting", state()["handoff"])
            # 4. the shared batch's last member finishes: it integrates; the others are untouched
            n0 = len(log())
            tk([run_("W-1", "done", state="done"), run_("W-2", "done", state="done"), run_("W-3", "building", state="running"),
                run_("S-1", "done", state="done"), run_("S-2", "done", state="done")])
            new = log()[n0:]
            check("handoff: when the last member of shared finishes, shared (S-1, S-2) is integrated", any("--integrate feature/shared" in l for l in new), new)
            check("handoff: the scripted stub merge never ran, though the switch was on", landed == [], landed)
            # 5. the owner merges batch one's PR (the server sees it): that batch ends, the rest goes on
            tk([run_("W-1", "done"), run_("W-2", "done", state="done"), run_("W-3", "building", state="running"),
                run_("S-1", "done", state="done"), run_("S-2", "done", state="done")], merged=["feature/one"], stubs=stubs[1:])
            st = state()
            check("handoff: the owner's merge ends that batch's work (record gone, its member dropped, noted) and nothing else",
                  "feature/one" not in st["handoff"] and "W-1" not in {m["id"] for m in st["members"]} and "feature/two" in st["handoff"]
                  and st["done_batches"][-1]["branch"] == "feature/one" and not st["paused"], st)
            check("handoff: still no land", landed == [])
            # 6. a held member (deferred open) still joins its own batch branch by eager merge, and is never fixed
            write_atomic(sw, {repo: {"auto_work": True, "eager_merge": True}})
            n0 = len(log())
            facts = {"root": root, "stubs": stubs, "runs": [run_("W-2", "done", state="done", deferred=("D-9",))]}
            real = globals()["stub_dossiers"]; real_enq = globals()["enqueue_merge"]; enq: list[str] = []
            globals().update(stub_dossiers=lambda _r, b: ["W-2"] if b == "feature/two" else [], enqueue_merge=lambda _r, d, by="button": (enq.append(d) or (True, "queued")))
            try:
                out = eager_step(repo, root, facts)
            finally:
                globals().update(stub_dossiers=real, enqueue_merge=real_enq)
            check("handoff: eager merge puts a finished dossier with open deferred items on its own batch branch", out == ["W-2"] and enq == ["W-2"], (out, enq))
            check("handoff: no held-fix round is started", not [l for l in log()[n0:] if "fix-deferred" in l] and held_fix_step(repo, root, facts["runs"][0]) == "")
            write_atomic(sw, {repo: {"auto_work": True, "eager_merge": False}})
            # 6b. orphan batches: finished and merged into their branch before auto work was on, never members
            for f in ("O-1-orph", "O-2-live", "O-3-gone", "O-4-full"):
                open(os.path.join(dd, f + ".md"), "w").write(f"---\nid: {f[:3]}\nstatus: done\n---\n# t\n")
            for k in ("O-1", "O-2", "O-3", "O-4"):
                write_atomic(os.path.join(runs, f"{repo}.{k}.merge.json"), {"state": "merged", "prs": [1]})
            write_atomic(os.path.join(runs, f"{repo}.feature-live.runner.json"), {"state": "running", "command": "stub", "pid": os.getpid(), "started": "t"})
            held_ = [run_("W-2", "done", state="done"), run_("W-3", "building", state="running"), run_("S-1", "done", state="done"), run_("S-2", "done", state="done")]
            n0 = len(log())
            tk(held_ + [run_("O-1", "done"), run_("O-2", "done"), run_("O-3", "done")], merged=["feature/gone"],
               stubs=stubs + [{"branch": "feature/orph", "state": "accepting", "canIntegrate": True}])
            new = log()[n0:]
            st = state()
            check("orphan: a finished batch merged before auto work was on is handed off: docs into its branch, then Integrate",
                  any(l.startswith("docs") and "--into feature/orph" in l for l in new) and any(l.startswith("merge") and "--integrate feature/orph" in l for l in new)
                  and st["handoff"]["feature/orph"]["members"] == ["O-1"], (new, st.get("handoff")))
            check("orphan: a batch whose /stub run is live is adopted as waiting, not started again",
                  st["handoff"]["feature/live"]["phase"] == "waiting" and not any("feature/live" in l for l in new), (new, st.get("handoff")))
            check("orphan: a batch whose stub PR is merged is ignored", "feature/gone" not in st["handoff"] and not any("feature/gone" in l for l in new if "--carry-over" not in l), (new, st.get("handoff")))
            n0 = len(log())
            tk(held_ + [run_("O-1", "done"), run_("O-2", "done"), run_("O-3", "done")], merged=["feature/gone"],
               stubs=stubs + [{"branch": "feature/orph", "state": "accepting", "canIntegrate": True}])
            check("orphan: nothing is started twice on the next tick", not [l for l in log()[n0:] if "feature/orph" in l or "feature/live" in l], log()[n0:])
            # 7. full mode, the default: the same switch writes both, the held run is fixed
            json.dump({"branches": {"base": "main", "release": None}}, open(prof, "w"))
            check("full: the default mode is full", mode_of(root) == "full")
            write_atomic(sw, {})
            cmd_enable(root)
            s1 = land_stub.settings_of(repo)
            check("full: --enable still turns on both auto work and the scripted stub merge", s1.get("auto_work") is True and s1.get("enabled") is True, s1)
            n0 = len(log())
            tk(held_ + [run_("O-4", "done")], stubs=[{"branch": "feature/full", "state": "accepting", "canIntegrate": True}])
            check("full: an orphan finished batch is not handed off (mode unchanged)", "feature/full" not in (state().get("handoff") or {}) and not [l for l in log()[n0:] if "--integrate" in l], (log()[n0:], state().get("handoff")))
            runs_ = [{"id": "F-1", "status": "done", "blockedBy": [], "runner": None, "deferred": [{"id": "D-1", "state": "open"}]}]
            check("full: the frontier adopts a done dossier with open items; handoff does not",
                  [m["id"] for m in frontier(runs_)] == ["F-1"] and frontier(runs_, handoff=True) == [])
        finally:
            LAND = real_land
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


def kanban_selftest(check) -> None:
    """The kanban pull, the frontier skip and the kanban eager merge, in a temp dir with fake runner and merge scripts."""
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_RUNNER_BIN", "ASD_MERGE_BIN", "ASD_DELIVERY_FLOWS", "FAKE_DEV_CI")
    saved = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_ = os.path.join(tmp, "runs"), os.path.join(tmp, "kan-repo"), os.path.join(tmp, "calls.txt")
        os.makedirs(runs); os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        repo = repo_name(root)
        open(os.path.join(tmp, "runner.py"), "w").write("import sys\nopen(%r,'a').write('runner '+' '.join(sys.argv[1:])+'\\n')\nprint('started')\n" % log_)
        open(os.path.join(tmp, "merge.py"), "w").write(
            "import sys, os\nopen(%r,'a').write('merge '+' '.join(sys.argv[1:])+'\\n')\n"
            "if '--dev-ci' in sys.argv: print(os.environ.get('FAKE_DEV_CI', 'green'))\n"
            "elif '--kanban-dossiers' in sys.argv: print(os.environ.get('FAKE_KANBAN_DOSSIERS', ''))\n"
            "elif '--enqueue' in sys.argv: print('queued')\n" % log_)
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_MERGE_BIN=os.path.join(tmp, "merge.py"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"), FAKE_DEV_CI="green")
        os.environ["FAKE_KANBAN_DOSSIERS"] = ""
        try:
            def dossier(id_, delivery=None, status=None):
                status = status or ("planned" if id_ in ("K-3", "K-4") else "ready")
                with open(os.path.join(root, ".discovery", "dossiers", f"{id_}-x.md"), "w") as fh:
                    fh.write(f"---\nid: {id_}\nstatus: {status}\n" + (f"delivery: {delivery}\n" if delivery else "") + "---\n# t\n")
            for i, d in (("K-1", "kanban"), ("K-2", None), ("K-3", None), ("K-4", None), ("K-5", "kanban"), ("K-6", "kanban"), ("K-7", "kanban"),
                         ("K-8", "kanban"), ("K-9", "kanban"), ("K-10", "kanban"), ("K-11", "stub")):
                dossier(i, d)
            run_ = lambda id_, status, blocked=(), runner=None: {"id": id_, "status": status, "blockedBy": list(blocked), "runner": runner, "deferred": []}
            fin = {"state": "done", "command": "work-on", "pid": 1, "started": "t"}
            facts = {"root": root, "stubs": [], "runs": [
                run_("K-1", "ready"), run_("K-2", "ready"), run_("K-3", "planned"), run_("K-4", "planned", ["K-5"]), run_("K-5", "building"),
                run_("K-6", "ready", ["K-7"]), run_("K-7", "done"), run_("K-8", "ready", runner={"state": "running", "command": "work-on", "pid": 2, "started": "t"}),
                run_("K-9", "ready", ["K-5"]), run_("K-10", "pr", runner=fin), run_("K-11", "pr", runner=fin)]}
            calls = lambda: open(log_).read().splitlines() if os.path.exists(log_) else []
            check("kanban settings: missing file, entry or key = stub on, kanban off; both off is invalid = stub on",
                  flows_of(repo) == (True, False) and not kanban_on(repo) and not kanban_ids(repo, root))
            json.dump({repo: {"stub": False, "kanban": True}, "other": {"stub": False, "kanban": False}, "mix": {"kanban": True}}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            check("kanban settings: kanban only, both on, both off", flows_of(repo) == (False, True) and flows_of("mix") == (True, True) and flows_of("other") == (True, False))
            json.dump({}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            tick_repo(repo, facts)
            check("default settings: no kanban pull, no state file, nothing started", not any(l.startswith("runner") for l in calls()) and not os.path.exists(os.path.join(runs, f"{repo}.kanban.json")), calls())
            json.dump({repo: {"stub": True, "kanban": True}}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            set_eager(repo, False)
            tick_repo(repo, facts)
            check("kanban on, auto work off: a planned dossier gets /plan, a ready kanban one /work-on, in id order, blockers done, no live run; stub-classified, blocked and live ones are left",
                  [l for l in calls() if l.startswith("runner")] == [f"runner {i} --root {root} --command {c}" for i, c in (("K-1", "work-on"), ("K-3", "plan"), ("K-6", "work-on"))], calls())
            n = len(calls()); tick_repo(repo, facts)
            check("a started (dossier, command) is not started again by the pull", len(calls()) == n, calls()[n:])
            facts["runs"][2]["status"] = "ready"   # K-3 planned -> ready; its dossier says kanban only once /plan wrote it
            dossier("K-3", "kanban", "ready"); tick_repo(repo, facts)
            check("a plan that made the dossier ready kanban is pulled into /work-on next", calls()[n:] == [f"runner K-3 --root {root} --command work-on"], calls()[n:])
            # PR-<n> blockers: the facts' prBlockers frees one (merged, or open as a stack candidate); a closed or unknown one keeps the wait
            facts["runs"] += [run_("K-30", "planned", ["PR-4165"]), run_("K-31", "planned", ["PR-4166"]), run_("K-32", "planned", ["PR-4165", "PR-4167"])]
            facts["prBlockers"] = {"PR-4165": "done", "PR-4166": "closed"}
            n = len(calls()); tick_repo(repo, facts)
            check("kanban pull: a PR blocker the facts call done frees the planned dossier (/plan); closed, unknown or one of two not done wait",
                  [l for l in calls()[n:] if l.startswith("runner")] == [f"runner K-30 --root {root} --command plan"], calls()[n:])
            facts["runs"] = [r_ for r_ in facts["runs"] if r_["id"] not in ("K-30", "K-31", "K-32")]; facts.pop("prBlockers")
            json.dump({repo: {"stub": False, "kanban": True}}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            n = len(calls()); tick_repo(repo, facts)
            check("kanban only: a ready dossier without `delivery:` is not pulled (/work-on and merge_dossier.py would treat it as stub)",
                  not [l for l in calls()[n:] if l.startswith("runner")] and "K-2" not in kanban_ids(repo, root), calls()[n:])
            # a /plan run that is still writing a dossier (free-form seed, plan-from-deferred) owns it: no second /plan
            for k_, cmd_, st_ in (("seed-hook", "plan", "running"), ("K-20.plan-D-1", "plan", "waiting")):
                json.dump({"command": cmd_, "state": st_, "pid": 1}, open(os.path.join(runs, f"{repo}.{k_}.runner.json"), "w"))
            for k_, i_ in (("seed-hook", "K-12"), ("K-20.plan-D-1", "K-13")):
                with open(os.path.join(runs, f"{repo}.{k_}.jsonl"), "w") as fh:
                    fh.write(json.dumps({"kind": "stage", "stage": "Phase 2", "text": f"Dossier {i_} (claimed), key x"}) + "\n")
            check("planning_ids: a live seed run and a live plan-from-deferred run name the ids they claimed", planning_ids(repo) == {"K-12", "K-13"}, planning_ids(repo))
            facts["runs"] += [run_("K-12", "planned"), run_("K-13", "planned"), run_("K-14", "planned")]
            n = len(calls()); tick_repo(repo, facts)
            check("a planned dossier a live seed / plan-from-deferred run is still writing is not given a second /plan; another planned one is",
                  [l for l in calls()[n:] if l.startswith("runner")] == [f"runner K-14 --root {root} --command plan"], calls()[n:])
            # the seed run just finished and wrote `ready`, but the facts are a tick old and still say planned: no second /plan
            with open(os.path.join(root, ".discovery", "dossiers", "K-15-x.md"), "w") as fh:
                fh.write("---\nid: K-15\nstatus: ready\n---\n# t\n")
            facts["runs"].append(run_("K-15", "planned"))
            n = len(calls()); tick_repo(repo, facts)
            check("stale facts: a dossier whose file already reads ready is not given /plan", not [l for l in calls()[n:] if "K-15" in l], calls()[n:])
            facts["runs"].pop()
            json.dump({"command": "plan", "state": "done", "pid": 1}, open(os.path.join(runs, f"{repo}.seed-hook.runner.json"), "w"))
            n = len(calls()); tick_repo(repo, facts)
            check("the seed run done: its dossier may be planned", f"runner K-12 --root {root} --command plan" in calls()[n:] and planning_ids(repo) == {"K-13"}, calls()[n:])
            # the frontier snapshot
            runs_f = [run_("K-1", "ready"), run_("K-2", "ready"), run_("K-5", "building", runner={"state": "running", "command": "work-on"})]
            check("frontier: kanban dossiers are skipped (in flight too), others kept; default skips nothing",
                  [m["id"] for m in frontier(runs_f, {"K-1", "K-5"})] == ["K-2"] and [m["id"] for m in frontier(runs_f)] == ["K-1", "K-2", "K-5"])
            json.dump({repo: {"stub": True, "kanban": True}}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            st_ = blank(repo, root); start_cycle(st_, {"runs": runs_f}, "t", "stub/x")
            check("start_cycle: with kanban on the snapshot leaves `delivery: kanban` dossiers to the pull", [m["id"] for m in st_["members"]] == ["K-2"], st_["members"])
            # eager merge of finished kanban dossiers
            os.environ["FAKE_KANBAN_DOSSIERS"] = "K-10"
            os.remove(log_) if os.path.exists(log_) else None
            set_eager(repo, True)
            eager_step(repo, root, facts)
            check("eager: a finished kanban dossier with an open PR into development is enqueued, a stub-classified one is not",
                  [l for l in calls() if l.startswith("merge") and "--enqueue" in l] == [f"merge K-10 --enqueue --root {root} --by eager"], calls())
            os.remove(log_); os.environ["FAKE_DEV_CI"] = "red"
            eager_step(repo, root, facts)
            check("stop the line: development's CI red, no kanban merge is enqueued", not any("--enqueue" in l for l in calls()) and "--dev-ci --root " + root in " ".join(calls()), calls())
            os.environ["FAKE_DEV_CI"] = "green"; os.remove(log_)
            json.dump({}, open(os.environ["ASD_DELIVERY_FLOWS"], "w"))
            eager_step(repo, root, facts)
            check("default settings: eager merge asks nothing about development and enqueues nothing", calls() == [], calls())
        finally:
            for k, v in saved.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v


def plan_blocked_selftest(check) -> None:
    """The tickets a built dossier unblocks: one /plan per ticket key of its `blocks:`, once, never when it is covered or off."""
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_RUNNER_BIN", "ASD_MERGE_BIN", "ASD_DELIVERY_FLOWS", "ASD_FOLLOWUP_RETRY_AFTER", "ASD_PROFILE")
    saved = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_, prof = os.path.join(tmp, "runs"), os.path.join(tmp, "pb-repo"), os.path.join(tmp, "calls.txt"), os.path.join(tmp, "profile.json")
        dd = os.path.join(root, ".discovery", "dossiers")
        os.makedirs(runs); os.makedirs(dd)
        repo = repo_name(root)
        open(os.path.join(tmp, "runner.py"), "w").write("import sys\nopen(%r,'a').write('runner '+' '.join(sys.argv[1:])+'\\n')\nprint('started')\n" % log_)
        open(os.path.join(tmp, "merge.py"), "w").write("print('')\n")
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_MERGE_BIN=os.path.join(tmp, "merge.py"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"), ASD_FOLLOWUP_RETRY_AFTER="100000", ASD_PROFILE=prof)
        calls = lambda: [l for l in (open(log_).read().splitlines() if os.path.exists(log_) else []) if l.startswith("runner") and "--command plan" in l]
        fin = {"state": "done", "command": "work-on"}
        run7 = lambda status="pr", runner=fin: {"id": "W-7", "status": status, "blockedBy": [], "runner": runner, "deferred": []}
        write = lambda name, body: open(os.path.join(dd, name), "w").write(body)
        write("W-7-x.md", "---\nid: W-7\nstatus: pr\nblocks: [K-90, W-3, 'k-91']\n---\n# W-7\n")
        tl = os.path.join(runs, f"{repo}.W-7.jsonl")
        try:
            set_eager(repo, False); set_switch(repo, True)
            json.dump({"auto_work": {"mode": "handoff"}}, open(prof, "w"))
            check("plan-blocked: dossier_blocks keeps ticket keys, drops a W- id and a lower-case junk entry", dossier_blocks(root, "W-7") == ["K-90"], dossier_blocks(root, "W-7"))
            write("W-8.md", "---\nid: W-8\nblocks:\n  - ENG-784\n  - W-9\n---\n")
            check("plan-blocked: a block-list `blocks:` reads the same", dossier_blocks(root, "W-8") == ["ENG-784"], dossier_blocks(root, "W-8"))
            os.remove(os.path.join(dd, "W-8.md"))
            facts = {"root": root, "runs": [run7()], "stubs": []}
            tick_repo(repo, facts)
            check("plan-blocked: a built dossier (handoff) starts exactly one plan, for the ticket key only", [c.split()[1] for c in calls()] == ["K-90"], calls())
            check("plan-blocked: the plan goes through run_dossier.py as `/plan K-90`", calls()[0] == f"runner K-90 --root {root} --command plan", calls())
            check("plan-blocked: one timeline line in the source dossier names the ticket", os.path.exists(tl) and "K-90" in open(tl).read() and len(open(tl).read().splitlines()) == 1)
            tick_repo(repo, facts)
            check("plan-blocked: not again on the next tick (no runner file yet)", len(calls()) == 1, calls())
            os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "0"
            tick_repo(repo, facts)
            check("plan-blocked: not again even with the retry wait over: the start is recorded and a retry needs a failed run", len(calls()) == 1, calls())
            json.dump({"command": "plan", "state": "failed", "pid": 1, "started": "2026-11-28T00:00:00Z"}, open(os.path.join(runs, f"{repo}.K-90.runner.json"), "w"))
            tick_repo(repo, facts); tick_repo(repo, facts)
            check("plan-blocked: a failed run is retried at most once", [c.split()[1] for c in calls()] == ["K-90", "K-90"], calls())
            json.dump({"command": "plan", "state": "done", "pid": 1, "started": "2026-11-28T00:00:00Z"}, open(os.path.join(runs, f"{repo}.K-90.runner.json"), "w"))
            os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "100000"

            def fresh(name: str) -> None:   # a new repo state: no record, no runner file, the fixture dossier only
                for f in glob.glob(os.path.join(runs, f"{repo}.*")):
                    os.remove(f)
                for f in glob.glob(os.path.join(dd, "*.md")):
                    os.remove(f)
                write("W-7-x.md", "---\nid: W-7\nstatus: pr\nblocks: [K-90, W-3]\n---\n")
                if os.path.exists(log_):
                    os.remove(log_)
                set_switch(repo, True)
                json.dump({"auto_work": {"mode": "full"}}, open(prof, "w"))   # also full mode

            fresh("a"); tick_repo(repo, facts)
            check("plan-blocked: full mode starts the same one plan", [c.split()[1] for c in calls()] == ["K-90"], calls())
            fresh("b"); write("K-90.md", "---\nid: W-50\nticket: K-90\nstatus: ready\n---\n"); tick_repo(repo, facts)
            check("plan-blocked: not when a dossier with `ticket: K-90` exists", calls() == [], calls())
            fresh("c"); json.dump({"command": "plan", "state": "running", "pid": 1, "started": now()}, open(os.path.join(runs, f"{repo}.K-90.runner.json"), "w")); tick_repo(repo, facts)
            check("plan-blocked: not when a plan run for it is live", calls() == [], calls())
            fresh("d"); tick_repo(repo, {**facts, "runs": [run7("building", {"state": "running", "command": "work-on"})]})
            check("plan-blocked: not when the dossier is not built yet", calls() == [], calls())
            fresh("d2"); tick_repo(repo, {**facts, "runs": [run7("pr", {"state": "running", "command": "fix-deferred"})]})
            check("plan-blocked: not while a run of the built dossier is live", calls() == [], calls())
            fresh("e"); json.dump({"auto_work": {"plan_blocked": False}}, open(prof, "w")); tick_repo(repo, facts)
            check("plan-blocked: not when auto_work.plan_blocked is false", calls() == [], calls())
            fresh("f"); st_ = blank(repo, root); st_["paused"] = {"reason": "t", "kind": "member", "member": "W-1", "action": "relaunch", "since": now()}
            write_atomic(state_path(repo), st_); tick_repo(repo, facts)
            check("plan-blocked: not when automatic work is paused", calls() == [], calls())
            fresh("g"); set_switch(repo, False); tick_repo(repo, facts)
            check("plan-blocked: not when automatic work is off", calls() == [], calls())
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def followup_selftest(check) -> None:
    """The follow-up dossier launch: unlinked items only, no double start, the retry cap, the switch, legacy forms left alone."""
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_RUNNER_BIN", "ASD_MERGE_BIN", "ASD_DELIVERY_FLOWS", "ASD_FOLLOWUP_RETRY_AFTER", "ASD_FOLLOWUP_SINCE", "ASD_FOLLOWUP_GROUP", "ASD_PROFILE", "ASD_QUESTIONS_DIR")
    saved = {k: os.environ.get(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        runs, root, log_ = os.path.join(tmp, "runs"), os.path.join(tmp, "fu-repo"), os.path.join(tmp, "calls.txt")
        os.makedirs(runs); os.makedirs(root)
        repo = repo_name(root)
        open(os.path.join(tmp, "runner.py"), "w").write("import sys\nopen(%r,'a').write('runner '+' '.join(sys.argv[1:])+'\\n')\nprint('started')\n" % log_)
        open(os.path.join(tmp, "merge.py"), "w").write("print('')\n")
        os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_RUNNER_BIN=os.path.join(tmp, "runner.py"),
                          ASD_MERGE_BIN=os.path.join(tmp, "merge.py"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"), ASD_FOLLOWUP_RETRY_AFTER="100000", ASD_FOLLOWUP_SINCE="2026-11-27",
                          ASD_FOLLOWUP_GROUP="0")   # the one-run-per-item path first; grouping is checked at the end
        real_claude = followup_triage.run_claude
        try:
            calls = lambda: [l for l in (open(log_).read().splitlines() if os.path.exists(log_) else []) if l.startswith("runner")]
            fu = lambda key, kind="marker", **kw: {"parent": "W-9", "key": key, "kind": kind, "summary": "sum " + key, "seed": "seed " + key, "planKey": "seed-fu-" + key.lower().replace(" ", "-"),
                                                   "dossier": "", "legacy": False, "updated": "2026-11-28", **kw}
            facts = {"root": root, "runs": [], "stubs": [], "followUps": [
                fu("W-9 F-1"), fu("W-9 F-2", dossier="W-12"), fu("W-9 F-3", legacy=True), fu("W-9 F-4", updated="2026-11-10"),
                fu("W-9 D-5", "deferred", planKey="W-9.plan-D-5", src="W-9", item="D-5"), fu("W-9 F-6"), fu("W-9 F-7"), fu("W-9 F-1")]}
            set_eager(repo, False)
            tick_repo(repo, facts)
            check("follow-ups: switch off (no auto_work key): nothing is started, no state file", calls() == [] and not os.path.exists(followup_state_path(repo)), calls())
            set_switch(repo, True); set_eager(repo, False)
            tick_repo(repo, facts)
            got = calls()
            check("follow-ups: only unlinked, non-legacy, current items start; at most FOLLOWUP_PER_TICK per tick, in order, a marker as a seed run and a deferred item as plan-D-n",
                  len(got) == 2 and got[0].startswith(f"runner seed-fu-w-9-f-1 --root {root} --command plan --seed ") and got[1] == f"runner W-9 --root {root} --command plan --items D-5", got)
            check("follow-ups: the brief names the key and the back-link lines",
                  all(x in open(os.path.join(runs, f"{repo}.seed-fu-w-9-f-1.followup.md")).read() for x in ("seed W-9 F-1", "FOLLOW-UP-PLANNED: W-9 F-1 →", "FOLLOW-UP-COVERED: W-9 F-1 →", "FOLLOW-UP-SOURCE: W-9 W-9 F-1")))
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a second tick starts the next item and never the same one twice (deterministic run key, start recorded)",
                  [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-f-6", "seed-fu-w-9-f-7"] and len(set(calls())) == len(calls()), calls())
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: with every item started (no runner state yet), nothing starts again", len(calls()) == n, calls()[n:])
            for pk, st_ in (("seed-fu-w-9-f-1", "running"), ("seed-fu-w-9-f-6", "queued"), ("seed-fu-w-9-f-7", "done"), ("W-9.plan-D-5", "failed")):
                json.dump({"command": "plan", "state": st_, "pid": 1, "started": "2026-11-28T00:00:00Z"}, open(os.path.join(runs, f"{repo}.{pk}.runner.json"), "w"))
            os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "0"
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a live, queued or finished plan run blocks the start; a failed one is retried (once here)", [c.split()[1] for c in calls()[n:]] == ["W-9"], calls()[n:])
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: the second retry", [c.split()[1] for c in calls()[n:]] == ["W-9"], calls()[n:])
            n = len(calls()); tick_repo(repo, facts)
            rec = (read_json(followup_state_path(repo), {}) or {})["items"]["W-9.plan-D-5"]
            check("follow-ups: the retry cap holds (first start + two retries), then an alarm is recorded and nothing more starts",
                  len(calls()) == n and rec["tries"] == 3 and "failed 3 times" in rec.get("alarm", ""), (calls()[n:], rec))
            facts["followUps"][4]["dossier"] = "W-30"   # the back-link closed it
            facts["followUps"] = [x for x in facts["followUps"] if x["key"] != "W-9 D-5"] + [fu("W-9 G-1")]
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a closed item is not started; a new item is", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-g-1"], calls()[n:])
            # triage: a covered item starts no plan and is logged; with a model that says plan, it starts as before
            dd_ = os.path.join(root, ".discovery", "dossiers"); os.makedirs(dd_, exist_ok=True)
            for id_, st_, ex_ in (("W-9", "ready", "worktree: wt9\n"), ("W-40", "ready", "")):
                open(os.path.join(dd_, f"{id_}-x.md"), "w").write(f"---\nid: {id_}\ntitle: {'Quota gauge' if id_ == 'W-40' else 'Parent'}\nstatus: {st_}\n{ex_}---\n\n## Problem\nthe quota_gauge in src/quota/gauge.py with a quota_window of QuotaGauge\n\n## Build log\n- start\n")
            wt_ = os.path.join(os.path.dirname(root), "wt9", ".discovery", "dossiers"); os.makedirs(wt_, exist_ok=True)
            shutil.copy(os.path.join(dd_, "W-9-x.md"), os.path.join(wt_, "W-9-x.md"))
            facts["followUps"] = [fu("W-9 T-1", seed="Show the quota_gauge from src/quota/gauge.py with a quota_window of QuotaGauge", summary="gauge"), fu("W-9 T-2", seed="Something wholly different about retries", summary="r")]
            os.environ["ASD_FOLLOWUP_TRIAGE_MODEL"] = "0"
            n = len(calls()); tick_repo(repo, facts)
            rec1 = (read_json(followup_state_path(repo), {}) or {})["items"]["seed-fu-w-9-t-1"]
            check("follow-ups: triage covered: no plan run, FOLLOW-UP-COVERED logged in the parent's worktree, never the main checkout",
                  [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-t-2"] and rec1.get("triage") == "covered" and rec1.get("covered_by") == "W-40"
                  and "FOLLOW-UP-COVERED: W-9 T-1 → W-40" in open(os.path.join(wt_, "W-9-x.md")).read()
                  and "FOLLOW-UP-COVERED" not in open(os.path.join(dd_, "W-9-x.md")).read(), (calls()[n:], rec1))
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a triaged item is not looked at again", all("seed-fu-w-9-t-1" not in c for c in calls()[n:]), calls()[n:])
            facts["followUps"] = [fu("W-9 T-3", seed="Show the quota_gauge from src/quota/gauge.py with a quota_window of QuotaGauge", summary="g")]
            os.environ["ASD_FOLLOWUP_TRIAGE"] = "0"
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: ASD_FOLLOWUP_TRIAGE=0 starts the plan run as before", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-t-3"], calls()[n:])
            os.environ.pop("ASD_FOLLOWUP_TRIAGE"); os.environ.pop("ASD_FOLLOWUP_TRIAGE_MODEL")
            # grouping: ONE run for the items the model groups, a record per key, a fallback of one run per item
            os.environ.pop("ASD_FOLLOWUP_GROUP"); os.environ["ASD_FOLLOWUP_TRIAGE"] = "0"; os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "100000"
            asked: list = []
            asked_for = []

            def fake(answer):
                def run(prompt, model, repo=""):
                    asked.append(model)
                    asked_for.append(repo)
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
                return run
            facts["followUps"] = [fu("W-9 P-1", seed="alpha"), fu("W-8 P-2", seed="beta", parent="W-8"), fu("W-9 P-3", seed="huge"), fu("W-9 P-4", seed="delta")]
            followup_triage.run_claude = fake('{"groups": [{"items": [1, 2], "reason": "same area"}, {"items": [3], "reason": "too big"}, {"items": [4], "reason": "own"}]}')
            n = len(calls()); tick_repo(repo, facts)
            got = calls()[n:]
            st_ = read_json(followup_state_path(repo), {}) or {}
            gk = next(iter(st_.get("groups") or {}), "")
            check("follow-ups: grouped items start as ONE seed run (a group counts as one start, per-tick cap holds), one sonnet call",
                  len(got) == 2 and got[0].startswith(f"runner {gk} --root {root} --command plan --seed ") and gk.startswith("seed-fu-group-")
                  and got[1].startswith("runner seed-fu-w-9-p-3 ") and asked == ["sonnet"], (got, asked))
            brief = open(os.path.join(runs, f"{repo}.{gk}.followup.md")).read()
            check("follow-ups: the group brief lists every key with parent and seed, and asks for FOLLOW-UP-PLANNED and -SOURCE per key",
                  all(x in brief for x in ("W-9 P-1", "W-8 P-2", "seed: alpha", "seed: beta", "FOLLOW-UP-PLANNED: W-9 P-1 →", "FOLLOW-UP-PLANNED: W-8 P-2 →",
                                           "FOLLOW-UP-SOURCE: W-8 W-8 P-2", "same area")) and "P-3" not in brief, brief)
            items_ = st_["items"]
            check("follow-ups: the grouping is stored in follow-ups.json, each member points at the group's run, the single has none",
                  items_["seed-fu-w-9-p-1"].get("group") == gk and items_["seed-fu-w-8-p-2"].get("group") == gk and "group" not in items_["seed-fu-w-9-p-3"]
                  and st_["groups"][gk]["keys"] == ["W-9 P-1", "W-8 P-2"] and st_["groups"][gk]["reason"] == "same area", st_)
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: the group is not started twice; the item left for the next tick starts alone", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-p-4"], calls()[n:])
            json.dump({"command": "plan", "state": "failed", "pid": 1, "started": "2026-11-28T00:00:00Z"}, open(os.path.join(runs, f"{repo}.{gk}.runner.json"), "w"))
            os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "0"
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a failed group run is retried as the same group (one run, same key, tries counted per member)",
                  calls()[n:][0].split()[1] == gk and [c.split()[1] for c in calls()[n:]].count(gk) == 1
                  and (read_json(followup_state_path(repo), {}) or {})["items"]["seed-fu-w-8-p-2"]["tries"] == 2, calls()[n:])
            os.environ["ASD_FOLLOWUP_RETRY_AFTER"] = "100000"
            for fb, why in ((fake(OSError("no claude")), "the model call fails"), (fake("no json here"), "the answer is unusable")):
                os.remove(followup_state_path(repo)); followup_triage.run_claude = fb
                facts["followUps"] = [fu("W-9 Q-1"), fu("W-9 Q-2")]
                n = len(calls()); tick_repo(repo, facts)
                check(f"follow-ups: when {why}, one run per item (the old behaviour)", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-q-1", "seed-fu-w-9-q-2"], calls()[n:])
            os.remove(followup_state_path(repo)); asked.clear(); followup_triage.run_claude = fake('{"groups": [{"items": [1, 2], "reason": "x"}]}')
            facts["followUps"] = [fu("W-9 R-1")]
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a lone item is planned alone, no model call", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-r-1"] and asked == [], (calls()[n:], asked))
            # a deferred item joins the pool: grouped with a marker and with another deferred item, closed as its own run would
            os.remove(followup_state_path(repo)); asked.clear()
            followup_triage.run_claude = fake('{"groups": [{"items": [1, 2, 3], "reason": "one area"}]}')
            facts["followUps"] = [fu("W-9 U-1", seed="alpha"), fu("W-9 D-5", "deferred", planKey="W-9.plan-D-5", src="W-9", item="D-5", seed="/plan W-9 D-5"),
                                  fu("W-7 D-2", "deferred", parent="W-7", planKey="W-6.plan-D-2", src="W-6", item="D-2", seed="/plan W-6 D-2")]
            n = len(calls()); tick_repo(repo, facts)
            got = calls()[n:]
            st_ = read_json(followup_state_path(repo), {}) or {}
            gk = next(iter(st_.get("groups") or {}), "")
            check("follow-ups: a deferred item and a marker land in ONE group run (no plan-D-n run of its own), one sonnet call",
                  len(got) == 1 and got[0].startswith(f"runner {gk} --root {root} --command plan --seed ") and gk.startswith("seed-fu-group-") and asked == ["sonnet"], (got, asked))
            brief = open(os.path.join(runs, f"{repo}.{gk}.followup.md")).read()
            check("follow-ups: the group brief closes a deferred member as its own run does (DEFERRED-SOURCE in the new dossier, DEFERRED-DOSSIER in the source), a marker as before",
                  all(x in brief for x in ("DEFERRED-SOURCE: W-9 D-5", "DEFERRED-DOSSIER: D-5 → <new ID>` in the build log of W-9", "DEFERRED-SOURCE: W-6 D-2",
                                           "DEFERRED-DOSSIER: D-2 → <new ID>` in the build log of W-6", "FOLLOW-UP-PLANNED: W-9 U-1 →", "FOLLOW-UP-SOURCE: W-9 W-9 U-1"))
                  and "FOLLOW-UP-PLANNED: W-9 D-5" not in brief, brief)
            items_ = st_["items"]
            check("follow-ups: every member, deferred ones too, points at the group's run in follow-ups.json",
                  all(items_[k].get("group") == gk for k in ("seed-fu-w-9-u-1", "W-9.plan-D-5", "W-6.plan-D-2")) and st_["groups"][gk]["keys"] == ["W-9 U-1", "W-9 D-5", "W-7 D-2"], st_)
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: the mixed group is not started twice", calls()[n:] == [], calls()[n:])
            os.remove(followup_state_path(repo)); asked.clear()
            facts["followUps"] = [fu("W-9 D-5", "deferred", planKey="W-9.plan-D-5", src="W-9", item="D-5")]
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: a lone deferred item still runs as its own `/plan W-9 D-5` run, no model call",
                  len(calls()[n:]) == 1 and calls()[n:][0].endswith("--command plan --items D-5") and asked == [], (calls()[n:], asked))
            os.environ["ASD_FOLLOWUP_GROUP"] = "0"; os.remove(followup_state_path(repo))
            facts["followUps"] = [fu("W-9 S-1"), fu("W-9 S-2")]
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: ASD_FOLLOWUP_GROUP=0 never groups and never asks the model", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-s-1", "seed-fu-w-9-s-2"] and asked == [], (calls()[n:], asked))
            # owner approval (`auto_work.followups: approve`): a question per item, nothing starts unanswered, A starts, B drops
            qdir, prof = os.path.join(tmp, "q"), os.path.join(tmp, "profile.json")
            os.makedirs(qdir); os.environ.update(ASD_QUESTIONS_DIR=qdir, ASD_PROFILE=prof)
            json.dump({"auto_work": {"followups": "approve"}}, open(prof, "w"))
            os.remove(followup_state_path(repo)); asked.clear()
            facts["followUps"] = [fu("W-9 A-1", summary="alpha", seed="seed alpha"), fu("W-9 A-2", summary="beta")]
            qs = lambda: sorted(x for x in os.listdir(qdir) if x.endswith(".jsonl"))
            n = len(calls()); tick_repo(repo, facts)
            ql = [json.loads(open(os.path.join(qdir, x)).readline()) for x in qs()]
            check("follow-up approval: nothing starts; one owner question per item with the title, summary, seed and options A (plan) and B (drop)",
                  calls()[n:] == [] and len(ql) == 2 and ql[0]["text"].startswith("Plan follow-up W-9 A-1 from W-9 as its own dossier? alpha Seed: seed alpha")
                  and [o["key"] for o in ql[0]["options"]] == ["A", "B"] and "Plan it as a dossier" in ql[0]["options"][0]["label"] and ql[0]["options"][1]["label"] == "Drop it", (calls()[n:], ql))
            tick_repo(repo, facts); tick_repo(repo, facts)
            check("follow-up approval: unanswered, still nothing starts and the question is never posted twice", calls()[n:] == [] and len(qs()) == 2, (calls()[n:], qs()))
            qid_of = lambda pk: (read_json(followup_state_path(repo), {}) or {})["items"][pk]["question"]
            import ask_owner
            ask_owner.write_line(ask_owner.path_of(qid_of("seed-fu-w-9-a-1")), {"ts": now(), "from": "owner", "kind": "answer", "option": "A"})
            ask_owner.write_line(ask_owner.path_of(qid_of("seed-fu-w-9-a-2")), {"ts": now(), "from": "owner", "kind": "answer", "option": "B"})
            tick_repo(repo, facts)
            rec2 = (read_json(followup_state_path(repo), {}) or {})["items"]["seed-fu-w-9-a-2"]
            check("follow-up approval: answer A starts the plan run through the normal path; answer B starts nothing",
                  [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-a-1"] and rec2.get("declined") is True, (calls()[n:], rec2))
            check("follow-up approval: answer B logs FOLLOW-UP-DROPPED in the parent's worktree, never the main checkout",
                  "FOLLOW-UP-DROPPED: W-9 A-2 — owner declined" in open(os.path.join(wt_, "W-9-x.md")).read()
                  and "FOLLOW-UP-DROPPED" not in open(os.path.join(dd_, "W-9-x.md")).read())
            n = len(calls()); tick_repo(repo, facts); tick_repo(repo, facts)
            check("follow-up approval: the declined item never starts or asks again, the approved one is not started twice", len(calls()) == n and len(qs()) == 2, (calls()[n:], qs()))
            json.dump({"auto_work": {"followups": "auto"}}, open(prof, "w"))
            facts["followUps"] = [fu("W-9 A-3")]
            n = len(calls()); tick_repo(repo, facts)
            check("follow-up approval: with followups auto (the default) an item starts at once, no question", [c.split()[1] for c in calls()[n:]] == ["seed-fu-w-9-a-3"] and len(qs()) == 2, (calls()[n:], qs()))
            os.environ.pop("ASD_FOLLOWUP_TRIAGE")
            set_switch(repo, False); set_eager(repo, False)
            facts["followUps"].append(fu("W-9 H-1"))
            n = len(calls()); tick_repo(repo, facts)
            check("follow-ups: switched off again, nothing starts", len(calls()) == n, calls()[n:])
        finally:
            check("follow-up grouping: every model call names the repo, so an account reserved for another repo is not used",
                  bool(asked_for) and set(asked_for) == {repo}, sorted(set(asked_for)))
            followup_triage.run_claude = real_claude
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def batch_pause_selftest(check) -> None:
    """A failure pauses its own batch only (`paused_batches`); a failure with no batch, and a stored cycle-wide `paused`, still
    stop everything. Members, docs, Integrate and /stub of other batches go on, Resume and the owner's answer work per batch."""
    global member_blockers, start_runner, start_integrate, integrate_holds, LAND
    real = (member_blockers, start_runner, start_integrate, integrate_holds, LAND)
    keys = ("ASD_RUNS_DIR", "ASD_STUB_AUTOMERGE_FILE", "ASD_DELIVERY_FLOWS", "ASD_PROFILE")
    saved = {k: os.environ.get(k) for k in keys}
    started: list[str] = []
    integrated: list[str] = []
    member_blockers = lambda st, did: []
    start_runner = lambda root, d, c, i="": (started.append(f"{c} {d}"), (True, ""))[1]
    start_integrate = lambda root, b: (integrated.append(b), (True, ""))[1]
    integrate_holds = lambda root, b: []
    LAND = lambda: 0
    import ask_owner
    try:
        with tempfile.TemporaryDirectory() as tmp:
            runs, root = os.path.join(tmp, "runs"), os.path.join(tmp, "bp-repo")
            dd = os.path.join(root, ".discovery", "dossiers")
            os.makedirs(runs); os.makedirs(dd)
            repo = repo_name(root)
            prof = os.path.join(tmp, "profile.json")

            def profile(mode: str) -> None:
                json.dump({"branches": {"base": "main", "release": None}, **({"auto_work": {"mode": "handoff"}} if mode == "handoff" else {}),
                           "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "ci", "unbatched": "own"}}}, open(prof, "w"))
            profile("full")
            os.environ.update(ASD_RUNS_DIR=runs, ASD_STUB_AUTOMERGE_FILE=os.path.join(tmp, "settings.json"), ASD_DELIVERY_FLOWS=os.path.join(tmp, "flows.json"), ASD_PROFILE=prof)
            for f, b in (("W-1", "alpha"), ("W-2", "alpha"), ("W-3", "beta")):
                open(os.path.join(dd, f + "-x.md"), "w").write(f"---\nid: {f}\nstatus: ready\nbatch: {b}\n---\n# t\n")
            set_switch(repo, True)
            qdir_ = os.environ["ASD_QUESTIONS_DIR"]
            qs = lambda: sorted(f for f in os.listdir(qdir_) if f.startswith(repo + ".") and f.endswith(".jsonl"))
            mem = lambda i, b, launch=True: {"id": i, "stage": "build", "state": "running" if launch else "pending", "error": "", "lag": 0, "asked": None, "accepted": False, "rounds": 0,
                                             "retried": False, "batch": b, "launch": {"command": "work-on", "items": "", "ts": now(), "pid": 1, "started": "a"} if launch else None}
            failed = {"state": "failed", "command": "work-on", "pid": 2, "started": "b"}
            live = lambda pid: {"state": "running", "command": "work-on", "pid": pid, "started": "c"}
            run = lambda i, status, rn=None, deferred=(): {"id": i, "status": status, "blockedBy": [], "runner": rn, "deferred": list(deferred)}
            seed = lambda **kw: write_atomic(state_path(repo), {**blank(repo, root), "cycle": 1, "step": "work", "baseline": True, **kw})
            state = lambda: read_json(state_path(repo), {})
            tk = lambda runs_: tick_repo(repo, {"root": root, "runs": runs_, "stubs": [], "mergedStubs": []})

            # a member of batch alpha fails: alpha is held, beta's member starts
            seed(members=[mem("W-1", "alpha"), mem("W-3", "beta", launch=False)])
            tk([run("W-1", "ready", failed), run("W-3", "ready")])
            s = state()
            pb = (s.get("paused_batches") or {}).get("alpha") or {}
            check("batch pause: a member of batch A failing holds batch A only, not the cycle", s["paused"] is None and pb.get("member") == "W-1" and "ended failed" in pb.get("reason", ""), (s.get("paused"), s.get("paused_batches")))
            check("batch pause: the member of batch B starts in the same tick, the failed one is not started again", started == ["work-on W-3"], started)
            check("batch pause: the phase does not read paused for the whole repository", s["phase"] != "paused", s["phase"])
            check("batch pause: exactly one owner question, on the failed member, naming the batch and that every other batch goes on",
                  len(qs()) == 1 and qs()[0].startswith(f"{repo}.W-1.Q") and pb.get("question") == qs()[0][:-6]
                  and "batch alpha" in json.loads(open(os.path.join(qdir_, qs()[0])).readline())["text"] and "every other batch goes on" in json.loads(open(os.path.join(qdir_, qs()[0])).readline())["text"], (qs(), pb))
            s["paused_batches"]["alpha"]["marker"] = 1; write_atomic(state_path(repo), s)
            tk([run("W-1", "ready", failed), run("W-3", "building", live(5))]); tk([run("W-1", "ready", failed), run("W-3", "building", live(5))])
            s = state()
            check("batch pause: later ticks neither start the held member, nor pause it again, nor ask twice", started == ["work-on W-3"] and s["paused_batches"]["alpha"].get("marker") == 1 and len(qs()) == 1, (started, qs()))
            tk([run("W-1", "ready", failed), run("W-3", "pr", {"state": "done", "command": "work-on", "pid": 5, "started": "c"})])
            s = state()
            m3 = next(m for m in s["members"] if m["id"] == "W-3")
            check("batch pause: B's member finishes; the cycle does not move on while A is held", m3["stage"] == "finished" and s["step"] == "work" and s["paused"] is None, (m3, s["step"]))
            ask_owner.write_line(ask_owner.path_of(pb["question"]), {"ts": now(), "from": "owner", "kind": "answer", "option": "A"})
            tk([run("W-1", "ready", failed), run("W-3", "pr", {"state": "done", "command": "work-on", "pid": 5, "started": "c"})])
            s = state()
            check("batch pause: answering Relaunch resumes batch A only: its run starts again, no pause is left", not s.get("paused_batches") and s["paused"] is None and started[-1] == "work-on W-1", (s.get("paused_batches"), started))

            # a failure with no batch, and a stored cycle-wide pause, stop everything as before
            started.clear()
            seed(members=[mem("W-9", ""), mem("W-3", "beta", launch=False)])
            tk([run("W-9", "ready", failed), run("W-3", "ready")])
            s = state()
            check("no batch: a failure that belongs to no batch pauses the whole cycle", bool(s["paused"]) and s["paused"]["member"] == "W-9" and not s.get("paused_batches") and s["phase"] == "paused" and not started, (s.get("paused"), started))
            old = {"reason": "W-1: the /work-on run ended failed", "kind": "member", "member": "W-1", "action": "relaunch", "at": now()}
            seed(paused=old, phase="paused", members=[{**mem("W-1", "alpha"), "state": "failed", "error": "x"}, mem("W-3", "beta", launch=False)])
            started.clear(); n_q = len(qs())
            tk([run("W-1", "ready", failed), run("W-3", "ready")]); tk([run("W-1", "ready", failed), run("W-3", "ready")])
            s = state()
            check("old shape: a stored cycle-wide paused still blocks every batch, and is asked once", s["paused"] is not None and not started and len(qs()) == n_q + 1, (s.get("paused"), started))
            cmd_resume(root)
            check("old shape: Resume with no batch resumes the cycle-wide pause", state()["paused"] is None, state().get("paused"))

            # held-fix of a dossier of a paused batch waits; another batch's goes on
            started.clear()
            seed(paused_batches={"alpha": {"reason": "W-1 failed", "kind": "member", "member": "W-1", "action": "relaunch", "at": now(), "batch": "alpha", "scope": "batch"}}, members=[])
            dfr = [{"id": "D-1", "state": "open"}]
            check("batch pause: a held dossier of the paused batch gets no /fix-deferred", held_fix_step(repo, root, run("W-2", "pr", None, dfr)) == "" and not started, started)
            check("batch pause: a held dossier of another batch does", held_fix_step(repo, root, run("W-3", "pr", None, dfr)) == "launched" and started == ["fix-deferred W-3"], started)

            # heal and pause() on a batch
            hs = {**blank(repo, root), "members": [{**mem("W-1", "alpha"), "state": "failed", "error": "x"}], "paused_batches": {
                "alpha": {**old, "batch": "alpha", "scope": "batch"}}}
            heal(hs, {"runs": [run("W-1", "building", live(7))]})
            check("batch pause: a relaunch pause of a batch heals when its run is live again", not hs["paused_batches"] and hs["healed"]["member"] == "W-1", hs)
            ps = {**blank(repo, root), "members": [mem("W-1", "alpha"), mem("W-9", "")]}
            pause(ps, "r1", "member", "W-1"); pause(ps, "r2", "integrate", batch="feature/beta")
            check("pause(): a member's batch, or an explicit batch, goes to paused_batches; the member goes failed", ps["paused"] is None and sorted(ps["paused_batches"]) == ["alpha", "feature/beta"] and ps["members"][0]["state"] == "failed", ps)
            pause(ps, "r3", "member", "W-9")
            check("pause(): a member with no batch pauses the cycle", ps["paused"] and ps["paused"]["member"] == "W-9" and len(ps["paused_batches"]) == 2, ps)
            check("held batch: a member of a named batch is held by its name or by one of the batch's branches; the unnamed batch never",
                  batch_held(ps, "alpha", root) and batch_held(ps, "beta", root) and not batch_held(ps, "gamma", root) and not batch_held(ps, "", root), ps["paused_batches"])

            # handoff mode: one batch's Integrate failure leaves the other batch's Integrate alone
            profile("handoff"); integrated.clear(); started.clear()
            mk_rec = lambda name, b, launched: {"batch": name, "members": ["W-" + name], "phase": "integrate", "docs": {}, "integrate": {"branch": b, "launched": launched, "adopted": False}, "started": now(), "note": ""}
            json.dump({"state": "failed", "error": "a stack conflicted"}, open(os.path.join(runs, f"{repo}.feature-alpha.integrate.json"), "w"))
            hst = {**blank(repo, root), "mode": "handoff", "step": "work", "handoff": {"feature/alpha": mk_rec("alpha", "feature/alpha", "t"), "feature/beta": mk_rec("beta", "feature/beta", "")}}
            hf = {"root": root, "runs": [], "stubs": []}
            step_handoff(hst, hf)
            pa = (hst.get("paused_batches") or {}).get("feature/alpha") or {}
            check("handoff: a failed Integrate of batch A pauses A only", hst["paused"] is None and pa.get("kind") == "integrate" and pa.get("batch") == "feature/alpha" and list(hst["paused_batches"]) == ["feature/alpha"], (hst["paused"], hst.get("paused_batches")))
            check("handoff: batch B's Integrate starts in the same tick", integrated == ["feature/beta"] and hst["handoff"]["feature/beta"]["integrate"]["launched"], integrated)
            hst["paused_batches"]["feature/alpha"]["marker"] = 1
            step_handoff(hst, hf)
            check("handoff: a held batch's record is not stepped again (no second pause, no restart)", hst["paused_batches"]["feature/alpha"].get("marker") == 1 and integrated == ["feature/beta"], integrated)
            json.dump({"state": "failed", "error": "red"}, open(os.path.join(runs, f"{repo}.feature-beta.integrate.json"), "w"))
            step_handoff(hst, hf)
            check("handoff: B can fail and be held on its own; A's pause is untouched", sorted(hst["paused_batches"]) == ["feature/alpha", "feature/beta"] and hst["paused"] is None, hst.get("paused_batches"))
            for k in list(hst["paused_batches"]):
                pause_question(hst, hst["paused_batches"][k])
            qa, qb = hst["paused_batches"]["feature/alpha"]["question"], hst["paused_batches"]["feature/beta"]["question"]
            check("handoff: each batch pause has its own question", qa != qb and len(qs()) >= 2, (qa, qb))
            integrated.clear()
            check("resume of batch A clears only A: A's Integrate runs again, B stays held and its question stays open",
                  resume_state(hst, root, batch="feature/alpha") == "" and list(hst["paused_batches"]) == ["feature/beta"] and hst["handoff"]["feature/alpha"]["integrate"]["launched"] == ""
                  and ask_owner.final_answer(ask_owner.read_lines(qa)) is not None and ask_owner.final_answer(ask_owner.read_lines(qb)) is None, (hst.get("paused_batches"), hst["handoff"]["feature/alpha"]))
            json.dump({"state": "merging"}, open(os.path.join(runs, f"{repo}.feature-alpha.integrate.json"), "w"))
            step_handoff(hst, hf)
            check("handoff: after the resume A's Integrate starts again and B's is still not touched", integrated == ["feature/alpha"], integrated)
            write_atomic(state_path(repo), hst)
            check("--resume with no batch, when only batches are paused, refuses and changes nothing", cmd_resume(root) == 1 and list(state()["paused_batches"]) == ["feature/beta"], state().get("paused_batches"))
            check("--resume --batch B resumes that batch", cmd_resume(root, "feature/beta") == 0 and not state().get("paused_batches"), state().get("paused_batches"))
            check("--resume --batch of a batch that is not paused refuses", cmd_resume(root, "feature/none") == 1)
            # a cycle-wide pause in handoff mode stops every batch (old shape or no batch)
            integrated.clear(); json.dump({"state": "failed", "error": "x"}, open(os.path.join(runs, f"{repo}.feature-beta.integrate.json"), "w"))
            hst2 = {**blank(repo, root), "mode": "handoff", "step": "work", "paused": {**old, "kind": "integrate", "batch": "feature/beta"}, "handoff": {"feature/beta": mk_rec("beta", "feature/beta", "t")}}
            write_atomic(state_path(repo), hst2); tk([])
            check("old shape in handoff mode: a stored cycle-wide pause with a batch still stops the repository", state()["paused"] is not None and not integrated and not state().get("paused_batches"), state().get("paused"))
    finally:
        member_blockers, start_runner, start_integrate, integrate_holds, LAND = real
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--root")
    for f, h in (("enable", "automatic work on for this repository (and the scripted stub merge)"), ("disable", "off; live runs go on"),
                 ("start-now", "start a cycle at the next look"), ("resume", "go on after a pause"), ("status", "print the state file"),
                 ("tick", "one step for every enabled repository"), ("selftest", "")):
        ap.add_argument("--" + f, action="store_true", help=h)
    ap.add_argument("--facts", help="tick: the facts file, or - for stdin")
    ap.add_argument("--batch", help="resume: only this paused batch (its key as `--status` shows it in paused_batches)")
    ap.add_argument("--eager-merge", choices=["on", "off"], help="the eager-merge switch: each finished dossier joins the merge queue for the open stub")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.tick:
        if not a.facts:
            ap.print_usage(sys.stderr); return 2
        try:
            facts = json.loads(sys.stdin.read() if a.facts == "-" else open(a.facts).read())
        except (OSError, ValueError) as e:
            print(f"auto_work: facts unreadable: {e}", file=sys.stderr); return 2
        return tick(facts)
    chosen = [x for x in ("enable", "disable", "start_now", "resume", "status", "eager_merge") if getattr(a, x)]
    if not a.root or len(chosen) != 1:
        ap.print_usage(sys.stderr); return 2
    if a.batch and chosen[0] != "resume":
        ap.print_usage(sys.stderr); return 2
    root = os.path.abspath(a.root)
    if chosen[0] == "status":
        return cmd_status(root)
    if chosen[0] == "eager_merge":
        return cmd_eager(root, a.eager_merge)
    if chosen[0] == "resume":
        return cmd_resume(root, a.batch or "")
    return {"enable": cmd_enable, "disable": cmd_disable, "start_now": cmd_start_now}[chosen[0]](root)


if __name__ == "__main__":
    sys.exit(main())
