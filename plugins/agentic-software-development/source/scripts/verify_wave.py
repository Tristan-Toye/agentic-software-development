#!/usr/bin/env python3
"""Keep and verify a whole wave of returned sub-agents in ONE call.

A wave used to spawn one small model per return, each only to copy a report into a
file and run verify_return.py (or to copy a reviewer document into a file). This
script does both mechanically for every return of the wave at once, so the
workflow spends one wrapper spawn per wave, not one per agent.

# Usage

    verify_wave.py < SPEC          # SPEC on stdin, a heredoc with a quoted delimiter
    verify_wave.py --manifest WAVE.txt < SPEC    also count the sections against the wave manifest
    verify_wave.py --selftest

`--manifest` (LRN-0101) is the spawn count made mechanical. The wave manifest (the
`prepare_wave.py` input) names every spawn the wave planned; a provider limit can cut a multi-spawn
message between spawns and nothing announces the missing one. When the number of distinct
section labels differs from the manifest's spawn count, it prints `SPAWN-DEFECT {...}` (counts,
the labels that arrived, the manifest payloads) and exits 1; log it in `## Build log`. A spawn
that returned nothing still counts: give it a section with `"nobody": true`.

SPEC is a sequence of sections:

    @@ASD-RETURN {"label": "P1", "path": "/abs/report.txt", "argv": ["--root", ...]}
    <the returned text, verbatim, any number of lines>
    @@ASD-END

A section whose `@@ASD-END` is missing (the text ends, or the next `@@ASD-RETURN` line starts) is not a
`bad-spec` (#874): its body is written and verified like any other, and its RESULT carries
`"warnings": ["verified-no-sentinel"]` (the verdict stays the verifier's own). Only a section that has no
`@@ASD-RETURN` header at all, or whose header is not JSON, is refused.

`guard` (optional, #799) is `{"root": DIR, "head": SHA, "branch": B}`, the base worktree a lens
or agent only reads, as recorded at the launch. A section with it also prints

    GUARD {"label": ..., "verdict": "clean"|"flagged", "flags": ["base-moved"], "detail": "..."}

and a moved base worktree is `flagged`: the return read a tree that changed under it.

`log` (optional) is `{"dossier": PATH, "lines": [...], "lens": {"payload": FILE, "lens": L,
"round": R, "verdict": V, "requests": N, "unreached": K, "objections": [ID]}}`: build-log lines this return carries
(a reviewer's `NOTICED:` lines) and, with `lens`, what the return's own `REVIEW-LENS:` line is
made from. `review_shards.lens_line` writes that line: it reads the shard from the payload FILE
the lens was given, so a line names a shard only when the payload was composed for it, and it
says `base-moved` when the section's guard is flagged, because a lens whose base worktree moved
has not read its scope. A section with `log` also prints

    LOGGED {"label": ..., "count": N, "status": "build log: 2 line(s) written"}

The lines go to the dossier's `## Build log` here, by script, so that what a reviewer noticed
does not depend on someone copying it. A line already in the log is not written twice.

`saved` (optional) replaces the body: `{"payload": FILE, "sum": "LEN:HEX", "field": "document"}` takes the return
the SubagentStop hook saved for the payload (`field` names a string of a structured return; without it the text).
It is used only when its sum equals `sum`; otherwise the section prints

    UNSAVED {"label": ..., "why": "..."}

is neither written nor verified, and the caller sends it again with its body. The RESULT or WRITTEN line of a section
taken from the saved file carries `"from": "saved"`: a caller that asked for one and does not see it ran an older script
that ignored the field.

`path` (optional) is where the body is written (parent directories created).
`argv` (optional) is a verify_return.py argument list, run with the Python that runs
this script; a section without `argv` is only written (a reviewer document). A
section with `"nobody": true` has no body (the agent returned nothing): nothing is
written, but its `argv` is still checked.

Prints one line per section:

    RESULT {"label": ..., "verdict": "clean"|"flagged", "flags": [...], "returned_line": "..."}
    (with "logged": "..." when the argv holds verify_return.py --log-noticed: what it appended to the build log)
    WRITTEN {"label": ..., "path": ...}          (a write-only section)

and exits 0 when every section was handled, 1 when any section could not be (a
malformed section, a write failure, a verifier that did not run), 2 on a usage
error. A flagged return is not a failure of this script: its verdict is the result.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HEAD = "@@ASD-RETURN "
END = "@@ASD-END"


def parse(text: str) -> list[tuple[dict, str]]:
    sections: list[tuple[dict, str]] = []
    meta: dict | None = None
    body: list[str] = []
    for line in text.split("\n"):
        if meta is not None and line.startswith(HEAD):   # the sentinel of the open section is missing (#874)
            sections.append(({**meta, "no_sentinel": True}, "\n".join(body)))
            meta = None
        if meta is None:
            if line.startswith(HEAD):
                try:
                    meta = json.loads(line[len(HEAD):])
                except ValueError:
                    sections.append(({"label": "?", "bad": "header is not JSON"}, ""))
                    meta = None
                    continue
                if not isinstance(meta, dict):
                    sections.append(({"label": "?", "bad": "header is not an object"}, ""))
                    meta = None
                    continue
                body = []
            continue
        if line == END:
            sections.append((meta, "\n".join(body)))
            meta = None
        else:
            body.append(line)
    if meta is not None:
        sections.append(({**meta, "no_sentinel": True}, "\n".join(body).rstrip("\n")))
    return sections


def run_verify(argv: list[str]) -> tuple[str, list[str], str, str]:
    """(verdict, flags, the RETURNED line, what --log-noticed says it logged)."""
    proc = subprocess.run([sys.executable, os.path.join(HERE, "verify_return.py"), *map(str, argv)],
                          capture_output=True, text=True)
    out = proc.stdout.splitlines()
    verdict_line = next((l for l in out if l.startswith("verdict:")), "")
    line = next((l[len("RETURNED-LINE: "):] for l in out if l.startswith("RETURNED-LINE: ")), "")
    if proc.returncode not in (0, 1) or not verdict_line:
        tail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()[-1:] or ["no output"]
        return "flagged", ["verify-error"], tail[0][:200], ""
    logged = next((l[len("LOGGED-LINES: "):] for l in out if l.startswith("LOGGED-LINES: ")), "")
    if verdict_line.strip() == "verdict: clean":
        return "clean", [], line, logged
    flags = [f.strip() for f in verdict_line.split("FLAGGED", 1)[-1].split(",") if f.strip()]
    return "flagged", flags, line, logged


def result_line(meta: dict, verdict: str, flags: list[str], line: str, logged: str = "") -> str:
    out = {"label": str(meta.get("label", "?")), "verdict": verdict, "flags": flags, "returned_line": line}
    if logged:
        out["logged"] = logged
    if meta.get("no_sentinel"):
        out["warnings"] = ["verified-no-sentinel"]
    if meta.get("from"):
        out["from"] = meta["from"]
    return "RESULT " + json.dumps(out)


def handle(meta: dict, body: str) -> tuple[str, bool]:
    label = str(meta.get("label", "?"))
    if meta.get("bad"):
        return "RESULT " + json.dumps({"label": label, "verdict": "flagged", "flags": ["bad-spec"], "returned_line": meta["bad"]}), False
    ok = True
    saved = meta.get("saved")
    if isinstance(saved, dict):
        sys.path.insert(0, HERE)
        from verify_return import saved_return
        found, why = saved_return(str(saved.get("payload") or ""), str(saved.get("sum") or ""), field=str(saved.get("field") or ""))
        if found is None:
            return "UNSAVED " + json.dumps({"label": label, "why": why}), True
        body = found
        meta = {**meta, "from": "saved"}
    path = meta.get("path")
    wrote = False
    if path and not meta.get("nobody"):
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body if body.endswith("\n") else body + "\n")
            wrote = True
        except OSError as err:
            ok = False
            if not meta.get("argv"):
                return "RESULT " + json.dumps({"label": label, "verdict": "flagged", "flags": ["write-failed"], "returned_line": str(err)[:200]}), False
    argv = meta.get("argv")
    if not argv:
        written = {"label": label, "path": path if wrote else ""}
        if meta.get("from"):
            written["from"] = meta["from"]
        return "WRITTEN " + json.dumps(written), ok
    verdict, flags, line, logged = run_verify(argv)
    if path and not wrote and not meta.get("nobody"):
        flags = ["write-failed"] + flags
        verdict = "flagged"
    return result_line(meta, verdict, flags, line, logged), ok and "verify-error" not in flags


def guard_line(meta: dict) -> str:
    """The GUARD line of a section with a `guard` (the base worktree's HEAD and branch at launch), else ''."""
    g = meta.get("guard")
    if not isinstance(g, dict):
        return ""
    label = str(meta.get("label", "?"))
    sys.path.insert(0, HERE)
    try:
        from verify_return import base_moved
        found = base_moved(str(g.get("root", "")), str(g.get("head", "")), str(g.get("branch", "")))
    except (ImportError, OSError, ValueError) as err:
        found = ["BASE-MOVED: guard could not run: " + str(err)[:100]]
    return "GUARD " + json.dumps({"label": label, "verdict": "flagged" if found else "clean",
                                  "flags": ["base-moved"] if found else [], "detail": "; ".join(found)[:300]})


def lens_line(lens: dict, base_moved: bool) -> str:
    """The REVIEW-LENS line of a reviewer return, from the payload it read and what it returned."""
    sys.path.insert(0, HERE)
    import review_shards

    def number(key: str) -> int:
        try:
            return max(0, int(lens.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    try:
        with open(str(lens.get("payload") or ""), encoding="utf-8") as fh:
            payload = fh.read()
    except OSError:
        payload = ""   # the line then names no shard, so it counts for none
    # An id of another form is left out of the line: the line must be written, and the objection's own
    # `OBJECTION:` line still holds the change.
    filed = [str(o) for o in lens.get("objections") or [] if re.fullmatch(review_shards.OBJECTION_ID, str(o))]
    return review_shards.lens_line(payload, str(lens.get("verdict") or "died"), number("requests"), number("unreached"),
                                   base_moved, str(lens.get("lens") or ""), number("round"), filed)


def log_line(meta: dict, base_moved: bool = False) -> tuple[str, bool]:
    """(the LOGGED line of a section with a `log`, whether its lines reached the build log); ('', True) without one.
    The section's `lens` line is logged with the others; BASE_MOVED (the guard flagged it) makes it `base-moved`."""
    spec = meta.get("log")
    if not isinstance(spec, dict):
        return "", True
    label = str(meta.get("label", "?"))
    lines = [str(l) for l in spec.get("lines") or [] if str(l).strip()]
    if isinstance(spec.get("lens"), dict):
        lines.append(lens_line(spec["lens"], base_moved))
    dossier = str(spec.get("dossier") or "")
    if not lines:
        return "LOGGED " + json.dumps({"label": label, "count": 0, "status": "nothing to log"}), True
    if not dossier:
        return "LOGGED " + json.dumps({"label": label, "count": 0, "status": "not written — no dossier named"}), False
    sys.path.insert(0, HERE)
    try:
        import dossier_edit
        status = dossier_edit.log_or_say(dossier, lines)
    except Exception as err:  # the lines must never vanish silently: the caller logs them itself on a failure
        status = "build log: not written — %s: %s" % (type(err).__name__, str(err)[:120])
    ok = "not written" not in status
    return "LOGGED " + json.dumps({"label": label, "count": len(lines) if ok else 0, "status": status}), ok


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--selftest"]:
        return selftest()
    manifest = None
    if len(args) == 2 and args[0] == "--manifest":
        manifest, args = args[1], []
    if args:
        print(__doc__.split("\n")[0], file=sys.stderr)
        return 2
    sections = parse(sys.stdin.read())
    if not sections:
        print("verify_wave: no @@ASD-RETURN section on stdin", file=sys.stderr)
        return 2
    rc = 0
    for meta, body in sections:
        line, ok = handle(meta, body)
        print(line)
        guard = guard_line(meta)
        if guard:
            print(guard)
        logged, log_ok = log_line(meta, base_moved='"verdict": "flagged"' in guard)
        if logged:
            print(logged)
        if not ok or not log_ok:
            rc = 1
    if manifest is not None:
        defect = spawn_defect(manifest, [str(m.get("label", "?")) for m, _ in sections])
        if defect:
            print(defect)
            rc = 1
    return rc


def spawn_defect(manifest: str, labels: list[str]) -> str:
    """The SPAWN-DEFECT line when the returns do not match the manifest's spawn count (LRN-0101), else ''."""
    sys.path.insert(0, HERE)
    try:
        from prepare_wave import parse_manifest
        with open(manifest, encoding="utf-8") as fh:
            rows = parse_manifest(fh.read())
    except (OSError, ValueError, ImportError) as err:
        return "SPAWN-DEFECT " + json.dumps({"error": "cannot read the manifest: " + str(err)[:120]})
    got = sorted(set(labels))
    if len(got) == len(rows):
        return ""
    return "SPAWN-DEFECT " + json.dumps({
        "manifest": len(rows), "returned": len(got), "labels": got,
        "payloads": [os.path.basename(r.get("payload", "")) for r in rows],
        "fix": "a spawn of the wave never ran: spawn it, or log the gap in ## Build log (LRN-0101)"})


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, cond: bool) -> None:
        if not cond:
            failures.append(name)
            print("FAIL " + name)

    def git(root: str, *a: str) -> str:
        return subprocess.run(["git", "-C", root, *a], capture_output=True, text=True, check=True).stdout.strip()

    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "tree")
        os.makedirs(root)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "t@example.invalid")
        git(root, "config", "user.name", "t")
        with open(os.path.join(root, "a.txt"), "w") as fh:
            fh.write("a\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        base = git(root, "rev-parse", "HEAD")
        rep = os.path.join(tmp, "reports", "P1.txt")
        doc = os.path.join(tmp, "docs", "lens.md")
        spec = (
            HEAD + json.dumps({"label": "P1", "path": rep, "argv": ["--root", root, "--branch", "main", "--base", base,
                                                                    "--print-line", "--agent", "P1"]}) + "\n"
            "line one\nGAP: none\n" + END + "\n"
            + HEAD + json.dumps({"label": "doc", "path": doc}) + "\n## CR-1: x\n" + END + "\n"
            + HEAD + json.dumps({"label": "bad", "path": os.path.join(tmp, "x"), "argv": ["--root", os.path.join(tmp, "nope"),
                                                                                        "--branch", "m", "--base", base]}) + "\n" + END + "\n"
        )
        proc = subprocess.run([sys.executable, os.path.abspath(__file__)], input=spec, capture_output=True, text=True)
        lines = proc.stdout.splitlines()
        results = {}
        for l in lines:
            kind, _, rest = l.partition(" ")
            results.setdefault(json.loads(rest)["label"], (kind, json.loads(rest)))
        check("report written verbatim", os.path.exists(rep) and open(rep).read() == "line one\nGAP: none\n")
        check("document written", os.path.exists(doc) and open(doc).read() == "## CR-1: x\n")
        check("write-only section is WRITTEN", results.get("doc", ("",))[0] == "WRITTEN")
        # P1 made no commit: verify_return flags it, which is a result, not a script failure.
        check("verified section has a RESULT", results.get("P1", ("",))[0] == "RESULT")
        check("no-commit return is flagged", results.get("P1", ("", {}))[1].get("verdict") == "flagged")
        check("verifier error is flagged", results.get("bad", ("", {}))[1].get("flags") == ["verify-error"])
        check("exit 1 when a verifier did not run", proc.returncode == 1)
        # #799: the base worktree's HEAD at the launch against now.
        head = git(root, "rev-parse", "HEAD")
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")

        def guarded(h: str, b: str) -> dict:
            sp = HEAD + json.dumps({"label": "g", "path": os.path.join(tmp, "g.md"),
                                    "guard": {"root": root, "head": h, "branch": b}}) + "\nx\n" + END + "\n"
            run = subprocess.run([sys.executable, os.path.abspath(__file__)], input=sp, capture_output=True, text=True)
            line = next((l for l in run.stdout.splitlines() if l.startswith("GUARD ")), "GUARD {}")
            return json.loads(line[len("GUARD "):])
        check("an unmoved base worktree is a clean GUARD", guarded(head, branch).get("verdict") == "clean")
        check("a moved HEAD is a flagged GUARD", guarded("0" * 40, branch).get("flags") == ["base-moved"])
        check("a moved branch is a flagged GUARD", guarded(head, "other").get("verdict") == "flagged")
        check("parse: an unterminated section is kept, marked no_sentinel",
              parse(HEAD + '{"label": "z"}\nabc')[0][0].get("no_sentinel") is True
              and parse(HEAD + '{"label": "z"}\nabc')[0][1] == "abc"
              and parse(HEAD + '{"label": "z"}\nabc')[0][0].get("bad") is None)
        two_open = parse(HEAD + '{"label": "a"}\nx\n' + HEAD + '{"label": "b"}\ny\n' + END + "\n")
        check("parse: a missing sentinel before the next header closes that section only",
              [(m["label"], b, bool(m.get("no_sentinel"))) for m, b in two_open] == [("a", "x", True), ("b", "y", False)])
        # #874: a return without the sentinel is written and verified, with a warning, not a bad-spec
        rep2 = os.path.join(tmp, "reports", "P2.txt")
        nos = HEAD + json.dumps({"label": "P2", "path": rep2, "argv": ["--root", root, "--branch", "main", "--base", base,
                                                                     "--print-line", "--agent", "P2"]}) + "\nreport body\nNOTICED: none\n"
        runv = subprocess.run([sys.executable, os.path.abspath(__file__)], input=nos, capture_output=True, text=True)
        rl = json.loads(runv.stdout.split("RESULT ", 1)[1].splitlines()[0])
        check("no sentinel: the report is saved", os.path.exists(rep2) and open(rep2).read().startswith("report body\n"))
        check("no sentinel: it is verified (not bad-spec) and warned",
              "bad-spec" not in rl["flags"] and rl["warnings"] == ["verified-no-sentinel"] and rl["verdict"] in ("clean", "flagged"))
        check("no sentinel: a terminated section carries no warning", "warnings" not in
              json.loads(next(l for l in proc.stdout.splitlines() if l.startswith("RESULT ") and '"P1"' in l)[7:]))
        # An agent's NOTICED lines reach the build log through its argv, and the RESULT says so.
        wdos, wrep = os.path.join(tmp, "W-2.md"), os.path.join(tmp, "reports", "P3.txt")
        with open(wdos, "w") as fh:
            fh.write("---\nid: W-2\n---\n\n# T\n\n## Build log\n\n- first\n")
        said = "done\nNOTICED: a.txt:1 — bug — the row is lost\n"
        noted_run = subprocess.run([sys.executable, os.path.abspath(__file__)], capture_output=True, text=True,
                                   input=HEAD + json.dumps({"label": "P3", "path": wrep, "argv": [
                                       "--root", root, "--branch", "main", "--base", base, "--print-line", "--agent", "P3",
                                       "--report", wrep, "--kind", "implementer", "--log-noticed", wdos]}) + "\n" + said + END + "\n")
        got = json.loads(next(l for l in noted_run.stdout.splitlines() if l.startswith("RESULT "))[7:])
        check("a return's NOTICED lines are appended and the RESULT reports it",
              got.get("logged") == "build log: 1 line(s) written"
              and "- NOTICED: a.txt:1 — bug — the row is lost (P3)" in open(wdos).read())
        check("a RESULT without --log-noticed carries no logged", "logged" not in proc.stdout)
        # A reviewer's NOTICED lines reach the build log by script.
        dos = os.path.join(tmp, "W-1.md")
        with open(dos, "w") as fh:
            fh.write("---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
        noted = ["NOTICED: src/a.ts:4 — bug — the loop drops the last row (r1 style)", "NOTICED: src/b.ts:9 — race — two writers (r1 style)"]

        def logged(meta: dict) -> tuple[dict, int]:
            sp = HEAD + json.dumps(meta) + "\n" + END + "\n"
            run = subprocess.run([sys.executable, os.path.abspath(__file__)], input=sp, capture_output=True, text=True)
            line = next((l for l in run.stdout.splitlines() if l.startswith("LOGGED ")), "LOGGED {}")
            return json.loads(line[len("LOGGED "):]), run.returncode
        got, code = logged({"label": "r1 style", "nobody": True, "log": {"dossier": dos, "lines": noted}})
        text = open(dos).read()
        check("a section's log lines are appended to the build log", code == 0 and got.get("count") == 2 and all("- " + n in text for n in noted))
        got, code = logged({"label": "r1 style", "nobody": True, "log": {"dossier": dos, "lines": noted}})
        check("a second run writes no line twice", code == 0 and open(dos).read() == text and "already there" in got.get("status", ""))
        got, code = logged({"label": "r1 style", "nobody": True, "log": {"dossier": os.path.join(tmp, "none.md"), "lines": noted}})
        check("a log that cannot be written is said, with exit 1", code == 1 and got.get("count") == 0 and "not written" in got.get("status", ""))
        got, code = logged({"label": "r1 style", "nobody": True, "log": {"dossier": dos, "lines": []}})
        check("no lines is no failure", code == 0 and got.get("status") == "nothing to log")
        # A reviewer return's own REVIEW-LENS line: the shard is read from the payload the lens was given.
        import review_shards
        final = os.path.join(tmp, "r1-style-s2.md")
        with open(final, "w") as fh:
            fh.write("MODE: review\nLENS: style\nSCOPE: |\n  %s\n    src/a.ts (new file)\nROUND: 1\nPAYLOAD-END: r1-style-s2 1\n" % review_shards.scope_header(2))
        lens = {"payload": final, "lens": "style", "round": 1, "verdict": "PASS", "requests": 0, "unreached": 0}
        got, code = logged({"label": "r1 style s2", "nobody": True, "log": {"dossier": dos, "lines": [], "lens": lens},
                            "guard": {"root": root, "head": head, "branch": branch}})
        check("a return's lens line names the shard its payload was composed for",
              code == 0 and got.get("count") == 1 and "- REVIEW-LENS: r1 style s2 — PASS, 0 requests, 0 unreached" in open(dos).read())
        got, code = logged({"label": "r1 style s2", "nobody": True, "log": {"dossier": dos, "lines": [], "lens": lens},
                            "guard": {"root": root, "head": "0" * 40, "branch": branch}})
        check("a moved base worktree logs the base-moved line", code == 0 and "- REVIEW-LENS: r1 style s2 — base-moved, 0 requests, 0 unreached" in open(dos).read())
        got, code = logged({"label": "r2 style s2", "nobody": True,
                            "log": {"dossier": dos, "lines": [], "lens": dict(lens, payload=os.path.join(tmp, "gone.md"), round=2, verdict="CHANGES-REQUIRED", requests=1)}})
        check("a return whose payload cannot be read is logged with no shard",
              code == 0 and "- REVIEW-LENS: r2 style — CHANGES-REQUIRED, 1 requests, 0 unreached" in open(dos).read())
        got, code = logged({"label": "r3 style", "nobody": True,
                            "log": {"dossier": dos, "lines": ["OBJECTION: OBJECTION-style-r3-1 — src/a.ts:4 — blocking — the member has no reader (r3 style)"],
                                    "lens": dict(lens, payload=os.path.join(tmp, "gone.md"), round=3, verdict="CHANGES-REQUIRED", requests=1,
                                                 objections=["OBJECTION-style-r3-1", "not an id"])}})
        check("a return's lens line names the objections it filed; an id of another form is left out",
              code == 0 and got.get("count") == 2 and "- REVIEW-LENS: r3 style — CHANGES-REQUIRED, 1 requests, 0 unreached, objections OBJECTION-style-r3-1\n" in open(dos).read())
        # A saved return (SubagentStop) replaces the body, accepted only with the sum of the returned text.
        from verify_return import saved_path, text_sum
        home = os.environ.get("HOME")
        os.environ["HOME"] = os.path.join(tmp, "home")
        pay = os.path.join(tmp, "PL.md")
        said = "line é 😀\nNOTICED: none"
        os.makedirs(os.path.dirname(saved_path(pay)))
        with open(saved_path(pay), "w", encoding="utf-8") as fh:
            json.dump({"payload": pay, "text": said, "structured": {"document": "## CR-2: y"}}, fh)

        def with_saved(name: str, **saved: str) -> tuple[list[str], str]:
            dest = os.path.join(tmp, "saved", name)
            sp = HEAD + json.dumps({"label": name, "path": dest, "saved": saved}) + "\n" + END + "\n"
            run = subprocess.run([sys.executable, os.path.abspath(__file__)], input=sp, capture_output=True, text=True)
            return run.stdout.splitlines(), open(dest, encoding="utf-8").read() if os.path.exists(dest) else ""
        out, text = with_saved("text", payload=pay, sum=text_sum(said))
        check("saved: the text is written from the file, and the line says so",
              out[0].startswith("WRITTEN ") and '"from": "saved"' in out[0] and text == said + "\n")
        out, text = with_saved("field", payload=pay, sum=text_sum("## CR-2: y"), field="document")
        check("saved: a field of the structured return is written", out[0].startswith("WRITTEN ") and text == "## CR-2: y\n")
        for name, saved in (("stale", {"payload": pay, "sum": text_sum(said + "x")}),
                            ("missing", {"payload": pay + ".none", "sum": text_sum(said)})):
            out, text = with_saved(name, **saved)
            check("saved: a %s file is UNSAVED and writes nothing" % name, out[0].startswith("UNSAVED ") and text == "")
        check("saved: a verified section says it came from the file, a pasted one does not",
              '"from": "saved"' in result_line({"label": "a", "from": "saved"}, "clean", [], "") and '"from"' not in result_line({"label": "a"}, "clean", [], ""))
        if home is None:
            del os.environ["HOME"]
        else:
            os.environ["HOME"] = home
        # LRN-0101: the manifest's spawn count against the returned sections.
        man = os.path.join(tmp, "wave.txt")
        with open(man, "w") as fh:
            fh.write("kind=unit-test-author payload=/r/UT-A.md\nkind=integration-test-author payload=/r/IT-1.md\n")
        one = HEAD + json.dumps({"label": "UT-A"}) + "\nx\n" + END + "\n"
        two = one + HEAD + json.dumps({"label": "IT-1", "nobody": True}) + "\n" + END + "\n"
        short = subprocess.run([sys.executable, os.path.abspath(__file__), "--manifest", man], input=one,
                               capture_output=True, text=True)
        full = subprocess.run([sys.executable, os.path.abspath(__file__), "--manifest", man], input=two,
                              capture_output=True, text=True)
        check("a wave short of its manifest is a SPAWN-DEFECT with exit 1",
              short.returncode == 1 and "SPAWN-DEFECT" in short.stdout and '"manifest": 2' in short.stdout)
        check("a complete wave (a silent return counts) passes", full.returncode == 0 and "SPAWN-DEFECT" not in full.stdout)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
