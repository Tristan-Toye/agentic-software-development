#!/usr/bin/env python3
"""The contract surface of a dossier: the files and the symbols its `## Contract` names that still carry a doc comment.

    contract_surface.py --root R [--dossier ID] [--declared]
        JSON {"dossier": ID|null, "source": how the dossier was found, "files": [...], "symbols": [{"file", "name"}]}
    contract_surface.py on --path F [--symbol S] [--dossier ID]
        JSON {"on": bool, "dossier": ID|null, "file": the path relative to its checkout}
    contract_surface.py --selftest

Importable: `surface(root, dossier=None, declared=False) -> dict`, `on_surface(path, symbol=None) -> dict`,
`current_dossier(root) -> (ID|None, source)`.

What is on the surface. Each `### <path>` code block under the dossier's `## Contract`, and each fenced block
whose first line is `// <path>` (or `# <path>`), names one file and its members (code_nav's parsers read the block: Rust, Python, C#, TypeScript and JavaScript). A member is on the surface
when the file in the checkout `R` has that member with a doc comment above it (rustdoc, docstring, XML doc, JSDoc). A
file is on the surface when at least one of its members is. So the surface follows the build: empty before Phase 2
writes the stubs, the contract members while the docs are in the files, and empty again once a repository with
`contract_docs: strip_before_push` has removed the docs. `--declared` skips the file check and prints what the
dossier declares. Paths are relative to the checkout root, as in the dossier.

Which dossier, first hit wins (the same in a runner session and a manual one):
  1. `--dossier ID`;
  2. `ASD_DOSSIER` — an ID, set by hand for a manual session that the rules below cannot place;
  3. `ASD_RUN_KEY` — the runner's `<repo>.<ID>` (run_dossier.py sets it in every stage);
  4. the build worktree: the one ID its staged payloads name, else the one ID in its branch name that has a dossier
     file (driver_common.derive_dossier, the same rule the phase drivers use).
None of them: no dossier, an empty surface. The dossier file is read from the checkout `R` first (the worktree copy is
the live one during a build), then from the main checkout.

The nav tools (`nav.contract: surface`) and the read guard (`nav.enforce: surface`) ask this script; the repository
profile (references/formats/repo-profile.md) chooses whether they do. Python 3 standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import code_nav as nav  # noqa: E402
import driver_common as dc  # noqa: E402
import dossier_edit as de  # noqa: E402

SOURCE_EXTS = (".rs", ".py", ".cs") + nav.TS_EXTS


def _run_key_id(key: str) -> str | None:
    key = re.sub(r"\.(?:plan|resolve)-[^.]+$", "", key.strip())
    tail = key.rpartition(".")[2]
    return tail if dc.ID_IN_TEXT.fullmatch(tail) else None


def current_dossier(root: str) -> tuple[str | None, str]:
    """(ID, how it was found) of the dossier the session at `root` builds, or (None, why none)."""
    env = os.environ.get("ASD_DOSSIER", "").strip()
    if env:
        return env, "ASD_DOSSIER"
    key = os.environ.get("ASD_RUN_KEY", "").strip()
    if key and _run_key_id(key):
        return _run_key_id(key), "ASD_RUN_KEY"
    wt = dc.toplevel(root)
    if wt:
        found = dc.derive_dossier(dc.main_checkout(wt), wt)
        if found:
            return found, "the worktree's staged payloads or branch name"
    return None, "no dossier: none given, no ASD_DOSSIER or ASD_RUN_KEY, none derivable from the checkout"


def _members(path: str, text: str) -> list[str]:
    """Qualified names of every item a contract block declares (members of a type included)."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".rs":
            items = nav.RustParser(text).parse(0, len(text), "")
        elif ext == ".cs":
            items = nav.CSharpParser(text).parse(0, len(text), "")
        elif ext == ".py":
            text = "\n".join(ln.replace("…", "pass") if ln.strip() == "…" else ln for ln in text.split("\n"))
            items = nav.parse_python(text)
        elif ext in nav.TS_EXTS:
            items = nav.TsParser(text).parse(0, len(text), "")
        else:
            return []
    except (nav.Unusable, SyntaxError):
        return []
    return [it.qname for it, _ in nav.flatten(items) if it.kind not in ("impl", "re-export")]


def declared(dossier_file: str) -> list[tuple[str, list[str]]]:
    """(path, [member]) of each contract block of a dossier file."""
    lines = open(dossier_file, encoding="utf-8").read().split("\n")
    try:
        blocks = de.contract_blocks(lines, skipped=[])  # a data subsection with no code block is skipped (#837)
    except de.Refused:
        return []
    out = []
    for path, a, b in blocks:
        if os.path.splitext(path)[1].lower() in SOURCE_EXTS:
            out.append((path, _members(path, "\n".join(lines[a:b]))))
    return out


def _documented(file: str, names: list[str]) -> list[str]:
    try:
        _, _, items = nav.load(file)
    except (nav.Unusable, OSError):
        return []
    flat = nav.flatten(items)
    keep = []
    for name in names:
        cands = [it for it, _ in flat if it.qname == name or name in it.aliases]
        if any(it.docs for it in cands):
            keep.append(name)
    return keep


def surface(root: str, dossier: str | None = None, declared_only: bool = False) -> dict:
    root = os.path.abspath(root)
    source = "--dossier"
    if not dossier:
        dossier, source = current_dossier(root)
    out = {"dossier": dossier, "source": source, "files": [], "symbols": []}
    if not dossier:
        return out
    top = dc.toplevel(root) or root
    if os.path.isfile(dossier):   # a dossier file path is as good as its ID
        dfile = os.path.abspath(dossier)
    else:
        try:
            dfile = dc.resolve_dossier(top, dossier, required=False, also=(dc.main_checkout(top),))
        except dc.Surprise as exc:
            out["source"] += f"; {exc}"
            return out
    if not dfile:
        out["source"] += f"; no dossier file for {dossier}"
        return out
    files: list[str] = []
    for path, names in declared(dfile):
        keep = names if declared_only else _documented(os.path.join(top, path), names)
        for name in keep:
            out["symbols"].append({"file": path, "name": name})
        if keep and path not in files:
            files.append(path)
    out["files"] = files
    return out


def on_surface(path: str, symbol: str | None = None, dossier: str | None = None) -> dict:
    """Whether `path` (and `symbol` in it, when given: a qualified name, `::` or `.`, or a bare name) is on the
    contract surface of the dossier its checkout builds."""
    absf = os.path.abspath(path)
    top = dc.toplevel(os.path.dirname(absf)) or os.path.dirname(absf)
    rel = os.path.relpath(absf, top)
    s = surface(top, dossier)
    names = [x["name"] for x in s["symbols"] if x["file"] == rel]
    on = rel in s["files"]
    if on and symbol:
        want = symbol.split("(")[0].replace("::", ".")
        on = any(n.replace("::", ".") == want or n.replace("::", ".").endswith("." + want) for n in names)
    return {"on": on, "dossier": s["dossier"], "file": rel}


# ---------------------------------------------------------------- selftest

DOSSIER = """# W-77: demo

## Contract

### New: `src/calc.ts`

```ts
/** A running total. */
export class Calc {
  /** Adds n. */
  plus(n: number): this { … }
}

/** Doubles. */
export const double = (n: number): number => …
```

### `src/lib.rs`

```rust
/// Parses it.
pub fn parse(s: &str) -> u8 { … }
```

### `schema.sql`

```sql
create table t (id int);
```

## Build log
"""

CALC_TS = """/** A running total. */
export class Calc {
  /** Adds n. */
  plus(n: number): this {
    return this
  }
  private other(): void {}
}

/** Doubles. */
export const double = (n: number): number => n * 2

export function helper(): void {}
"""

CALC_STRIPPED = """export class Calc {
  plus(n: number): this {
    return this
  }
}

export const double = (n: number): number => n * 2
"""


def selftest() -> int:
    fails: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        if not ok:
            fails.append(f"{name} {detail}")

    saved = {k: os.environ.pop(k, None) for k in ("ASD_DOSSIER", "ASD_RUN_KEY")}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}

            def git(*a: str, cwd: str = tmp) -> None:
                subprocess.run(["git", "-C", cwd, *a], check=True, capture_output=True, env=env)

            git("init", "-q", "-b", "main")
            os.makedirs(os.path.join(tmp, ".discovery", "dossiers"))
            with open(os.path.join(tmp, ".discovery", "dossiers", "W-77-demo.md"), "w") as fh:
                fh.write(DOSSIER)
            os.makedirs(os.path.join(tmp, "src"))
            with open(os.path.join(tmp, "src", "lib.rs"), "w") as fh:
                fh.write("pub fn parse(s: &str) -> u8 { 0 }\n")
            git("add", "-A")
            git("commit", "-qm", "init")

            s = surface(tmp)
            check("no dossier on main: empty surface", s["dossier"] is None and s["files"] == [], s)
            s = surface(tmp, "W-77", declared_only=True)
            check("declared: every source block, members included, sql left out",
                  s["files"] == ["src/calc.ts", "src/lib.rs"]
                  and {"file": "src/calc.ts", "name": "Calc.plus"} in s["symbols"]
                  and {"file": "src/calc.ts", "name": "double"} in s["symbols"]
                  and {"file": "src/lib.rs", "name": "parse"} in s["symbols"], s)
            s = surface(tmp, "W-77")
            check("before the stubs: no file carries the docs, empty surface", s["files"] == [] and s["symbols"] == [], s)

            # #876: blocks that name their file in a `// <path>` first line give the same surface
            alt = DOSSIER.replace("### New: `src/calc.ts`\n\n```ts\n", "```ts\n// src/calc.ts\n").replace(
                "### `src/lib.rs`\n\n```rust\n", "```rust\n// src/lib.rs\n").replace(
                "### `schema.sql`\n\n```sql\n", "```sql\n-- schema.sql\n")
            with open(os.path.join(tmp, ".discovery", "dossiers", "W-78-alt.md"), "w") as fh:
                fh.write(alt.replace("W-77", "W-78"))
            a78 = surface(tmp, "W-78", declared_only=True)
            check("// <path> blocks: the same declared surface as ### <path>",
                  (a78["files"] == ["src/calc.ts", "src/lib.rs"] and sorted(map(str, a78["symbols"])) == sorted(map(str, surface(tmp, "W-77", declared_only=True)["symbols"]))), a78)
            os.remove(os.path.join(tmp, ".discovery", "dossiers", "W-78-alt.md"))
            wt = os.path.join(tmp, "wt")
            git("worktree", "add", "-q", "-b", "feat/W-77-demo", wt)
            with open(os.path.join(wt, "src", "calc.ts"), "w") as fh:
                fh.write(CALC_TS)
            s = surface(wt)
            check("the branch names the dossier", s["dossier"] == "W-77", s)
            check("during the build: the documented contract members", s["files"] == ["src/calc.ts"]
                  and sorted(x["name"] for x in s["symbols"]) == ["Calc", "Calc.plus", "double"], s)
            calc = os.path.join(wt, "src", "calc.ts")
            check("on: a contract member", on_surface(calc, "Calc.plus")["on"] is True)
            check("on: the file", on_surface(calc)["on"] is True)
            check("off: a member the contract does not name", on_surface(calc, "Calc.other")["on"] is False)
            check("off: a function the contract does not name", on_surface(calc, "helper")["on"] is False)
            check("off: a file with no documented contract member", on_surface(os.path.join(wt, "src", "lib.rs"))["on"] is False)
            os.environ["ASD_RUN_KEY"] = "myrepo.W-12"
            check("ASD_RUN_KEY wins over the branch", current_dossier(wt) == ("W-12", "ASD_RUN_KEY"))
            os.environ["ASD_DOSSIER"] = "W-77"
            check("ASD_DOSSIER wins over ASD_RUN_KEY", current_dossier(wt) == ("W-77", "ASD_DOSSIER"))
            os.environ.pop("ASD_DOSSIER")
            os.environ.pop("ASD_RUN_KEY")
            check("a plan run key names its source dossier", _run_key_id("my.repo.W-12.plan-D-3") == "W-12")
            with open(calc, "w") as fh:
                fh.write(CALC_STRIPPED)
            s = surface(wt)
            check("docs stripped: the surface is empty", s["files"] == [] and s["symbols"] == [], s)
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "--root", wt, "--declared"],
                               capture_output=True, text=True)
            check("CLI prints JSON", r.returncode == 0 and json.loads(r.stdout)["dossier"] == "W-77", r.stdout + r.stderr)
            r = subprocess.run([sys.executable, os.path.abspath(__file__), "on", "--path", calc, "--symbol", "Calc.plus"],
                               capture_output=True, text=True)
            check("CLI on", r.returncode == 0 and json.loads(r.stdout)["on"] is False, r.stdout + r.stderr)
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
    for f in fails:
        print(f"FAIL  {f}")
    print("selftest: " + ("FAIL" if fails else "ok"))
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", nargs="?", choices=("on",))
    ap.add_argument("--root", default=".")
    ap.add_argument("--dossier")
    ap.add_argument("--declared", action="store_true", help="what the dossier declares, without the file check")
    ap.add_argument("--path", help="on: the file to check")
    ap.add_argument("--symbol", help="on: the member in it")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.action == "on":
        if not a.path:
            ap.error("on needs --path")
        print(json.dumps(on_surface(a.path, a.symbol, a.dossier)))
        return 0
    print(json.dumps(surface(a.root, a.dossier, a.declared), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
