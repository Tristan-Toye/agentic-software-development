#!/usr/bin/env python3
"""Read the shadow evidence of the mechanical-phase drivers next to what the orchestrator did by hand.

In shadow mode (`ASD_DRIVER_<NAME>=shadow`, set through scripts/driver_modes.py) the
orchestrator does a phase's manual steps as today and then runs the driver once; the
driver saves `<git common dir>/asd-drivers/driver-shadow/<dossier>/<driver>-<ts>.json`.
This report puts, per driver:

    runs        the number of shadow runs and their exit codes (2 = a surprise)
    findings    what the driver found (from the evidence files)
    build log   the orchestrator's own Build log lines for that phase (the dossier's
                `## Build log`, read with dossier_edit.section; the dossier is
                <root>/.discovery/dossiers/<ID>.md, or the copy in the worktree its
                front matter names when that one has the longer log)
    agreement   only where it is mechanical, else `needs human read`; never guessed:
                test_round     the driver's failed-test count vs the failed counts of the
                               `SUITE:` lines
                pre_fanout_check, strength_gate_prep: always `needs human read`
                vr_promote_preview: always `needs human read`; its findings are the flows whose
                               seq draft could not be built (the detail: flows built ok vs failed)

and one verdict line per driver:

    READY-FOR-ON  at least 3 dossiers with shadow runs, no surprise exit, no disagreement
                  (dossiers marked `needs human read` do not block; read them)
    NOT-YET       with the reason (fewer than 3 dossiers, a surprise exit, a disagreement,
                  shadow runs whose facts report failed builds: built_ok / failed)
    NO-ON         the driver has no on mode (driver_modes.NO_ON): shadow only, never READY-FOR-ON
    NO-DATA       no shadow evidence at all

Usage:
    driver_shadow_report.py [ID ...] [--root DIR] [--driver NAME ...] [--json]
    driver_shadow_report.py --selftest
Without IDs, every dossier that has shadow evidence. `--evidence DIR` and `--dossiers DIR`
override the two locations (tests). Exit 0 report printed, 2 unusable input.

No third-party imports.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dossier_edit  # noqa: E402
import driver_modes  # noqa: E402

DRIVERS = driver_modes.NAMES
MIN_DOSSIERS = 3
LINE_SHOW = 6
# The orchestrator's build-log lines that belong to each driver's phase.
PHASE_LINES = {
    "pre_fanout_check": r"(?i)phase 3|census|frozen|checklist|receipt|validat|slice|criteria|\bgates?\b",
    "strength_gate_prep": r"(?i)strength|coverage|weak|stub|red[- ]run",
    "test_round": r"SUITE|(?i:arbitrat|round|failing|failed)",
    "vr_promote_preview": r"(?i)vr_promote|Diagrams new|seq draft|visual review|promot",
}
# a SUITE line the orchestrator logged: `SUITE:` at the start of the entry, never a word inside another line
SUITE_LINE = re.compile(r"^[\s\-*]*SUITE:")
SUITE_FAILED = re.compile(r"(\d+) failed")


def split_front(text: str) -> dict:
    lines = text.split("\n")
    out: dict = {}
    if lines and lines[0].strip() == "---":
        for ln in lines[1:]:
            if ln.strip() == "---":
                break
            k, sep, v = ln.partition(":")
            if sep:
                out[k.strip()] = v.strip().strip("'\"")
    return out


def build_log(path: str) -> list[str]:
    """The Build log lines of a dossier file, newest last; empty when there is no section."""
    try:
        text = dossier_edit.read(path)
        sec = dossier_edit.section(text, "Build log")
    except (OSError, dossier_edit.Refused):
        return []
    rows = [re.sub(r"^\d+\t", "", r) for r in sec.split("\n")[1:]]
    return [r.strip() for r in rows if r.strip()]


def dossier_log(dossiers_dir: str, dossier: str) -> tuple[list[str], str]:
    """(Build log lines, the file they came from). The worktree copy of a dossier in flight
    can hold lines the main copy has not; the longer log wins."""
    main = os.path.join(dossiers_dir, f"{dossier}.md")
    if not os.path.isfile(main):   # dossier files are named `<ID>-<slug>.md`; the bare `<ID>.md` is the old layout
        named = sorted(glob.glob(os.path.join(dossiers_dir, f"{dossier}-*.md")))
        main = named[0] if named else main
    best: tuple[list[str], str] = ([], "")
    paths = [main]
    try:
        wt = split_front(dossier_edit.read(main)).get("worktree", "")
        if wt:
            paths.insert(0, os.path.join(os.path.expanduser(wt), ".discovery", "dossiers", f"{dossier}.md"))
    except OSError:
        pass
    for p in paths:
        if os.path.isfile(p):
            rows = build_log(p)
            if len(rows) > len(best[0]) or not best[1]:
                best = (rows, p)
    return best


def run_time(data: dict, path: str):
    """When one evidence file was written: its `time` field, else the timestamp in its name (`<driver>-YYYYMMDDTHHMMSS...Z.json`), else None."""
    import datetime as dt
    try:
        t = dt.datetime.fromisoformat(str(data.get("time")))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        pass
    m = re.search(r"-(\d{8}T\d{6})\d*Z\.json$", path)
    if m:
        return dt.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc)
    return None


def parse_since(value: str, root: str):
    """--since: an ISO date or datetime (no zone = UTC), else a git revision in `root` (its commit time)."""
    import datetime as dt
    try:
        t = dt.datetime.fromisoformat(value)
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        pass
    import subprocess
    for where in (root, os.path.dirname(os.path.abspath(__file__))):   # the target repo, then the plugin's own (driver fixes live there)
        proc = subprocess.run(["/usr/bin/git", "-C", where, "log", "-1", "--format=%cI", value], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return dt.datetime.fromisoformat(proc.stdout.strip().splitlines()[-1])
    raise SystemExit(f"driver_shadow_report.py: --since {value!r} is neither a date nor a revision in {root} or the plugin")


def load_runs(evidence: str, dossier: str, since=None) -> tuple[dict[str, list[dict]], list[str], int]:
    """({driver: [evidence dict, oldest first]} for one dossier's shadow directory, notes on unreadable files,
    the number of files dropped for being older than `since`). A file with no readable time is kept."""
    runs: dict[str, list[dict]] = {}
    notes: list[str] = []
    dropped = 0
    for f in sorted(glob.glob(os.path.join(evidence, "driver-shadow", dossier, "*.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            name = str(data.get("driver") or os.path.basename(f).rsplit("-", 1)[0])
            data["_file"] = f
            if since is not None:
                t = run_time(data, f)
                if t is not None and t < since:
                    dropped += 1
                    continue
            runs.setdefault(name, []).append(data)
        except (OSError, ValueError) as err:
            notes.append(f"{f}: unreadable ({err})")
    return runs, notes, dropped


def agreement(driver: str, runs: list[dict], log: list[str], have_log: bool) -> tuple[str, str]:
    """(status, detail): status is agree | disagree | needs human read. Only where the comparison is well defined."""
    human = ("needs human read", "no mechanical comparison is defined for this driver")
    if driver == "test_round":
        suites = [ln for ln in log if SUITE_LINE.match(ln)]
        if not suites:
            return "needs human read", "the build log has no SUITE: line"
        logged = {int(m.group(1)) for ln in suites for m in [SUITE_FAILED.search(ln)] if m}
        if not logged:
            return "needs human read", "the SUITE: lines carry no failed count"
        counts = []
        for r in runs:
            s = (r.get("facts") or {}).get("suite")
            if isinstance(s, dict) and isinstance(s.get("failed"), int):
                counts.append(s["failed"])
        if not counts:
            return "needs human read", "the shadow runs recorded no suite count (a surprise stop)"
        missing = [c for c in counts if c not in logged]
        if not missing:
            return "agree", f"driver failed counts {counts} all appear in SUITE: lines {sorted(logged)}"
        return "disagree", f"driver counted {missing} failed; the SUITE: lines say {sorted(logged)}"
    if driver == "vr_promote_preview":
        ok = sum(int((r.get("facts") or {}).get("built_ok") or 0) for r in runs)
        failed = sum(int((r.get("facts") or {}).get("failed") or 0) for r in runs)
        return human[0], f"{ok} flows built ok, {failed} failed to build a seq draft"
    return human


def report(evidence: str, dossiers_dir: str, ids: list[str], only: list[str], since=None) -> dict:
    if not ids:
        ids = sorted(os.path.basename(p) for p in glob.glob(os.path.join(evidence, "driver-shadow", "*")) if os.path.isdir(p))
    per: dict[str, dict] = {n: {"dossiers": []} for n in DRIVERS if not only or n in only}
    notes: list[str] = []
    dropped = 0
    for d in ids:
        runs_by, n, k = load_runs(evidence, d, since)
        notes += n
        dropped += k
        log, src = dossier_log(dossiers_dir, d)
        for name, runs in runs_by.items():
            if name not in per:
                continue
            pat = re.compile(PHASE_LINES.get(name, r"$^"))
            status, detail = agreement(name, runs, log, bool(src))
            per[name]["dossiers"].append({
                "dossier": d,
                "runs": len(runs),
                "exits": [r.get("exit") for r in runs],
                "surprises": sum(1 for r in runs if r.get("exit") == 2),
                "built_ok": sum(int((r.get("facts") or {}).get("built_ok") or 0) for r in runs),
                "built_failed": sum(int((r.get("facts") or {}).get("failed") or 0) for r in runs if "built_ok" in (r.get("facts") or {})),
                "findings": [f for r in runs for f in r.get("findings", [])],
                "stopped_at": [r["stopped_at"] for r in runs if r.get("stopped_at")],
                "build_log": [ln for ln in log if pat.search(ln)],
                "build_log_source": src,
                "agreement": status,
                "agreement_detail": detail,
            })
    for name, p in per.items():
        ds = p["dossiers"]
        surprises = [d["dossier"] for d in ds if d["surprises"]]
        disagree = [d["dossier"] for d in ds if d["agreement"] == "disagree"]
        human = [d["dossier"] for d in ds if d["agreement"] == "needs human read"]
        if not ds:
            p["verdict"], p["reason"] = "NO-DATA", "no shadow evidence"
        elif len(ds) < MIN_DOSSIERS:
            p["verdict"], p["reason"] = "NOT-YET", f"{len(ds)} of {MIN_DOSSIERS} dossiers with shadow runs"
        elif surprises:
            p["verdict"], p["reason"] = "NOT-YET", "surprise exit (2) in " + ", ".join(surprises)
        elif disagree:
            p["verdict"], p["reason"] = "NOT-YET", "driver and orchestrator disagree in " + ", ".join(disagree)
        elif sum(d["built_failed"] for d in ds) and name not in driver_modes.NO_ON:
            ok, bad = sum(d["built_ok"] for d in ds), sum(d["built_failed"] for d in ds)
            p["verdict"], p["reason"] = "NOT-YET", f"shadow runs report failed builds: {ok} built ok, {bad} failed"
        elif name in driver_modes.NO_ON:
            ok, bad = sum(d["built_ok"] for d in ds), sum(d["built_failed"] for d in ds)
            p["verdict"] = "NO-ON"
            p["reason"] = f"shadow only: {driver_modes.NO_ON[name]}" + (f"; {ok} built ok, {bad} failed" if ok or bad else "")
        else:
            p["verdict"] = "READY-FOR-ON"
            p["reason"] = f"{len(ds)} dossiers, no surprise exit, no disagreement" + (f"; {len(human)} need a human read: {', '.join(human)}" if human else "")
        if surprises and len(ds) < MIN_DOSSIERS:
            p["reason"] += "; surprise exit (2) in " + ", ".join(surprises)
        if disagree and len(ds) < MIN_DOSSIERS:
            p["reason"] += "; disagreement in " + ", ".join(disagree)
    if since is not None:
        notes.append(f"--since {since.isoformat()}: {dropped} evidence file(s) older than that were ignored")
    return {"drivers": per, "dossiers": ids, "notes": notes, "dropped": dropped}


def render(rep: dict) -> str:
    out: list[str] = []
    for name, p in rep["drivers"].items():
        out.append(f"== {name}")
        for d in p["dossiers"]:
            out.append(f"  {d['dossier']}: {d['runs']} shadow run(s), exits {d['exits']}" + (f", {d['surprises']} surprise(s)" if d["surprises"] else ""))
            for s in d["stopped_at"][:2]:
                out.append(f"    stopped at: {s[:160]}")
            for f in d["findings"][:LINE_SHOW]:
                out.append(f"    driver finding: {f[:160]}")
            if len(d["findings"]) > LINE_SHOW:
                out.append(f"    (+{len(d['findings']) - LINE_SHOW} more findings in the evidence file)")
            for ln in d["build_log"][-LINE_SHOW:]:
                out.append(f"    build log: {ln[:160]}")
            if not d["build_log"]:
                out.append("    build log: (no matching line)" if d["build_log_source"] else "    build log: (dossier not found)")
            out.append(f"    agreement: {d['agreement']} ({d['agreement_detail']})")
        out.append(f"  VERDICT {name}: {p['verdict']} ({p['reason']})")
    for n in rep["notes"]:
        out.append("note: " + n)
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Shadow evidence of the drivers next to the orchestrator's build-log lines.")
    ap.add_argument("ids", nargs="*", help="dossier ids (default: every dossier with shadow evidence)")
    ap.add_argument("--root", help="the main checkout (default: found from the working directory)")
    ap.add_argument("--driver", action="append", default=[], choices=DRIVERS, help="only this driver (repeatable)")
    ap.add_argument("--evidence", help="the asd-drivers directory (default: <git common dir>/asd-drivers)")
    ap.add_argument("--dossiers", help="the dossiers directory (default: <root>/.discovery/dossiers)")
    ap.add_argument("--since", help="ignore evidence older than this: an ISO date or datetime (UTC when no zone) or a git revision in --root (its commit time); default all evidence")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.evidence:
        evidence = a.evidence
        root = a.root or os.getcwd()
    else:
        import driver_common as dc

        root = a.root or dc.main_checkout(os.getcwd())
        evidence = dc.evidence_root(root)
    dossiers = a.dossiers or os.path.join(root, ".discovery", "dossiers")
    if not os.path.isdir(os.path.join(evidence, "driver-shadow")) and not a.ids:
        print(f"driver_shadow_report.py: no shadow evidence under {evidence}")
    rep = report(evidence, dossiers, a.ids, a.driver, parse_since(a.since, root) if a.since else None)
    print(json.dumps(rep, indent=1) if a.json else render(rep))
    return 0


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)

    def ev(base: str, dossier: str, driver: str, n: int, exit_: int, findings=None, facts=None, stopped=None) -> None:
        d = os.path.join(base, "driver-shadow", dossier)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{driver}-2026111{n}T000000Z.json"), "w") as fh:
            json.dump({"driver": driver, "mode": "shadow", "dossier": dossier, "exit": exit_, "findings": findings or [],
                       "facts": facts or {}, "stopped_at": stopped}, fh)

    def dossier(base: str, name: str, log: list[str], worktree: str = "") -> None:
        os.makedirs(base, exist_ok=True)
        fm = "---\nid: " + name + "\nstatus: building\n" + (f"worktree: {worktree}\n" if worktree else "") + "---\n"
        with open(os.path.join(base, name + ".md"), "w") as fh:
            fh.write(fm + "# T\n\n## Problem\n\nx\n\n## Build log\n\n" + "\n".join("- " + ln for ln in log) + "\n")

    with tempfile.TemporaryDirectory() as tmp:
        evd, dd = os.path.join(tmp, "asd-drivers"), os.path.join(tmp, "dossiers")
        # strength_gate_prep: three clean dossiers
        for i, d in enumerate(("W-1", "W-2", "W-3")):
            ev(evd, d, "strength_gate_prep", 1, 0, facts={"merged": ["A"]})
            dossier(dd, d, ["Phase 5: merged A", "SUITE: local on abc, base def — 5 passed, 0 failed, 0 skipped; /x.log"])
        # test_round: W-1 agrees (2 failed in the SUITE line), W-2 disagrees, W-3 has a surprise
        ev(evd, "W-1", "test_round", 1, 1, ["x"], {"suite": {"failed": 2, "passed": 5}})
        dossier(dd, "W-1", ["SUITE: local on a, base b — 5 passed, 2 failed, 0 skipped; /l"])
        ev(evd, "W-2", "test_round", 1, 1, ["y"], {"suite": {"failed": 4, "passed": 5}})
        ev(evd, "W-3", "test_round", 1, 2, stopped="no failure parsed")
        # pre_fanout_check: only two dossiers
        for d in ("W-1", "W-2"):
            ev(evd, d, "pre_fanout_check", 1, 0)
        # the diagram driver: always a human read, findings carried through
        ev(evd, "W-2", "vr_promote_preview", 1, 1, ["flow f1: step s1 has no call_kind"], {"built_ok": 3, "failed": 1})
        # a corrupt evidence file is noted, not fatal
        with open(os.path.join(evd, "driver-shadow", "W-3", "pre_fanout_check-1.json"), "w") as fh:
            fh.write("{bad")
        rep = report(evd, dd, [], [])
        v = {n: p["verdict"] for n, p in rep["drivers"].items()}
        check("dossiers are found from the shadow directories", rep["dossiers"] == ["W-1", "W-2", "W-3"])
        check("strength_gate_prep: 3 dossiers, no surprise -> READY-FOR-ON", v["strength_gate_prep"] == "READY-FOR-ON")
        check("test_round: a surprise exit -> NOT-YET naming it", v["test_round"] == "NOT-YET" and "W-3" in rep["drivers"]["test_round"]["reason"])
        tr = {d["dossier"]: d for d in rep["drivers"]["test_round"]["dossiers"]}
        check("test_round: matching failed count agrees, differing disagrees, a surprise run has no count to compare",
              tr["W-1"]["agreement"] == "agree" and tr["W-2"]["agreement"] == "disagree" and tr["W-3"]["agreement"] == "needs human read" and tr["W-3"]["surprises"] == 1)
        dossier(dd, "W-2", ["round 1 arbitrated"])
        check("test_round: no SUITE line in the log needs a human read",
              report(evd, dd, ["W-2"], [])["drivers"]["test_round"]["dossiers"][0]["agreement"] == "needs human read")
        dossier(dd, "W-2", ["SUITE: local on a, base b — 5 passed, 4 failed, 0 skipped; /l"])
        check("test_round: a failed count present in a SUITE line agrees",
              report(evd, dd, ["W-2"], [])["drivers"]["test_round"]["dossiers"][0]["agreement"] == "agree")
        check("pre_fanout_check: two dossiers -> NOT-YET with the count", v["pre_fanout_check"] == "NOT-YET" and "2 of 3" in rep["drivers"]["pre_fanout_check"]["reason"])
        check("pre_fanout_check: never a mechanical agreement", all(d["agreement"] == "needs human read" for d in rep["drivers"]["pre_fanout_check"]["dossiers"]))
        # --since drops older evidence and says how many; the default keeps all of it
        import datetime as _dt
        base_rep = report(evd, dd, [], [])
        cut = _dt.datetime(2026, 11, 13, tzinfo=_dt.timezone.utc)
        sin = report(evd, dd, [], [], cut)
        check("--since: older evidence is dropped and counted", sin["dropped"] > 0 and any("ignored" in n for n in sin["notes"]) and base_rep["dropped"] == 0)
        check("--since: a surprise older than the cut no longer blocks its driver",
              sum(x["runs"] for p in sin["drivers"].values() for x in p["dossiers"]) < sum(x["runs"] for p in base_rep["drivers"].values() for x in p["dossiers"]))
        check("--since: a date parses as UTC", parse_since("2026-11-13", tmp) == cut)
        check("--since: a revision resolves to its commit time", parse_since("HEAD", tmp) is not None)
        check("a corrupt evidence file is a note, not a count", any("unreadable" in n for n in rep["notes"]))
        # only the SUITE: line counts: build-log entries that merely contain scope / drift / failed words are not it
        ev(evd, "W-5", "test_round", 1, 1, ["z"], {"suite": {"failed": 3, "passed": 5}})
        dossier(dd, "W-5", ["CR-4 accepted: the scope of the fix drifts past the owned paths, 3 failed checks",
                            "AMBIGUITY-SETTLED: the scope reading, 3 failed", "RETURNED P1 with 3 failed; drift noted", "SUITEX 3 failed"])
        check("test_round: CR-4 / AMBIGUITY-SETTLED / RETURNED lines are not SUITE: lines -> needs human read",
              report(evd, dd, ["W-5"], ["test_round"])["drivers"]["test_round"]["dossiers"][0]["agreement"] == "needs human read")
        dossier(dd, "W-5", ["CR-4 scope drift, 9 failed", "- SUITE: local on a, base b — 5 passed, 3 failed, 0 skipped; /l"])
        m = report(evd, dd, ["W-5"], ["test_round"])
        check("test_round: only the SUITE: line is compared; --driver narrows",
              m["drivers"]["test_round"]["dossiers"][0]["agreement"] == "agree" and list(m["drivers"]) == ["test_round"])
        # the worktree copy with the longer log wins
        wt = os.path.join(tmp, "wt")
        dossier(os.path.join(wt, ".discovery", "dossiers"), "W-9", ["a", "b", "SUITE: local on x, base y — 1 passed, 1 failed; /l"])
        dossier(dd, "W-9", ["a"], worktree=wt)
        check("the worktree copy of the dossier is read when its log is longer", len(dossier_log(dd, "W-9")[0]) == 3)
        check("a missing dossier is not fatal", dossier_log(dd, "W-404") == ([], ""))
        with open(os.path.join(dd, "W-77-some-slug.md"), "w") as fh:
            fh.write("---\nid: W-77\n---\n## Build log\n- one\n- two\n")
        check("a dossier named <ID>-<slug>.md is found", dossier_log(dd, "W-77")[1].endswith("W-77-some-slug.md"))
        text = render(rep)
        vp = rep["drivers"]["vr_promote_preview"]["dossiers"][0]
        check("vr_promote_preview: needs human read, built ok vs failed in the detail",
              vp["agreement"] == "needs human read" and "3 flows built ok, 1 failed" in vp["agreement_detail"] and vp["findings"] == ["flow f1: step s1 has no call_kind"])
        # rule tests on their own evidence: failed builds block a driver that has an on mode; a no-on driver is NO-ON
        evd2 = os.path.join(tmp, "evidence2")
        for d in ("W-1", "W-2", "W-3"):
            ev(evd2, d, "strength_gate_prep", 1, 0, [], {"built_ok": 0, "failed": 4})
            ev(evd2, d, "vr_promote_preview", 1, 0, [], {"built_ok": 5, "failed": 0})
        dd2 = os.path.join(tmp, "dossiers2")
        for d in ("W-1", "W-2", "W-3"):
            dossier(dd2, d, ["Phase 5: merged A"])
        rep2 = report(evd2, dd2, [], ["strength_gate_prep", "vr_promote_preview"])
        mp2, vp2 = rep2["drivers"]["strength_gate_prep"], rep2["drivers"]["vr_promote_preview"]
        check("failed builds in the shadow facts -> NOT-YET with the counts", mp2["verdict"] == "NOT-YET" and "0 built ok, 12 failed" in mp2["reason"])
        check("vr_promote_preview has an on mode: clean shadow evidence is READY-FOR-ON", vp2["verdict"] == "READY-FOR-ON")
        driver_modes.NO_ON["vr_promote_preview"] = "test"
        try:
            vp3 = report(evd2, dd2, [], ["vr_promote_preview"])["drivers"]["vr_promote_preview"]
        finally:
            driver_modes.NO_ON.clear()
        check("a driver with no on mode is NO-ON, never READY-FOR-ON", vp3["verdict"] == "NO-ON" and "shadow only" in vp3["reason"])
        check("the text names a verdict line per driver", all(f"VERDICT {n}:" in text for n in DRIVERS))
        check("--json round-trips", json.loads(json.dumps(rep))["drivers"]["strength_gate_prep"]["verdict"] == "READY-FOR-ON")
        check("an empty evidence directory is NO-DATA for all", all(p["verdict"] == "NO-DATA" for p in report(os.path.join(tmp, "none"), dd, [], [])["drivers"].values()))
    if failures:
        print("driver_shadow_report selftest FAILED: " + "; ".join(failures))
        return 1
    print("driver_shadow_report selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
