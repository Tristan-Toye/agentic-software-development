#!/usr/bin/env python3
"""Ask the TypeScript compiler two questions a text scan cannot answer: which call drops the outcome its callee returns, and which new property is written and never read.

A reviewer finds these only by reading every call and every type of a change, and a change of
some thousand lines is too long for that. The compiler knows both in a minute. Locations are
CURRENT STATE (`path:line`), never diff text.

# Usage

    rf_ts_semantics.py --root DIR --base SHA [--head HEAD] [--max N=30] [--limit N=400] [--timeout S=240]
                       [--field] [--out FILE.json] [--log DOSSIER]
    rf_ts_semantics.py --selftest

Prints one line per finding, dropped outcomes first, at most `--max` of them (the rest are
counted on a `... <n> more` line, never dropped silently):

    path:line  discarded   bindSessionChat() returns Promise<boolean> and the caller drops it  — declared other/path:line
    path:line  write-only  ReplyUpdate.final  — written at 1 place, read at none

then one summary line for the build log:

    TS-SEMANTICS: <n> in <k> files (discarded 2, write-only 1); <c> call statements and <p> properties checked
    TS-SEMANTICS: none in <k> files; <c> call statements and <p> properties checked
    TS-SEMANTICS: none in <k> files; <c> call statements checked; no property judged, <n> imports of the changed files do not resolve (install the dependencies)
    TS-SEMANTICS: not measured — <why>      (no TypeScript among the changed files, or no compiler)

# What is measured

For the lines the build ADDED between `--base` and `--head`, in TypeScript files outside tests
(`.ts`, `.tsx`, `.mts`, `.cts`), with one compiler program per `tsconfig.json`:

- `discarded` — a statement that is only a call (with or without `await`), where the function is
  the repository's own and returns an outcome a caller must read: `boolean`, a type named
  `...Result` or `...Outcome`, or a union of shapes told apart by one literal property. A call
  into a library is never listed. Gated: `fact_gate.py` holds the change until the caller reads
  the outcome, or the function returns nothing, or the build log has a
  `FACT-RULED: discarded <path> <callee> — ...` line.
- `write-only` — a property of a declared type (a type alias, an interface, a class, a typed
  parameter) that the program writes and never reads outside tests. Not listed: a property of a
  callback's parameter type; a property whose value leaves for another declared type, a spread,
  or a place that takes any value (the read is then somewhere this search cannot follow); a type
  that a source file outside the tsconfig's program names. At most `--limit` properties are
  searched, and the summary says when that cut the search. No property of a tsconfig program
  is judged while an import of one of its changed files does not resolve (the dependencies
  are not installed): a read through an unknown type is invisible. The summary names such a
  program. A fact, a reason to look, never a verdict: a field that only an external client
  reads looks the same.

The compiler is the target repository's own `typescript` (see `code_nav.ts_module_for`), run
with bun or node. Without it the summary says `not measured` and why.

Exit codes: 0 the report printed (findings or none, or not measured); 2 unusable input (not a
git repository, an unknown base).

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter

import code_nav
import review_signals as rs
import rf_observables as obs

TYPED_EXT = (".ts", ".tsx", ".mts", ".cts")
KINDS = ("discarded", "write-only")


def changed_files(root: str, base: str, head: str) -> tuple[dict[str, list[int]], list[str]]:
    """({path: added line numbers} of the typed files outside tests, every changed path)."""
    paths, added = rs.added_lines(root, base, head)
    files = {}
    for p in paths:
        if os.path.splitext(p)[1] not in TYPED_EXT or rs.TEST_PATH.search(p) or obs.EXTRA_TEST.search(p):
            continue
        if added.get(p) and os.path.isfile(os.path.join(root, p)):
            files[p] = sorted(added[p])
    return files, paths


def named_outside(root: str, program: set[str], word: str) -> bool:
    """True when a tracked source file that the program does not hold names `word`: that file can read what the
    compiler did not see."""
    if not word:
        return False
    proc = subprocess.run(["git", "-C", root, "grep", "-l", "-I", "-w", "-F", "-e", word], capture_output=True, text=True, encoding="utf-8", errors="replace")
    real = os.path.realpath(root)
    return any(os.path.splitext(p)[1] in rs.TS_EXT and not rs.TEST_PATH.search(p) and os.path.join(real, p) not in program for p in proc.stdout.splitlines())


def scan(root: str, base: str, head: str, limit: int = 400, timeout: float = 240.0) -> dict:
    """{items, files, calls, props, searched, unmeasured, unresolved, blind, programs, why}: `why` is the `not measured`
    reason, or ""; `blind` names the tsconfig programs whose properties were not judged."""
    out = {"items": [], "files": 0, "calls": 0, "props": 0, "searched": 0, "unmeasured": 0, "unresolved": 0, "blind": [], "programs": 0, "why": ""}
    files, paths = changed_files(root, base, head)
    if not files:
        out["why"] = rs.unread_note(paths)
        return out
    real = os.path.realpath(root)
    module, why = code_nav.ts_module_for(os.path.join(real, next(iter(files))))
    if module is None:
        out["why"] = why
        return out
    try:
        res = code_nav.ts_call({"op": "semantics", "ts": module, "files": {os.path.join(real, p): ls for p, ls in files.items()}, "limit": limit}, timeout)
    except code_nav.Unusable as err:
        out["why"] = str(err)
        return out
    if "error" in res:
        out["why"] = str(res["error"])
        return out

    def rel(path: str) -> str:
        return os.path.relpath(os.path.realpath(path), real)

    items = []
    for d in res.get("discarded", []):
        decl_path, _, decl_line = d["declared"].rpartition(":")
        items.append({"kind": "discarded", "path": rel(d["file"]), "line": d["line"], "callee": re.sub(r"\s+", "", d["callee"]),
                      "returns": d["returns"], "awaited": bool(d["awaited"]), "declared": "%s:%s" % (rel(decl_path), decl_line)})
    programs = {config: {os.path.realpath(f) for f in held} for config, held in res.get("programs", {}).items()}

    def project_of(config: str) -> str:
        where = rel(os.path.dirname(config)) if config else ""
        return "" if where == "." else where

    # in a program with an import that does not resolve, a read through its types is invisible: no property of it is judged
    blind = {config: n for config, n in (res.get("unresolved") or {}).items() if n}
    outside: dict[tuple[str, str], bool] = {}
    for w in res.get("write_only", []):
        if w.get("project", "") in blind:
            continue
        owner = w.get("owner", "")
        key = (w.get("project", ""), owner.rstrip("()"))
        if key not in outside:
            outside[key] = named_outside(root, programs.get(key[0], set()), key[1])
        if outside[key]:
            continue
        items.append({"kind": "write-only", "path": rel(w["file"]), "line": w["line"], "name": w["name"], "owner": owner,
                      "writes": w["writes"], "test_reads": w.get("test_reads", 0), "project": project_of(w.get("project", ""))})
    items.sort(key=lambda i: (KINDS.index(i["kind"]), i["path"], i["line"]))
    out.update(items=items, files=len(files), calls=res.get("calls", 0), props=res.get("props", 0),
               searched=res.get("props_searched", 0), unmeasured=len(res.get("unmeasured", [])), unresolved=sum(blind.values()),
               blind=sorted(project_of(c) or "the root program" for c in blind), programs=len(programs))
    return out


def gated_with_note(root: str, base: str, head: str) -> tuple[list[dict], str]:
    """(the items `fact_gate.py` holds a change for, why the compiler did not measure or "")."""
    res = scan(root, base, head)
    seen: dict[str, dict] = {}
    for i in res["items"]:
        if i["kind"] != "discarded":
            continue
        key = "%s %s" % (i["path"], i["callee"])
        if key in seen:
            seen[key]["count"] += 1
            continue
        seen[key] = {"kind": "discarded", "key": key, "where": "%s:%d" % (i["path"], i["line"]), "count": 1,
                     "text": "the call drops the %s that %s() returns (declared %s)" % (i["returns"], i["callee"], i["declared"])}
    # no TypeScript in the change is nothing to measure; a missing or failing compiler is a gap to say
    return list(seen.values()), ("" if not res["why"] or res["why"].startswith("no ") and "changed" in res["why"] else res["why"])


def gated(root: str, base: str, head: str) -> list[dict]:
    """The items `fact_gate.py` holds a change for: one per (file, callee) whose outcome a call drops."""
    return gated_with_note(root, base, head)[0]


def render(res: dict, cap: int) -> tuple[list[str], str]:
    if res["why"]:
        return [], f"TS-SEMANTICS: not measured — {res['why']}"
    lines = []
    for i in res["items"][:cap]:
        if i["kind"] == "discarded":
            how = "and the caller drops it" if i["awaited"] else "and the caller does not await or read it"
            lines.append(f"{i['path']}:{i['line']}  discarded   {i['callee']}() returns {i['returns']} {how}  — declared {i['declared']}")
        else:
            name = (i["owner"] + "." if i["owner"] and not i["owner"].endswith("()") else i["owner"] + " " if i["owner"] else "") + i["name"]
            places = "%d place%s" % (i["writes"], "" if i["writes"] == 1 else "s")
            read = "read only in tests" if i["test_reads"] else "read at none"
            lines.append(f"{i['path']}:{i['line']}  write-only  {name}  — written at {places}, {read}")
    if len(res["items"]) > cap:
        lines.append(f"... {len(res['items']) - cap} more (raise --max to list them)")
    checked = f"{res['calls']} call statements and {res['searched']} properties checked"
    blind = res.get("blind") or []
    if blind and len(blind) >= res.get("programs", 0):
        checked = (f"{res['calls']} call statements checked; no property judged, {res['unresolved']} imports of the changed files do not resolve "
                   "(install the dependencies)")
    else:
        if res["searched"] < res["props"]:
            checked += f", {res['props'] - res['searched']} properties not searched (raise --limit)"
        if blind:
            checked += f"; no property judged in {', '.join(blind)}, {res['unresolved']} imports do not resolve there (install the dependencies)"
    if res["unmeasured"]:
        checked += f", {res['unmeasured']} files outside every tsconfig program"
    if not res["items"]:
        return lines, f"TS-SEMANTICS: none in {res['files']} files; {checked}"
    kinds = Counter(i["kind"] for i in res["items"])
    places = len({i["path"] for i in res["items"]})
    return lines, (f"TS-SEMANTICS: {len(res['items'])} in {places} files (" + ", ".join(f"{k} {kinds[k]}" for k in KINDS if kinds[k]) + f"); {checked}")


def field_block(lines: list[str], summary: str) -> str:
    body = [summary] + (["What the TypeScript compiler measured (current state, a reason to look, never a verdict):"] + ["  " + l for l in lines] if lines else [])
    return "TS-SEMANTICS: |\n" + "\n".join("  " + b for b in body)


# ---------------------------------------------------------------- selftest

FIXTURE = {
    "tsconfig.json": '{"compilerOptions": {"strict": true, "target": "es2022", "module": "esnext", "moduleResolution": "bundler", "noEmit": true}, "include": ["src"]}\n',
    "src/repo.ts": (
        "export type SaveResult = { ok: true; id: string } | { ok: false; reason: string }\n"
        "export async function bind(id: string): Promise<boolean> {\n  return id.length > 0\n}\n"
        "export function save(id: string): SaveResult {\n  return id ? { ok: true, id } : { ok: false, reason: \"empty\" }\n}\n"
        "export async function note(text: string): Promise<void> {\n  void text\n}\n"
        "export function count(xs: string[]): number {\n  return xs.length\n}\n"),
    "src/use.ts": (
        "import { bind, count, note, save } from \"./repo\"\n\n"
        "export type Update = { text: string; final: boolean }\n"
        "export type Ids = { callId: string; capability: string }\n"
        "export type Gate = { callId: string; capability: string; organizationName: string }\n"
        "type Sent = { body: string; trace: string }\n"
        "export type Props = { onStart: (input: { code: string }) => void }\n\n"
        "function open(ids: Ids): string {\n  return ids.callId + ids.capability\n}\n\n"
        "export async function run(gate: Gate, props: Props): Promise<Update> {\n"
        "  await bind(gate.callId)\n"
        "  bind(\"x\")\n"
        "  save(\"y\")\n"
        "  await note(\"z\")\n"
        "  count([])\n"
        "  new Set<string>().delete(\"a\")\n"
        "  const kept = await bind(\"k\")\n"
        "  open(gate)\n"
        "  props.onStart({ code: \"1\" })\n"
        "  const sent: Sent = { body: \"b\", trace: \"t\" }\n"
        "  JSON.stringify(sent)\n"
        "  return { text: String(kept), final: true }\n"
        "}\n\n"
        "export function show(update: Update): string {\n  return update.text\n}\n\n"
        "export const sample: Gate = { callId: \"c\", capability: \"p\", organizationName: \"o\" }\n\n"
        "export function kept(): string {\n  const r = save(\"q\")\n  return r.ok ? r.id : r.reason\n}\n"),
}


def selftest() -> int:
    failures = []

    def check(name: str, cond: bool, detail: object = "") -> None:
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
        if not cond:
            failures.append(name)

    res = {"why": "", "files": 3, "calls": 9, "props": 12, "searched": 12, "unmeasured": 0, "unresolved": 0, "blind": [], "programs": 1, "items": [
        {"kind": "discarded", "path": "src/use.ts", "line": 14, "callee": "bind", "returns": "Promise<boolean>", "awaited": True, "declared": "src/repo.ts:2"},
        {"kind": "discarded", "path": "src/use.ts", "line": 15, "callee": "bind", "returns": "Promise<boolean>", "awaited": False, "declared": "src/repo.ts:2"},
        {"kind": "write-only", "path": "src/use.ts", "line": 3, "name": "final", "owner": "Update", "writes": 1, "test_reads": 0, "project": ""},
        {"kind": "write-only", "path": "src/use.ts", "line": 9, "name": "limit", "owner": "run()", "writes": 2, "test_reads": 3, "project": ""}]}
    lines, summary = render(res, 30)
    check("a dropped outcome names the callee, the type and the declaration",
          lines[0] == "src/use.ts:14  discarded   bind() returns Promise<boolean> and the caller drops it  — declared src/repo.ts:2", lines[0])
    check("a promise that is not awaited says so", "does not await or read it" in lines[1], lines[1])
    check("a write-only property names its type", lines[2] == "src/use.ts:3  write-only  Update.final  — written at 1 place, read at none", lines[2])
    check("a property of a parameter names the function, and a read in tests is said",
          lines[3] == "src/use.ts:9  write-only  run() limit  — written at 2 places, read only in tests", lines[3])
    check("the summary", summary == "TS-SEMANTICS: 4 in 1 files (discarded 2, write-only 2); 9 call statements and 12 properties checked", summary)
    check("a cap never drops silently", render(res, 1)[0][-1] == "... 3 more (raise --max to list them)")
    cut = dict(res, items=[], props=500, searched=400, unmeasured=2)
    check("none, with what the limit and the tsconfig left out",
          render(cut, 30)[1] == "TS-SEMANTICS: none in 3 files; 9 call statements and 400 properties checked, 100 properties not searched (raise --limit), "
          "2 files outside every tsconfig program", render(cut, 30)[1])
    blind = dict(res, unresolved=7, blind=["the root program"], items=res["items"][:2])
    check("imports that do not resolve are said, and no property is judged",
          render(blind, 30)[1] == "TS-SEMANTICS: 2 in 1 files (discarded 2); 9 call statements checked; no property judged, 7 imports of the changed files do not resolve "
          "(install the dependencies)", render(blind, 30)[1])
    part = dict(res, unresolved=3, blind=["apps/agent"], programs=2)
    check("one program without its dependencies does not silence the other",
          render(part, 30)[1] == "TS-SEMANTICS: 4 in 1 files (discarded 2, write-only 2); 9 call statements and 12 properties checked; "
          "no property judged in apps/agent, 3 imports do not resolve there (install the dependencies)", render(part, 30)[1])
    check("not measured gives the reason", render(dict(res, why="neither bun nor node is on PATH"), 30) == ([], "TS-SEMANTICS: not measured — neither bun nor node is on PATH"))
    check("the payload field is one block", field_block(lines, summary).startswith("TS-SEMANTICS: |\n  TS-SEMANTICS: 4 in 1 files"))

    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(repo, "src"))
        os.makedirs(os.path.join(repo, "other"))

        def run(*args: str) -> None:
            subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *args], capture_output=True, check=True)

        def put(rel: str, text: str) -> None:
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
        run("init", "-q")
        put("README.md", "x\n")
        put("notes.kt", "fun a() {}\n")
        # a reader that the tsconfig below does not include, and that the change does not touch
        put("other/reader.ts", "import type { Update } from \"../src/use\"\nexport const f = (u: Update) => u\n")
        run("add", "-A")
        run("commit", "-q", "-m", "base")
        base = rs.git(repo, "rev-parse", "HEAD").strip()
        for rel_, text in FIXTURE.items():
            put(rel_, text)
        put("src/use.spec.ts", "import { run } from \"./use\"\nvoid run\n")
        run("add", "-A")
        run("commit", "-q", "-m", "change")
        files, paths = changed_files(repo, base, "HEAD")
        check("the typed files outside tests are read", sorted(files) == ["src/repo.ts", "src/use.ts"], sorted(files))
        held = {os.path.join(os.path.realpath(repo), "src", n) for n in ("repo.ts", "use.ts")}
        check("a type that a file outside the program names is not judged",
              named_outside(repo, held, "Update") and not named_outside(repo, held, "Gate") and not named_outside(repo, held, ""))

        real_call, real_module = code_nav.ts_call, code_nav.ts_module_for
        root_real = os.path.realpath(repo)
        fake = {"discarded": [{"file": os.path.join(root_real, "src/use.ts"), "line": 14, "callee": "bind", "returns": "Promise<boolean>", "awaited": True,
                               "declared": os.path.join(root_real, "src/repo.ts") + ":2"},
                              {"file": os.path.join(root_real, "src/use.ts"), "line": 15, "callee": "bind", "returns": "Promise<boolean>", "awaited": False,
                               "declared": os.path.join(root_real, "src/repo.ts") + ":2"}],
                "write_only": [{"file": os.path.join(root_real, "src/use.ts"), "line": 3, "name": "final", "owner": "Update", "writes": 1, "test_reads": 0,
                                "project": os.path.join(root_real, "src", "tsconfig.json")},
                               {"file": os.path.join(root_real, "src/use.ts"), "line": 5, "name": "organizationName", "owner": "Gate", "writes": 1, "test_reads": 0,
                                "project": os.path.join(root_real, "src", "tsconfig.json")}],
                "programs": {os.path.join(root_real, "src", "tsconfig.json"): sorted(held)},
                "unmeasured": [], "calls": 9, "props": 12, "props_searched": 12, "unresolved": {}}
        try:
            code_nav.ts_module_for = lambda path: ("/x/typescript.js", "")
            code_nav.ts_call = lambda req, timeout: fake
            got = scan(repo, base, "HEAD")
            check("paths come back relative, and the type another package names is left out",
                  [(i["kind"], i["path"], i.get("name", i.get("callee"))) for i in got["items"]]
                  == [("discarded", "src/use.ts", "bind"), ("discarded", "src/use.ts", "bind"), ("write-only", "src/use.ts", "organizationName")], got["items"])
            g = gated(repo, base, "HEAD")
            check("gated: one item per file and callee", [(d["key"], d["count"], d["where"]) for d in g] == [("src/use.ts bind", 2, "src/use.ts:14")], g)
            other = os.path.join(root_real, "other", "tsconfig.json")
            fake["programs"][other] = []
            fake["write_only"].append({"file": os.path.join(root_real, "other/reader.ts"), "line": 2, "name": "seen", "owner": "Reader", "writes": 1, "test_reads": 0,
                                       "project": other})
            fake["unresolved"] = {other: 2, os.path.join(root_real, "src", "tsconfig.json"): 0}
            got = scan(repo, base, "HEAD")
            check("a program with an unresolved import has no property judged, the other program keeps its facts",
                  [i["name"] for i in got["items"] if i["kind"] == "write-only"] == ["organizationName"]
                  and got["blind"] == ["other"] and got["unresolved"] == 2 and got["programs"] == 2, got)
            del fake["programs"][other]
            fake["write_only"].pop()
            fake["unresolved"] = {}

            def boom(req: dict, timeout: float) -> dict:
                raise code_nav.Unusable("the TypeScript compiler timed out after 240 s")
            code_nav.ts_call = boom
            check("a compiler that fails is not measured, never an empty report",
                  render(scan(repo, base, "HEAD"), 30)[1] == "TS-SEMANTICS: not measured — the TypeScript compiler timed out after 240 s")
            code_nav.ts_module_for = lambda path: (None, "no typescript with a JavaScript API in a node_modules")
            check("no compiler is not measured", render(scan(repo, base, "HEAD"), 30)[1] == "TS-SEMANTICS: not measured — no typescript with a JavaScript API in a node_modules")
            code_nav.ts_call = lambda req, timeout: fake
            code_nav.ts_module_for = lambda path: ("/x/typescript.js", "")
            outp = os.path.join(tmp, "o.json")
            with contextlib.redirect_stdout(io.StringIO()):
                main(["--root", repo, "--base", base, "--out", outp])
            check("--out writes every finding", len(json.load(open(outp))) == 3)
            put("W-1.md", "---\nid: W-1\n---\n\n# T\n\n## Build log\n\n- first\n")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                main(["--root", repo, "--base", base, "--log", os.path.join(repo, "W-1.md")])
            check("--log appends the summary line", "- TS-SEMANTICS: 3 in 1 files (discarded 2, write-only 1)" in open(os.path.join(repo, "W-1.md"), encoding="utf-8").read()
                  and "build log: 1 line(s) written" in out.getvalue(), out.getvalue())
        finally:
            code_nav.ts_call, code_nav.ts_module_for = real_call, real_module
        put("notes.kt", "fun b() {}\n")
        run("add", "notes.kt")
        run("commit", "-q", "-m", "kt")
        check("a range with no TypeScript says not measured", render(scan(repo, "HEAD~1", "HEAD"), 30)[1]
              == "TS-SEMANTICS: not measured — no file this check reads among the 1 changed non-test files (.kt 1)", render(scan(repo, "HEAD~1", "HEAD"), 30)[1])
        with contextlib.redirect_stderr(io.StringIO()):
            check("an unknown base exits 2", main(["--root", repo, "--base", "nope"]) == 2)

        if os.environ.get(code_nav.TS_ENV, "") not in ("", "off"):
            got = scan(repo, base, "HEAD")
            found = [(i["kind"], i["line"], i.get("callee") or i["name"]) for i in got["items"]]
            check("compiler: the dropped boolean and the dropped result are found, awaited or not",
                  [f for f in found if f[0] == "discarded"] == [("discarded", 14, "bind"), ("discarded", 15, "bind"), ("discarded", 16, "save")], (found, got["why"]))
            check("compiler: a void function, a number and a library call are not outcomes", got["calls"] >= 8 and not any(f[2] in ("note", "count") for f in found), found)
            check("compiler: the property nobody reads is write-only", ("write-only", 5, "organizationName") in found, found)
            check("compiler: a value that leaves for another type or a serialiser counts as read, and a callback's parameter is not judged",
                  not any(f[2] in ("callId", "capability", "body", "trace", "code", "text") for f in found), found)
            check("compiler: a type another package names is left out", not any(f[2] == "final" for f in found), found)
        else:
            print(f"rf_ts_semantics selftest: TypeScript compiler checks skipped (set {code_nav.TS_ENV} to a typescript/lib/typescript.js to run them)")
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root")
    ap.add_argument("--base")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--max", type=int, default=30)
    ap.add_argument("--limit", type=int, default=400, help="properties searched for a reader, at most")
    ap.add_argument("--timeout", type=float, default=240.0, help="seconds the compiler may take")
    ap.add_argument("--field", action="store_true", help="print the TS-SEMANTICS payload block")
    ap.add_argument("--out", metavar="FILE.json", help="write every finding as JSON")
    ap.add_argument("--log", metavar="DOSSIER", help="append the summary line to this dossier's Build log")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.root or not args.base:
        print("rf_ts_semantics: --root and --base are required", file=sys.stderr)
        return 2
    try:
        res = scan(os.path.abspath(args.root), args.base, args.head, args.limit, args.timeout)
    except ValueError as err:
        print(f"rf_ts_semantics: {err}", file=sys.stderr)
        return 2
    lines, summary = render(res, args.max)
    print(field_block(lines, summary) if args.field else "\n".join(lines + [summary]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(res["items"], fh, indent=1)
    if args.log:
        import dossier_edit
        print(dossier_edit.log_or_say(args.log, [summary]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
