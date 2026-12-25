#!/usr/bin/env python3
"""The mechanical loops of /plan Phases 5, 6 and 8, one call each.

The orchestrator used to run a check, read the output, fix, run again, and
assemble the stub branch, the reviewer payload, the final card and the PR by
hand. Each subcommand here does one whole mechanical step and prints a few
lines. It decides nothing: what to fix, which reading of an ambiguity is right
and what the owner is asked stay with `/plan`.

Subcommands (every one takes `--root <checkout>`; `--dossier` is the ID or path):

  check          Phase 5 step 1 and Phase 8 step 5: validate_pipeline.py plus
                 plan_flow.py register (`--ready` for the last check). Prints
                 only the DEFECT and WARNING lines. Counts failing rounds in
                 `.agent-staging/plan-<ID>/mechanical-rounds`; the fourth
                 failing call prints `MECHANICAL-FAIL:` and exits 4.
  contract-open  Phase 5 step 2: `git worktree add` for the build branch.
  contract-commit  Phase 5 step 2: gate_commit.py on the stub files, then
                 `branch` and `contract_commit` into the dossier and the
                 STUB-GATE / CONTRACT-BRANCH lines into its build log.
  review-payload Phase 6: the contract-reviewer payload from the stub files,
                 the acceptance criteria and the dossier format's checklist,
                 linted by check_payload.py.
  review-close   Phase 6: `contract_review`, the member hashes, the contract
                 worktree removed.
  refresh        Phase 8 steps 1-2: fetch, plan_flow refresh (the base merged
                 on a moved anchor with `--merge`), plan_flow overlap.
  card           Phase 8 step 4: the final card from final-card.md, asked once
                 through ask_owner.py (`--dry-run` prints the question).
  ready          Phase 8 step 5: the last check, then status, updated and
                 baseline_commit written. Anchors resolve at the baseline ref
                 of --build-repo (git cat-file -e), never in --root.
  publish        Phase 8 step 6 (committed mode), after the owner's yes
                 (`--owner-answer <question key>` in a runner session, `--yes`
                 when the owner answered in chat): commit, settle the IDs,
                 push both branches, open the PR from the dossier, remove the
                 plan worktree.

Exit codes: 0 done, 1 a check failed, 2 a tool or git error, 3 a contract
target changed (refresh), 4 the mechanical-fail limit, 5 an ID was renumbered
(publish stops so the branch and `branch:` can follow).

Usage: plan_mechanics.py <subcommand> ... | plan_mechanics.py --selftest
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ask_owner  # noqa: E402  (the question store reader: read_lines, final_answer)
import git_host  # noqa: E402  (the git host, GitHub or Bitbucket, comes from the repository profile)
import plan_flow as pf  # noqa: E402
import repo_profile  # noqa: E402

PLUGIN_ROOT = os.path.dirname(HERE)
MAX_ROUNDS = 3
CAP = 40


class Fail(Exception):
    def __init__(self, msg, code=2):
        super().__init__(msg)
        self.code = code


def conventional(root):
    try:
        return repo_profile.get(root, "commits.subject") == "conventional"
    except (repo_profile.ProfileError, KeyError) as e:
        raise Fail(f"the repository profile does not load: {e}")


def subject(root, key, what, title, conventional_type):
    """A commit subject or PR title. `key-prefix` (the default): `<KEY>: <what> — <title>`. The profile's
    `commits.subject: conventional`: `<type>(<what>): <title>`, with no key; the PR body names the ticket."""
    return f"{conventional_type}({what}): {title}" if conventional(root) else f"{key}: {what} — {title}"


def ticket_label(root):
    """The ticket line's label in a PR body: `Jira` by default, `Linear` or `Ticket` by the profile's tracker.kind."""
    try:
        kind = repo_profile.get(root, "tracker.kind")
    except (repo_profile.ProfileError, KeyError):
        return "Ticket"
    return {"jira": "Jira", "linear": "Linear"}.get(kind, "Ticket")


def scripts_dir():
    return os.environ.get("PLAN_MECH_SCRIPTS") or HERE


def run(cmd, cwd=None):
    p = subprocess.run(git_host.rewrite(list(cmd), cwd or "."), cwd=cwd, capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr)


def tool(name, *args):
    return [sys.executable, os.path.join(scripts_dir(), name), *args]


def git(cwd, *args):
    return run(["/usr/bin/git", *args], cwd=cwd)


def git_ok(cwd, *args):
    rc, out = git(cwd, *args)
    if rc != 0:
        raise Fail(f"git {' '.join(args[:3])}: {out.strip()[-300:]}")
    return out.strip()


def dossier_path(a):
    return pf.resolve(a.root, a.dossier)


def dossier_id(a):
    m = re.match(r"(W-\d+)", os.path.basename(a.dossier))
    return m.group(1) if m else a.dossier


def staging(a):
    d = os.path.join(a.root, ".agent-staging", f"plan-{dossier_id(a)}")
    os.makedirs(d, exist_ok=True)
    return d


def capped(lines, cap=CAP):
    lines = [x for x in lines if x.strip()]
    if len(lines) > cap:
        return lines[:cap] + [f"... {len(lines) - cap} more"]
    return lines


def edit_set(a, *pairs):
    rc, out = run(tool("dossier_edit.py", "set", dossier_path(a), *pairs))
    if rc != 0:
        raise Fail(f"dossier_edit set {' '.join(pairs)}: {out.strip()[-300:]}")


def edit_log(a, *lines):
    rc, out = run(tool("dossier_edit.py", "log", dossier_path(a), *lines))
    if rc != 0:
        raise Fail(f"dossier_edit log: {out.strip()[-300:]}")


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------

def run_check(a, ready, skip_anchors=False):
    did = a.dossier
    rc1, o1 = run(tool("validate_pipeline.py", "--root", a.root, "--dossier", did, *(["--ready"] if ready else []),
                       *(["--skip-anchors"] if skip_anchors else [])))
    reg = ["register", "--root", a.root, "--dossier", did] + (["--ready"] if ready else [])
    rc2, o2 = run(tool("plan_flow.py", *reg))
    defects, warns = [], []
    for ln in (o1 + o2).splitlines():
        if re.search(r"\bDEFECT\b", ln):
            defects.append(ln.strip())
        elif re.search(r"\bWARNING\b", ln, re.I):
            warns.append(ln.strip())
    failed = rc1 != 0 or rc2 != 0
    if failed and not defects:
        defects = [x.strip() for x in (o1 + o2).splitlines() if x.strip()][-5:]
    return failed, defects, warns


def cmd_check(a):
    counter = os.path.join(staging(a), "mechanical-rounds")
    if a.reset and os.path.isfile(counter):
        os.remove(counter)
    failed, defects, warns = run_check(a, a.ready)
    if not failed:
        if os.path.isfile(counter):
            os.remove(counter)
        print(f"check: ok ({len(warns)} warning{'s' if len(warns) != 1 else ''}" + (", fix them" if warns else "") + ")")
        for ln in capped(warns):
            print(ln)
        return 0
    n = 1
    if os.path.isfile(counter):
        n = int(open(counter).read().strip() or "0") + 1
    with open(counter, "w") as f:
        f.write(str(n))
    if n > MAX_ROUNDS:
        print(f"MECHANICAL-FAIL: check — failed {n} rounds; stop the run as failed")
        for ln in capped(defects, 15):
            print(ln)
        return 4
    print(f"check: FAIL round {n}/{MAX_ROUNDS + 1} ({len(defects)} defects, {len(warns)} warnings)")
    for ln in capped(defects + warns):
        print(ln)
    return 1


# --------------------------------------------------------------------------
# Phase 5: the build branch
# --------------------------------------------------------------------------

def cmd_contract_open(a):
    did = dossier_id(a)
    wt = a.worktree or os.path.join(os.path.dirname(os.path.abspath(a.root)),
                                    f"{a.repo or os.path.basename(os.path.abspath(a.root))}-{did}-contract")
    if os.path.exists(wt):
        raise Fail(f"{wt} exists already")
    fork = a.fork
    if fork.startswith("origin/"):   # committed mode: a dossier of a batch forks from its batch branch, so it sees the earlier issues' merged code
        import stub_target
        fork = stub_target.contract_base(a.root, did, fork)
        if fork != a.fork:
            print(f"contract-open: batch branch {fork} found; the contract forks from it, not from {a.fork}")
    git_ok(a.root, "worktree", "add", wt, "-b", a.branch, fork)
    sha = git_ok(wt, "rev-parse", "--short", "HEAD")
    print(f"contract-open: {wt} branch={a.branch} fork={fork}@{sha}")
    return 0


def cmd_contract_commit(a):
    paths = [p for p in a.paths.split(",") if p]
    rc, out = run(tool("gate_commit.py", "--root", a.worktree, "--paths", ",".join(paths),
                       "-m", subject(a.worktree, a.key, "contract", a.title, "chore"), "--forbid-id", dossier_id(a)))
    if rc != 0:
        print("contract-commit: gate_commit failed")
        for ln in capped(out.splitlines(), 12):
            print(ln)
        return 1
    sha = git_ok(a.worktree, "rev-parse", "HEAD")
    branch = git_ok(a.worktree, "rev-parse", "--abbrev-ref", "HEAD")
    edit_set(a, f"branch={branch}", f"contract_commit={sha}")
    if a.route == "reused":
        stub = f"STUB-GATE: reused — {a.why}"
    elif not a.members:
        print("contract-commit: --members is required for every route but reused")
        return 1
    else:
        stub = f"STUB-GATE: {a.route} — {a.members} members, {a.why}"
    cb = f"CONTRACT-BRANCH: {branch} @ {sha[:9]}, forked from {a.fork}"
    edit_log(a, stub, cb)
    print(stub)
    print(cb)
    print(f"contract_commit={sha}")
    return 0


# --------------------------------------------------------------------------
# Phase 6
# --------------------------------------------------------------------------

def indent(lines, n=2):
    return "\n".join((" " * n + ln if ln.strip() else "") for ln in lines)


def checklist_rules():
    text = pf.read(os.path.join(PLUGIN_ROOT, "references", "formats", "dossier.md"))
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if ln.strip() == "#### The observability checklist"), None)
    if start is None:
        raise Fail("references/formats/dossier.md has no 'The observability checklist' heading")
    out = []
    for ln in lines[start + 1:]:
        if re.match(r"^#{1,4} ", ln):
            break
        out.append(ln)
    while out and not out[-1].strip():
        out.pop()
    return out


from driver_common import CRITERION_OWNER_RE as CRIT_OWNER_RE  # noqa: E402  the shared grammar (issue #852)
CRIT_LOCAL_ENVS = ("local", "ci")


def integration_paths(text):
    """The owned paths of the `IT` rows of `## Work packages`."""
    out = set()
    for ln in pf.section(text, "Work packages") or []:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) >= 2 and re.match(r"IT\b", cells[0]):
            out.update(p.strip() for p in cells[1].split(",") if p.strip())
    return out


def split_criteria(crit, it_paths):
    """(criteria lines a stub must carry, [(number, owner, env)] of those it need not).

    A numbered criterion whose `(owner: <test>; env: <E>)` names an integration test (an `IT` row's path, or a
    path with `integration`, `e2e` or `stack` in it) or an env other than local/ci is observable only with the real
    implementation. A criterion with no owner annotation stays with the stubs, as before."""
    items, head = [], []
    for ln in crit:
        if re.match(r"^\s*\d+[.)]\s", ln):
            items.append([ln])
        elif items:
            items[-1].append(ln)
        else:
            head.append(ln)
    kept, rest = list(head), []
    for item in items:
        m = CRIT_OWNER_RE.search(" ".join(item))
        owner, env = (m.group(1).strip(), m.group(2).strip()) if m else ("", "")
        away = bool(m) and (env.lower() not in CRIT_LOCAL_ENVS or owner in it_paths
                            or re.search(r"integration|e2e|stack", owner, re.I) is not None)
        if away:
            rest.append((re.match(r"^\s*(\d+)", item[0]).group(1), owner, env))
        else:
            kept += item
    return kept, rest


def cmd_review_payload(a):
    text = pf.read(dossier_path(a))
    crit = pf.section(text, "Acceptance criteria")
    if not crit or not any(x.strip() for x in crit):
        raise Fail("the dossier has no acceptance criteria")
    while crit and not crit[-1].strip():
        crit.pop()
    crit, away = split_criteria(crit, integration_paths(text))
    if not any(x.strip() for x in crit):
        crit = ["none: every criterion is owned by an integration test or the stack (see CRITERIA_NOT_FOR_STUBS)"]
    paths = [p for p in a.paths.split(",") if p]
    parts = [f"WORKTREE_DIR: {os.path.abspath(a.worktree)}",
             f"CONTRACT_PATHS: {', '.join(paths)}",
             "CRITERIA: |", indent(crit)]
    if away:
        parts += ["CRITERIA_NOT_FOR_STUBS: |",
                  indent([f"{n} — owner {o}, env {e}" for n, o, e in away])]
    if a.base_templates:
        parts.append(f"BASE_TEMPLATES: {a.base_templates}")
    # The spawn is a direct one, so its prompt carries the payload and the orchestrator types it: the
    # 13 KB checklist travels as a file the reviewer reads whole, like compose_payloads.py --stage-blocks.
    rules_path = os.path.join(staging(a), "contract-reviewer-checklist-rules.md")
    with open(rules_path, "w", encoding="utf-8") as f:
        f.write("\n".join(checklist_rules()) + "\n")
    parts.append(f"CHECKLIST_RULES: {rules_path} (staged — read it whole, in parts with offset and limit if Read refuses the whole file)")
    body = "\n".join(parts).rstrip("\n") + "\n"
    out = a.out or os.path.join(staging(a), "contract-reviewer-payload.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(body)
    rc, lint = run(tool("check_payload.py", "--kind", "contract-reviewer", "--worktree", a.worktree, out))
    if rc != 0:
        print(f"review-payload: {out} LINT FAIL")
        for ln in capped(lint.splitlines(), 15):
            print(ln)
        return 1
    print(f"review-payload: {out} lint=ok paths={len(paths)} criteria_lines={len(crit)}")
    return 0


def cmd_review_close(a):
    edit_set(a, f"contract_review={a.contract_commit}")
    rc, out = run(tool("plan_flow.py", "hashes", "--root", a.root, "--dossier", a.dossier, "--write"))
    if rc != 0:
        print("review-close: hashes failed")
        for ln in capped(out.splitlines(), 10):
            print(ln)
        return 1
    print("review-close: " + (out.strip().splitlines() or ["hashes written"])[-1])
    if a.worktree:
        rc, out = git(a.root, "worktree", "remove", a.worktree)
        print("review-close: contract worktree removed" if rc == 0 else f"review-close: worktree NOT removed: {out.strip()[-200:]}")
    return 0


# --------------------------------------------------------------------------
# Phase 8
# --------------------------------------------------------------------------

def cmd_refresh(a):
    ref = None
    if not a.local:
        rc, out = git(a.root, "fetch", "origin", a.base)
        if rc != 0:
            raise Fail(f"git fetch origin {a.base}: {out.strip()[-200:]}")
        ref = f"origin/{a.base}"
    args = ["refresh", "--root", a.root, "--dossier", a.dossier] + (["--ref", ref] if ref else [])
    rc, out = run(tool("plan_flow.py", *args))
    merged = False
    if a.merge and ref and re.search(r"anchor (gone|moved)", out) and rc != 3:
        rc2, mo = git(a.root, "merge", "--no-edit", ref)
        if rc2 != 0:
            _, conflicts = git(a.root, "diff", "--name-only", "--diff-filter=U")
            git(a.root, "merge", "--abort")
            print("refresh: merge conflict, aborted: " + ", ".join(conflicts.split()))
            return 2
        merged = True
        rc, out = run(tool("plan_flow.py", *args))
    lines = [x for x in out.splitlines() if x.strip()]
    print(("refresh: base merged; " if merged else "") + (lines[0] if lines else "refresh: (no output)"))
    for ln in capped(lines[1:], 15):
        print(ln)
    code = 3 if rc == 3 else 0
    rc, ov = run(tool("plan_flow.py", "overlap", "--root", a.root, "--dossier", a.dossier))
    olines = [x.strip() for x in ov.splitlines() if x.strip()]
    prev = []
    if a.prev and os.path.isfile(a.prev):
        prev = [x.strip() for x in pf.read(a.prev).splitlines()]
    with open(os.path.join(staging(a), "overlap-phase8.txt"), "w") as f:
        f.write("\n".join(olines) + "\n")
    new = [x for x in olines if x not in prev] if a.prev else olines
    print(f"overlap: {len(new)} {'new ' if a.prev else ''}line{'s' if len(new) != 1 else ''}")
    for ln in capped(new, 15):
        print("  " + ln)
    return code


def card_items(text):
    lines = text.split("\n")
    heads = [i for i, ln in enumerate(lines) if re.match(r"^###? ", ln)]
    if not heads:
        heads = [i for i, ln in enumerate(lines) if re.match(r"^[-*] ", ln)]
    if not heads:
        body = " ".join(x.strip() for x in lines if x.strip())
        return [("", body)] if body else []
    items = []
    for k, i in enumerate(heads):
        j = heads[k + 1] if k + 1 < len(heads) else len(lines)
        head = re.sub(r"^(#+|[-*])\s+", "", lines[i]).strip()
        body = " ".join(x.strip() for x in lines[i + 1:j] if x.strip())
        items.append((head, body))
    return items


# The wording that makes a question a publish consent: the card writes it, publish checks the stored text for it.
PUBLISH_CONSENT = "Option A also pushes"


def publish_line(a):
    """The consent the final card carries when the plan is committed: option A also publishes."""
    plan = f"plan/{a.publish_key}" if a.publish_key else "plan/<KEY>"
    contract = f" and the contract branch `{a.publish_branch}`" if a.publish_branch else " and the contract branch"
    return (f"{PUBLISH_CONSENT} `{plan}`{contract} and opens the plan PR into `{a.publish_base}` "
            "(merges nothing).")


def cmd_card(a):
    path = a.card or os.path.join(staging(a), "final-card.md")
    text = pf.read(path) if os.path.isfile(path) else ""
    items = card_items(text)
    pub = publish_line(a) if a.publish_base else ""
    if not items and not pub:
        print("FINAL-CARD: none")
        return 0
    n = len(items)
    if items:
        q = ["Rule on these %d item%s as recommended?" % (n, "s" if n != 1 else ""),
             f"**Recommendation:** A — {a.why}"] + ([f"Publish: {pub}"] if pub else [])
        for i, (h, b) in enumerate(items, 1):
            q.append(f"Q{i} ({h}): {b}" if h else f"Q{i}: {b}")
        opt_a = f"A|All as recommended{' and publish' if pub else ''}|{a.why}{'; ' + pub if pub else ''}"
        opt_b = "B|Change some|answer per Q in the reply" + ("; nothing is published until you are asked again" if pub else "")
    else:
        q = [f"Publish the plan? {pub}", f"**Recommendation:** A — {a.why}"]
        opt_a = f"A|Publish|{pub}"
        opt_b = "B|Hold|nothing is pushed; the plan worktree and branches stay in place"
    question = "\n".join(q)
    if a.dry_run:
        print(question)
        return 0
    cmd = ["ask", "--root", a.root, "--dossier", dossier_id(a), "--kind", "product", "--topic", "plan-final",
           "--blocks", "status: ready", "--build-log", dossier_path(a), "--question", question,
           "--recommend", "A", "--option", opt_a, "--option", opt_b]
    rc, out = run(tool("ask_owner.py", *cmd))
    lines = [x for x in out.splitlines() if x.strip()]
    print((f"card: {n} items asked" if items else "card: publish question asked") if rc == 0 else "card: ask_owner FAILED")
    for ln in lines[-5:]:
        print(ln)
    return 0 if rc == 0 else 2


def anchor_defects(a, repo, sha):
    """Every `anchors:` entry must exist at `sha` in the build repository `repo` (git cat-file -e), whatever
    branch --root sits on (#823)."""
    fm = pf.read(dossier_path(a)).split("\n---", 1)[0]
    out, inside = [], False
    for ln in fm.splitlines():
        if re.match(r"anchors:\s*$", ln):
            inside = True
            continue
        m = re.match(r"\s+-\s+(\S.*?)\s*$", ln) if inside else None
        if not m:
            inside = inside and not ln.strip() == "" and ln.startswith(" ")
            continue
        anchor = m.group(1).strip("'\"")
        path, _, line = anchor.rpartition(":")
        if not path or not line.isdigit():
            out.append(f"DEFECT [anchor] '{anchor}' is not in path:line form")
        elif git(repo, "cat-file", "-e", f"{sha}:{path}")[0] != 0:
            out.append(f"DEFECT [anchor] '{anchor}' does not exist at {sha[:7]} in {repo}")
    return out


def cmd_ready(a):
    # the build repository (and the batch stub as --baseline-ref) first: anchors resolve there, not in --root
    repo = a.build_repo or a.root
    rc, sha = git(repo, "rev-parse", a.baseline_ref)
    if rc != 0:
        raise Fail(f"git rev-parse {a.baseline_ref}: {sha.strip()[-300:]}")
    sha = sha.strip()
    failed, defects, warns = run_check(a, True, skip_anchors=True)
    defects = defects + anchor_defects(a, repo, sha)
    failed = failed or bool(defects)
    if failed:
        print(f"ready: NOT written, the last check failed ({len(defects)} defects)")
        for ln in capped(defects):
            print(ln)
        return 1
    pairs = ["status=ready", f"updated={datetime.date.today().isoformat()}", f"baseline_commit={sha[:7]}"]
    if a.build_repo and os.path.abspath(a.build_repo) != os.path.abspath(a.root):
        pairs.append(f"planning_repo={os.path.abspath(a.root)}")
    edit_set(a, *pairs)
    print(f"ready: ok baseline_commit={sha[:7]} ({len(warns)} warnings)")
    return 0


def body_for_pr(a):
    text = pf.read(dossier_path(a))
    did = dossier_id(a)

    def part(name):
        s = pf.section(text, name)
        return "\n".join(s).strip() if s else "(none)"

    dec = pf.section(text, "Decisions")
    out = [f"{ticket_label(a.root)}: {a.key}", "", "## Problem", part("Problem"), "", "## Approach", part("Approach"), ""]
    if dec:
        out += ["## Decisions", "\n".join(dec).strip(), ""]
    out += ["## Acceptance criteria", part("Acceptance criteria"), "",
            "## Review and owner load", a.review_note or "none recorded", "",
            "## Handoff", f"`/work-on {did}` once this merges and `{a.base}` is pulled."]
    return "\n".join(out) + "\n"


def owner_consent(qid, option, dossier):
    """None when the owner's answer to question `qid` chose `option` and the question is this dossier's publish
    consent, else the reason it does not."""
    try:
        lines = ask_owner.read_lines(qid)
    except SystemExit:
        return f"no question {qid} in the store"
    q = lines[0] if lines else {}
    if q.get("dossier") != dossier:
        return f"question {qid} belongs to dossier {q.get('dossier') or 'none'}, not {dossier}"
    if PUBLISH_CONSENT not in (q.get("text") or ""):
        return f"question {qid} does not carry the publish consent ({PUBLISH_CONSENT!r}...)"
    ans = ask_owner.final_answer(lines)
    if ans is None:
        return f"question {qid} has no owner answer yet"
    got = (ans.get("option") or "").strip()
    if got != option:
        return f"question {qid} was answered {got or 'with text only, no option'}, not {option}"
    return None


def consent_gate(a):
    if bool(a.yes) == bool(a.owner_answer):
        raise Fail("publish needs exactly one of --owner-answer <question key> (a runner session: the key of the "
                   "final card, or the short publish question, the owner answered) or --yes (an interactive "
                   "session where the owner said yes in chat)")
    if a.owner_answer:
        why = owner_consent(a.owner_answer, a.consent_option, dossier_id(a))
        if why:
            raise Fail(f"publish refused: {why}; the owner's answer must choose {a.consent_option} "
                       "(ask the publish question first: `card --publish-base <base>`)")


def cmd_publish(a):
    consent_gate(a)
    did = dossier_id(a)
    plan_branch = a.plan_branch or f"plan/{a.key}"
    dpath = os.path.relpath(dossier_path(a), a.root)
    cand = [dpath, ".gitignore", f".discovery/contract-review/{did}.json", "docs/product/model.md"] + list(a.extra or [])
    _, st = git(a.root, "status", "--porcelain", "--untracked-files=all")
    dirty = {ln[3:].strip().strip('"') for ln in st.splitlines() if ln.strip()}
    stage = [p for p in cand if p in dirty]
    stray = sorted(x for x in dirty if x not in cand and not x.startswith(".agent-staging"))
    if stray:
        print("publish: stray paths left out of the commit: " + ", ".join(stray[:10]))
    if stage:
        rc, out = run(tool("gate_commit.py", "--root", a.root, "--paths", ",".join(stage),
                           "-m", subject(a.root, a.key, "plan", a.title, "docs")))
        if rc != 0:
            print("publish: plan commit failed")
            for ln in capped(out.splitlines(), 12):
                print(ln)
            return 1
    rc, out = git(a.root, "fetch", "origin", a.base)
    if rc != 0:
        raise Fail(f"git fetch origin {a.base}: {out.strip()[-200:]}")
    rc, out = git(a.root, "merge", "--no-edit", f"origin/{a.base}")
    if rc != 0:
        _, conflicts = git(a.root, "diff", "--name-only", "--diff-filter=U")
        git(a.root, "merge", "--abort")
        print("publish: base merge conflict, aborted: " + ", ".join(conflicts.split()))
        return 2
    rc, out = run(tool("validate_pipeline.py", "--root", a.root, "--finalize-ids", "--base", f"origin/{a.base}"))
    renum = [x.strip() for x in out.splitlines() if x.startswith("updated dossier")]
    if renum:
        git(a.root, "add", "--", ".discovery/dossiers")
        git(a.root, "commit", "-m", "chore(plan): settle dossier ids" if conventional(a.root) else f"{a.key}: settle dossier ids")
        print("publish: renumbered: " + "; ".join(renum))
        if not a.renumbered_ok:
            print("publish: stopped before the push; rename the branch and `branch:` if they carry the ID, "
                  "re-run the validator, then re-run with --renumbered-ok")
            return 5
    failed, defects, _ = run_check(a, False)
    if failed:
        print("publish: validator failed after the merge")
        for ln in capped(defects, 15):
            print(ln)
        return 1
    scratch = a.scratch or tempfile.mkdtemp(prefix="plan-pr-")
    os.makedirs(scratch, exist_ok=True)
    body = os.path.join(scratch, "plan-pr.md")
    with open(body, "w", encoding="utf-8") as f:
        f.write(body_for_pr(a))
    git_ok(a.root, "push", "-u", "origin", plan_branch)
    if a.branch:
        git_ok(a.root, "push", "-u", "origin", a.branch)
    if a.no_pr:
        print(f"publish: pushed {plan_branch}" + (f" and {a.branch}" if a.branch else "") + f"; body at {body}; open the PR by hand")
        return 0
    rc, out = run(["gh", "pr", "create", "--base", a.base, "--head", plan_branch,
                   "--title", subject(a.root, a.key, "plan", a.title, "docs"), "--body-file", body], cwd=a.root)
    if rc != 0:
        print(f"publish: pushed, but gh pr create failed; body at {body}")
        for ln in capped(out.splitlines(), 6):
            print(ln)
        return 2
    url = next((x.strip() for x in reversed(out.splitlines()) if x.strip().startswith("http")), out.strip())
    print(f"PR: {url}")
    if not a.keep_worktree:
        common = git_ok(a.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        main_repo = os.path.dirname(common.rstrip("/"))
        rc, out = git(main_repo, "worktree", "remove", os.path.abspath(a.root))
        print("publish: plan worktree removed" if rc == 0 else f"publish: worktree NOT removed: {out.strip()[-200:]}")
    return 0


# --------------------------------------------------------------------------
# selftest: temp dirs only, the other scripts replaced by recording fakes
# --------------------------------------------------------------------------

FAKE = r'''
import json, os, subprocess, sys
name = os.path.basename(sys.argv[0])
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write(json.dumps([name] + sys.argv[1:]) + "\n")
a = sys.argv[1:]
def env(k, d=""):
    return os.environ.get(k, d)
if name == "validate_pipeline.py":
    if "--finalize-ids" in a:
        print(env("FAKE_FINALIZE")); sys.exit(0)
    out = env("FAKE_VALIDATE");
    if out: print(out)
    sys.exit(int(env("FAKE_VALIDATE_RC", "0")))
if name == "plan_flow.py":
    sub = a[0]
    if sub == "refresh":
        print(env("FAKE_REFRESH", "refresh: clean")); sys.exit(int(env("FAKE_REFRESH_RC", "0")))
    if sub == "overlap":
        print(env("FAKE_OVERLAP", "overlap: none")); sys.exit(0)
    if sub == "hashes":
        print("hashes: 2 members written"); sys.exit(0)
    print("register: ok"); sys.exit(0)
if name == "dossier_edit.py":
    cmd, path = a[0], a[1]
    text = open(path).read()
    if cmd == "set":
        for kv in a[2:]:
            k, v = kv.split("=", 1)
            lines = text.split("\n")
            end = lines.index("---", 1)
            for i in range(1, end):
                if lines[i].startswith(k + ":"):
                    lines[i] = f"{k}: {v}"; break
            else:
                lines.insert(end, f"{k}: {v}")
            text = "\n".join(lines)
    else:
        text += "\n" + "\n".join(a[2:]) + "\n"
    open(path, "w").write(text); sys.exit(0)
if name == "gate_commit.py":
    root = a[a.index("--root") + 1]; paths = a[a.index("--paths") + 1].split(","); msg = a[a.index("-m") + 1]
    subprocess.run(["/usr/bin/git", "-C", root, "add", "--"] + paths, check=True)
    subprocess.run(["/usr/bin/git", "-C", root, "commit", "-q", "-m", msg], check=True); sys.exit(0)
if name == "check_payload.py":
    print("payload ok"); sys.exit(int(env("FAKE_LINT_RC", "0")))
if name == "ask_owner.py":
    print("asked: q-1"); sys.exit(0)
'''

DOSSIER = """---
id: W-001
status: planned
updated: 2026-01-01
---

## Problem
It is broken.

## Approach
Fix it.

## Decisions
| R-PINS | FIX | done |

## Acceptance criteria
1. When x, the system shall y.
2. When z, the system shall w.

## Build log
"""


def selftest():
    ok = True

    def check(label, cond):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + label)
        ok = ok and bool(cond)

    base = tempfile.mkdtemp(prefix="plan-mech-")
    old = {k: os.environ.get(k) for k in ("PLAN_MECH_SCRIPTS", "FAKE_LOG", "PATH", "ASD_PROFILE")}
    prof = os.path.join(base, "profile.json")
    with open(prof, "w") as f:
        json.dump({"commits": {"subject": "conventional"}, "tracker": {"kind": "linear"}}, f)
    os.environ.pop("ASD_PROFILE", None)
    check("key-prefix (the default): the subject keeps the key", subject(base, "PROJ-1", "plan", "T", "docs") == "PROJ-1: plan — T"
          and ticket_label(base) == "Jira")
    os.environ["ASD_PROFILE"] = prof
    check("commits.subject conventional: type(scope) and no key", subject(base, "ENG-1", "contract", "T", "chore") == "chore(contract): T"
          and ticket_label(base) == "Linear")
    os.environ.pop("ASD_PROFILE", None)
    try:
        fakes = os.path.join(base, "fakes")
        os.makedirs(fakes)
        for n in ("validate_pipeline", "plan_flow", "dossier_edit", "gate_commit", "check_payload", "ask_owner"):
            with open(os.path.join(fakes, n + ".py"), "w") as f:
                f.write(FAKE)
        bindir = os.path.join(base, "bin")
        os.makedirs(bindir)
        gh = os.path.join(bindir, "gh")
        with open(gh, "w") as f:
            f.write('#!/bin/sh\necho "https://example.test/pr/7"\n')
        os.chmod(gh, 0o755)
        os.environ["PLAN_MECH_SCRIPTS"] = fakes
        os.environ["FAKE_LOG"] = os.path.join(base, "calls.log")
        os.environ["PATH"] = bindir + os.pathsep + os.environ["PATH"]
        for k in ("FAKE_VALIDATE", "FAKE_VALIDATE_RC", "FAKE_REFRESH", "FAKE_REFRESH_RC", "FAKE_FINALIZE"):
            os.environ.pop(k, None)

        def calls():
            return [json.loads(x) for x in open(os.environ["FAKE_LOG"]).read().splitlines()] if os.path.isfile(os.environ["FAKE_LOG"]) else []

        def call(*argv):
            import io
            import contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                try:
                    rc = main(list(argv))
                except SystemExit as e:
                    rc = e.code
            return rc, buf.getvalue()

        # a bare origin, a plan clone with the dossier
        origin = os.path.join(base, "origin.git")
        git(base, "init", "-q", "--bare", "-b", "main", origin)
        seed = os.path.join(base, "seed")
        git_ok(base, "clone", "-q", origin, seed)
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            git_ok(seed, "config", k, v)
        os.makedirs(os.path.join(seed, ".discovery", "dossiers"))
        open(os.path.join(seed, "README"), "w").write("x\n")
        git_ok(seed, "add", "README")
        git_ok(seed, "commit", "-q", "-m", "init")
        git_ok(seed, "push", "-q", "-u", "origin", "main")
        plan = os.path.join(base, "repo-plan-K-1")
        main_repo = os.path.join(base, "repo")
        git_ok(base, "clone", "-q", origin, main_repo)
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            git_ok(main_repo, "config", k, v)
        open(os.path.join(main_repo, ".git", "info", "exclude"), "a").write(".agent-staging\n")
        git_ok(main_repo, "worktree", "add", "-q", plan, "-b", "plan/K-1")
        dfile = os.path.join(plan, ".discovery", "dossiers", "W-001-x.md")
        os.makedirs(os.path.dirname(dfile), exist_ok=True)
        open(dfile, "w").write(DOSSIER)

        # check: ok, then failing rounds up to the limit
        rc, out = call("check", "--root", plan, "--dossier", "W-001")
        check("check ok", rc == 0 and out.startswith("check: ok"))
        os.environ["FAKE_VALIDATE"] = "DEFECT [anchor] src/a.py:3 gone\nWARNING [anchor-symbol] x\nnoise"
        os.environ["FAKE_VALIDATE_RC"] = "1"
        rc, out = call("check", "--root", plan, "--dossier", "W-001")
        check("check fail lists only defects and warnings", rc == 1 and "noise" not in out and "DEFECT [anchor]" in out and "round 1/4" in out)
        call("check", "--root", plan, "--dossier", "W-001")
        call("check", "--root", plan, "--dossier", "W-001")
        rc, out = call("check", "--root", plan, "--dossier", "W-001")
        check("check fourth failing round is MECHANICAL-FAIL", rc == 4 and "MECHANICAL-FAIL: check" in out)
        os.environ.pop("FAKE_VALIDATE"); os.environ.pop("FAKE_VALIDATE_RC")
        rc, out = call("check", "--root", plan, "--dossier", "W-001", "--ready")
        check("check ok resets the counter", rc == 0 and not os.path.isfile(os.path.join(plan, ".agent-staging", "plan-W-001", "mechanical-rounds")))

        # contract branch
        rc, out = call("contract-open", "--root", plan, "--dossier", "W-001", "--branch", "feat/K-1-x", "--fork", "origin/main")
        wt = os.path.join(base, f"{os.path.basename(plan)}-W-001-contract")
        check("contract-open", rc == 0 and os.path.isdir(wt) and "feat/K-1-x" in out)
        for k, v in (("user.email", "t@t"), ("user.name", "t")):
            git_ok(wt, "config", k, v)
        os.makedirs(os.path.join(wt, "src"))
        open(os.path.join(wt, "src", "flush.py"), "w").write("def flush(): ...\n")
        rc, out = call("contract-commit", "--root", plan, "--dossier", "W-001", "--worktree", wt, "--paths", "src/flush.py",
                       "--key", "K-1", "--title", "x", "--route", "self", "--members", "1", "--why", "one member", "--fork", "origin/main")
        dtxt = open(dfile).read()
        check("contract-commit records branch, commit and log", rc == 0 and "branch: feat/K-1-x" in dtxt
              and "contract_commit: " in dtxt and "STUB-GATE: self" in dtxt and "CONTRACT-BRANCH: feat/K-1-x" in out)
        sha = git_ok(wt, "rev-parse", "HEAD")

        # batch: a dossier of a batch forks its contract worktree from the batch branch once it is on origin; one without a batch from the fork point
        prof = os.path.join(base, "batch-profile.json")
        json.dump({"branches": {"base": "main", "release": None},
                   "delivery": {"stub": {"branch": "feature/<name>", "target": "main", "verify": "proofs"}}}, open(prof, "w"))
        ghfake = os.path.join(base, "gh-none.py")
        open(ghfake, "w").write("print('')\n")
        saved_b = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_GH_BIN")}
        os.environ.update(ASD_PROFILE=prof, ASD_GH_BIN=f"{sys.executable} {ghfake}")
        try:
            for n, extra in (("002", "batch: alpha\n"), ("003", ""), ("004", "batch: beta\n")):
                open(os.path.join(plan, ".discovery", "dossiers", f"W-{n}-y.md"), "w").write(f"---\nid: W-{n}\nstatus: planned\n{extra}---\n")
            rc, out = call("contract-open", "--root", plan, "--dossier", "W-002", "--branch", "feat/K-2-y", "--fork", "origin/main")
            check("batch: no batch branch on origin yet, the contract forks from the fork point", rc == 0 and "fork=origin/main@" in out)
            git_ok(plan, "worktree", "remove", "--force", os.path.join(base, f"{os.path.basename(plan)}-W-002-contract"))
            git_ok(plan, "branch", "-D", "feat/K-2-y")
            git_ok(seed, "checkout", "-q", "-b", "feature/alpha")
            open(os.path.join(seed, "earlier"), "w").write("an earlier issue of the batch\n")
            git_ok(seed, "add", "earlier")
            git_ok(seed, "commit", "-q", "-m", "earlier issue")
            git_ok(seed, "push", "-q", "origin", "feature/alpha")
            rc, out = call("contract-open", "--root", plan, "--dossier", "W-002", "--branch", "feat/K-2-y", "--fork", "origin/main")
            wt2 = os.path.join(base, f"{os.path.basename(plan)}-W-002-contract")
            check("batch: with batch: alpha and origin/feature/alpha present, the contract worktree is cut from it (sees the earlier code)",
                  rc == 0 and "fork=origin/feature/alpha@" in out and os.path.isfile(os.path.join(wt2, "earlier")))
            rc, out = call("contract-open", "--root", plan, "--dossier", "W-003", "--branch", "feat/K-3-y", "--fork", "origin/main")
            wt3 = os.path.join(base, f"{os.path.basename(plan)}-W-003-contract")
            check("no batch: the fork point is unchanged, the batch's code is not there", rc == 0 and "fork=origin/main@" in out and not os.path.exists(os.path.join(wt3, "earlier")))
            rc, out = call("contract-open", "--root", plan, "--dossier", "W-004", "--branch", "feat/K-4-y", "--fork", "origin/main")
            wt4 = os.path.join(base, f"{os.path.basename(plan)}-W-004-contract")
            check("batch: another batch's branch is never used (beta has none yet: the fork point)", rc == 0 and "fork=origin/main@" in out and not os.path.exists(os.path.join(wt4, "earlier")))
        finally:
            for n in ("002", "003", "004"):
                if os.path.exists(os.path.join(plan, ".discovery", "dossiers", f"W-{n}-y.md")):
                    os.remove(os.path.join(plan, ".discovery", "dossiers", f"W-{n}-y.md"))
            for n in ("2", "3", "4"):
                for what in (("worktree", "remove", "--force", os.path.join(base, f"{os.path.basename(plan)}-W-00{n}-contract")), ("branch", "-D", f"feat/K-{n}-y")):
                    git(plan, *what)
            for k, v in saved_b.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

        # review payload
        rc, out = call("review-payload", "--root", plan, "--dossier", "W-001", "--worktree", wt, "--paths", "src/flush.py")
        pay = open(os.path.join(plan, ".agent-staging", "plan-W-001", "contract-reviewer-payload.md")).read()
        check("review-payload content", rc == 0 and "CONTRACT_PATHS: src/flush.py" in pay and "  1. When x, the system shall y." in pay
              and "Is the empty case stated?" not in pay and "lint=ok" in out)
        rules_file = os.path.join(plan, ".agent-staging", "plan-W-001", "contract-reviewer-checklist-rules.md")
        check("review-payload stages the checklist as a file the field names",
              f"CHECKLIST_RULES: {rules_file} (staged" in pay and "Is the empty case stated?" in open(rules_file).read())
        crit_in = ["1. a (owner: tests/unit/test_a.py; env: local)", "2. b (owner: tests/it/test_b.py; env: local)",
                   "   continued", "3. c (owner: tests/unit/test_c.py; env: vm)", "4. d, no annotation",
                   "5. e (owner: tests/integration/test_e.py; env: ci)"]
        kept, away = split_criteria(crit_in, {"tests/it/test_b.py"})
        check("split_criteria keeps unit-owned and unannotated criteria, moves IT-row, stack-env and integration-path ones",
              [l[:2] for l in kept] == ["1.", "4."] and [n for n, _, _ in away] == ["2", "3", "5"] and ("3", "tests/unit/test_c.py", "vm") in away)
        check("split_criteria on all-unit criteria changes nothing", split_criteria(crit_in[:1], set()) == (crit_in[:1], []))
        check("integration_paths reads the IT rows",
              integration_paths("## Work packages\n| Package | Owned paths | Depends on |\n|---|---|---|\n| P1 x | a.py | — |\n| IT it | t/i.py, t/j.py | — |\n\n## Z\n") == {"t/i.py", "t/j.py"})
        os.environ["FAKE_LINT_RC"] = "1"
        rc, out = call("review-payload", "--root", plan, "--dossier", "W-001", "--worktree", wt, "--paths", "src/flush.py")
        check("review-payload lint failure", rc == 1 and "LINT FAIL" in out)
        os.environ.pop("FAKE_LINT_RC")
        rc, out = call("review-close", "--root", plan, "--dossier", "W-001", "--contract-commit", sha, "--worktree", wt)
        check("review-close", rc == 0 and f"contract_review: {sha}" in open(dfile).read() and not os.path.isdir(wt) and "worktree removed" in out)

        # refresh
        os.environ["FAKE_OVERLAP"] = "file overlap W-002 src/a.py\nconcept overlap W-003"
        prev = os.path.join(base, "prev.txt")
        open(prev, "w").write("file overlap W-002 src/a.py\n")
        rc, out = call("refresh", "--root", plan, "--dossier", "W-001", "--base", "main", "--prev", prev)
        check("refresh clean, only the new overlap line", rc == 0 and "refresh: clean" in out and "1 new line" in out and "W-003" in out and "W-002" not in out)
        os.environ["FAKE_REFRESH"] = "contract target changed src/a.py: flush"
        os.environ["FAKE_REFRESH_RC"] = "3"
        rc, out = call("refresh", "--root", plan, "--dossier", "W-001", "--base", "main")
        check("refresh contract change exits 3", rc == 3 and "contract target changed" in out)
        for k in ("FAKE_REFRESH", "FAKE_REFRESH_RC", "FAKE_OVERLAP"):
            os.environ.pop(k)

        # card
        card = os.path.join(plan, ".agent-staging", "plan-W-001", "final-card.md")
        rc, out = call("card", "--root", plan, "--dossier", "W-001", "--why", "least risk")
        check("card none", rc == 0 and out.strip() == "FINAL-CARD: none")
        open(card, "w").write("### AMBIGUITY Flush.drain\nReading A: x.\nReading B: y.\n### PROMOTE DR-4\nPromote the check.\n")
        rc, out = call("card", "--root", plan, "--dossier", "W-001", "--why", "least risk", "--dry-run")
        check("card dry-run", rc == 0 and "Rule on these 2 items" in out and "Q1 (AMBIGUITY Flush.drain): Reading A: x. Reading B: y." in out and "Q2 (PROMOTE DR-4)" in out)
        rc, out = call("card", "--root", plan, "--dossier", "W-001", "--why", "least risk")
        asked = [c for c in calls() if c[0] == "ask_owner.py"]
        check("card asks once with plan-final", rc == 0 and len(asked) == 1 and "plan-final" in asked[0] and "card: 2 items asked" in out)

        # ready
        rc, out = call("ready", "--root", plan, "--dossier", "W-001")
        dtxt = open(dfile).read()
        vcalls = [c for c in calls() if c[0] == "validate_pipeline.py" and "--dossier" in c]
        check("ready asks the validator for the ready-only checks, a plain check does not",
              vcalls and "--ready" in vcalls[-1] and any("--ready" not in c for c in vcalls[:-1]))
        check("ready stamps status and baseline", rc == 0 and "status: ready" in dtxt and "baseline_commit: " in dtxt and "ready: ok" in out)
        os.environ["FAKE_VALIDATE_RC"] = "1"; os.environ["FAKE_VALIDATE"] = "DEFECT [x] bad"
        rc, out = call("ready", "--root", plan, "--dossier", "W-001")
        check("ready refuses on a failing check", rc == 1 and "NOT written" in out)
        os.environ.pop("FAKE_VALIDATE_RC"); os.environ.pop("FAKE_VALIDATE")

        # ready: anchors resolve at the baseline ref of the build repository, not in --root (#823)
        git_ok(main_repo, "checkout", "-q", "-b", "feature/batch")
        os.makedirs(os.path.join(main_repo, "src"))
        open(os.path.join(main_repo, "src", "stubbed.py"), "w").write("x = 1\n")
        git_ok(main_repo, "add", "src/stubbed.py")
        git_ok(main_repo, "commit", "-q", "-m", "earlier dossier of the batch")
        git_ok(main_repo, "checkout", "-q", "main")
        d2 = os.path.join(plan, ".discovery", "dossiers", "W-002-y.md")
        for anchor, want in (("src/stubbed.py:1", 0), ("src/missing.py:1", 1)):
            open(d2, "w").write(DOSSIER.replace("id: W-001", "id: W-002").replace(
                "status: planned", f"status: planned\nanchors:\n  - {anchor}"))
            rc, out = call("ready", "--root", plan, "--dossier", "W-002", "--build-repo", main_repo,
                           "--baseline-ref", "feature/batch")
            check(f"ready: anchor {anchor} on the stub only, --root on main: " + ("passes" if want == 0 else "fails"),
                  rc == want and (want == 0 or "does not exist at" in out))
        os.remove(d2)
        vcalls = [c for c in calls() if c[0] == "validate_pipeline.py" and "W-002" in c]
        check("ready asks the validator to skip the --root anchor check", vcalls and all("--skip-anchors" in c for c in vcalls[-2:]))

        # publish
        pargs = ["publish", "--root", plan, "--dossier", "W-001", "--key", "K-1", "--title", "x", "--base", "main",
                 "--branch", "feat/K-1-x", "--review-note", "2 rounds, 1 card"]
        rc, out = call(*pargs)
        check("publish needs --yes", rc == 2 or rc is None or "--yes" in out or rc != 0)
        check("publish with neither flag names both", "--owner-answer" in out and "--yes" in out)
        qdir = os.path.join(base, "questions")
        os.makedirs(qdir)
        os.environ["ASD_QUESTIONS_DIR"] = qdir

        def qfile(name, *lines):
            with open(os.path.join(qdir, name + ".jsonl"), "w") as f:
                for ln in lines:
                    f.write(json.dumps(ln) + "\n")
        ask = {"from": "agent", "kind": "question", "dossier": "W-001",
               "text": f"Publish the plan? {PUBLISH_CONSENT} `plan/K-1` and opens the PR."}
        qfile("r.W-001.Q1", ask)
        qfile("r.W-001.Q2", ask, {"from": "owner", "kind": "answer", "text": "change some", "option": "B"})
        qfile("r.W-001.Q3", ask, {"from": "owner", "kind": "answer", "text": "go", "option": "A"})
        ans_a = {"from": "owner", "kind": "answer", "text": "go", "option": "A"}
        qfile("r.W-002.Q1", dict(ask, dossier="W-002"), ans_a)
        qfile("r.W-001.Q5", dict(ask, text="Rule on these 2 items as recommended?"), ans_a)
        n0 = len(calls())
        rc, out = call(*pargs, "--owner-answer", "r.W-002.Q1")
        check("publish refuses another dossier's key answered A", rc != 0 and "belongs to dossier W-002" in out)
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q5")
        check("publish refuses a question with no publish consent", rc != 0 and "does not carry the publish consent" in out)
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q1")
        check("publish refuses an unanswered question", rc != 0 and "no owner answer" in out)
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q2")
        check("publish refuses answer B", rc != 0 and "not A" in out)
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q9")
        check("publish refuses a missing question", rc != 0 and "no question" in out)
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q3", "--yes")
        check("publish refuses both flags", rc != 0 and "exactly one" in out)
        check("a refused publish ran nothing", len(calls()) == n0)
        rc, out = call("card", "--root", plan, "--dossier", "W-001", "--why", "least risk", "--dry-run",
                       "--publish-base", "main", "--publish-key", "K-1", "--publish-branch", "feat/K-1-x")
        check("card carries the publish consent in option A's text",
              "also pushes `plan/K-1` and the contract branch `feat/K-1-x`" in out and "into `main`" in out)
        open(os.path.join(plan, "stray.txt"), "w").write("s")
        rc, out = call(*pargs, "--owner-answer", "r.W-001.Q3", "--scratch", os.path.join(base, "scratch"))
        body = open(os.path.join(base, "scratch", "plan-pr.md")).read()
        _, remote = git(base, "ls-remote", origin)
        check("publish pushes both branches and opens the PR", rc == 0 and "PR: https://example.test/pr/7" in out
              and "refs/heads/plan/K-1" in remote and "refs/heads/feat/K-1-x" in remote)
        check("publish leaves stray files out and builds the body", "stray.txt" in out and "## Problem\nIt is broken." in body
              and "## Acceptance criteria\n1. When x" in body and "2 rounds, 1 card" in body and "`/work-on W-001`" in body)
        check("publish keeps a worktree git calls dirty", "NOT removed" in out and os.path.isdir(plan))
        os.remove(os.path.join(plan, "stray.txt"))
        rc, out = call(*pargs, "--yes", "--scratch", os.path.join(base, "scratch"))
        check("publish removes a clean plan worktree", rc == 0 and "plan worktree removed" in out and not os.path.isdir(plan))
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(base, ignore_errors=True)
    print("selftest: " + ("ok" if ok else "FAILED"))
    return 0 if ok else 1


# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Mechanical loops of /plan Phases 5, 6, 8 (see module docstring)")
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    def add(name, dossier=True):
        sp = sub.add_parser(name)
        sp.add_argument("--root", default=".")
        if dossier:
            sp.add_argument("--dossier", required=True)
        return sp

    s = add("check")
    s.add_argument("--ready", action="store_true")
    s.add_argument("--reset", action="store_true", help="forget the failing-round count")
    s = add("contract-open")
    s.add_argument("--branch", required=True)
    s.add_argument("--fork", required=True, help="the fork point: origin/<base>, or HEAD in local mode")
    s.add_argument("--worktree")
    s.add_argument("--repo", help="repo name for the default worktree path")
    s = add("contract-commit")
    s.add_argument("--worktree", required=True)
    s.add_argument("--paths", required=True, help="comma list of the stub files")
    s.add_argument("--key", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--route", required=True, choices=["transform", "transform-edits", "stub-materialiser", "non-code", "self", "reused"])
    s.add_argument("--members", default="", help="member count; not used by the reused route")
    s.add_argument("--why", required=True)
    s.add_argument("--fork", required=True)
    s = add("review-payload")
    s.add_argument("--worktree", required=True)
    s.add_argument("--paths", required=True)
    s.add_argument("--base-templates")
    s.add_argument("--out")
    s = add("review-close")
    s.add_argument("--contract-commit", required=True)
    s.add_argument("--worktree")
    s = add("refresh")
    s.add_argument("--base", required=True)
    s.add_argument("--local", action="store_true", help="local mode: refresh against HEAD, no fetch")
    s.add_argument("--merge", action="store_true", help="committed mode: merge the base on a gone or moved anchor")
    s.add_argument("--prev", help="the Phase 1 overlap output; only new lines are printed")
    s = add("card")
    s.add_argument("--card", help="default .agent-staging/plan-<ID>/final-card.md")
    s.add_argument("--why", required=True, help="one line: why the recommendation holds")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--publish-base", help="committed mode: carry the publish consent (option A also pushes and opens "
                   "the PR into this base); with no card items, asks one short publish question")
    s.add_argument("--publish-key", help="the ticket key: names plan/<KEY> in the consent line")
    s.add_argument("--publish-branch", help="the contract branch named in the consent line")
    s = add("ready")
    s.add_argument("--baseline-ref", default="HEAD",
                   help="the ref in the build repository the anchors resolve at: the batch stub (stub_target.py), "
                        "e.g. origin/feature/<batch>")
    s.add_argument("--build-repo", help="the build checkout, when it is not --root")
    s = add("publish")
    s.add_argument("--key", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--base", required=True)
    s.add_argument("--branch", help="the contract branch to push too")
    s.add_argument("--plan-branch")
    s.add_argument("--review-note")
    s.add_argument("--extra", nargs="*", help="more paths to commit")
    s.add_argument("--scratch")
    s.add_argument("--yes", action="store_true", help="the owner said yes in chat (interactive sessions only)")
    s.add_argument("--owner-answer", help="question key (e.g. repo.W-214.Q4) whose recorded owner answer is the consent")
    s.add_argument("--consent-option", default="A", help="the option that covers publishing (default A)")
    s.add_argument("--no-pr", action="store_true", help="push only (a host gh cannot reach)")
    s.add_argument("--keep-worktree", action="store_true")
    s.add_argument("--renumbered-ok", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        ap.error("a subcommand is required unless --selftest")
    fn = {"check": cmd_check, "contract-open": cmd_contract_open, "contract-commit": cmd_contract_commit,
          "review-payload": cmd_review_payload, "review-close": cmd_review_close, "refresh": cmd_refresh,
          "card": cmd_card, "ready": cmd_ready, "publish": cmd_publish}[a.cmd]
    try:
        return fn(a)
    except (Fail, pf.Fail) as e:
        print(f"plan_mechanics: {e}", file=sys.stderr)
        return getattr(e, "code", 2)


if __name__ == "__main__":
    sys.exit(main())
