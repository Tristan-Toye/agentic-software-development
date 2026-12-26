#!/usr/bin/env python3
"""The checks `proof_run.py verify` runs on a capture bundle as one set, from the visible text the driver saved
beside each screenshot and from the image files. The phase is references/work-on/phase-proofs.md.

    proof_checks.py --selftest

- forbidden text (`proofs.forbid_text`): no capture of any bundle shows it. Blocks; a problem names the entry
  by its number, never its text, which may be the personal data the list keeps out.
- expected text (a flow's `expect` and `forbid`): what the flow's last screen shows and must not show. Blocks;
  an `expect` miss at one viewport of a text another viewport shows warns (hidden by the layout, perhaps).
- same image: blocks on two identical shots of one flow and viewport, and on a flow whose every shot equals its
  before shot, unless the shot's step says `"unchanged": true`. Any other identical pair warns.
- agreement: each `label: value` of a `## Proof scenario` entity, wherever a capture shows the entity and the
  label. Only warns: page text does not say which value belongs to which label.

- settled: no shot carries a `settle` warning of the driver, and no page text shows a busy state ("Loading…")
  unless its shot says `"busy": true`. Blocks.
- duplicate: two shots in a row of one flow and viewport are identical although a click, fill or other changing
  step ran between them. Blocks, on every bundle that records its steps.

A text that was not saved warns. `expect`, `same image` and `agreement` run on `after` and `replay` bundles only (the base shows the
state before the change), and not on a bundle whose manifest has no `flows` (written before these checks).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile

NEAR = 40  # characters after a label within which its value must start
# A state, not a word: "Loading dock" is a name, so the text needs its ellipsis.
BUSY_TEXT = re.compile(r"\b(?:Loading|Searching|Saving|Compiling|Rendering)\b(?: [\w'-]+){0,4} ?(?:…|\.\.\.)", re.I)
RECAPTURE = 'capture again, or mark a shot that is meant to show this with "busy": true'


def squash(text: str) -> str:
    return " ".join(text.split())


def literal(needle: str) -> re.Pattern:
    """`needle` as a whole word or figure, ignoring case (CSS can change the case `innerText` returns):
    `INV-7` is not found in `INV-70`, nor `12` in `12.50`."""
    needle = squash(needle)
    head = r"(?<!\w)(?<!\d[.,])" if needle[:1].isalnum() else ""
    tail = r"(?!\w)(?![.,]\d)" if needle[-1:].isalnum() else ""
    if needle[-1:].isdigit():
        tail = r"(?:[.,]00(?!\d))?" + tail  # `120` is `120.00`
    return re.compile(head + re.escape(needle) + tail, re.I)


def forbidden_pattern(entry: str) -> re.Pattern:
    """A `proofs.forbid_text` entry: `/.../` is a regular expression, anything else a plain string (matched
    anywhere, so a part of a word or an e-mail counts); both ignore case."""
    if len(entry) > 2 and entry.startswith("/") and entry.endswith("/"):
        return re.compile(entry[1:-1], re.I)
    return re.compile(re.escape(squash(entry)), re.I)


def scenario_rows(section: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """The entity table of `## Proof scenario`: [(name, [(label, value)])], the pairs from every later cell."""
    rows = []
    for line in section.split("\n"):
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip().replace("\\|", "|").replace("**", "").replace("`", "")
                 for c in re.split(r"(?<!\\)\|", line.strip("|"))]
        if len(cells) < 2 or cells[0].lower() == "entity" or not cells[0] or set(cells[0]) <= set("-: "):
            continue
        pairs = [(label.strip(), value.strip()) for cell in cells[1:]
                 for label, sep, value in (p.partition(":") for p in cell.split(";"))
                 if sep and label.strip() and value.strip()]
        if pairs:
            rows.append((cells[0], pairs))
    return rows


def snippet(text: str, at: int) -> str:
    return "\"…" + text[max(0, at - 20):at + 60] + "…\""


def shots(bundle: str, manifest: dict) -> list[tuple[dict, str | None]]:
    """Each screenshot with its saved text, None when the bundle holds none."""
    out = []
    for f in manifest.get("files", []):
        if f.get("kind") != "image":
            continue
        path = os.path.join(bundle, f["text"]) if f.get("text") else None
        text = None
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                text = squash(fh.read())
        out.append((f, text))
    return out


def forbidden_problems(captured: list, forbid_text: list[str]) -> tuple[list[str], list[str]]:
    problems, warnings = [], []
    patterns = [forbidden_pattern(e) for e in forbid_text]
    for f, text in captured:
        if not patterns:
            break
        if text is None:
            warnings.append(f"{f['file']}: no saved text, so proofs.forbid_text is not checked on it; look at the image")
            continue
        for n, pattern in enumerate(patterns, 1):
            if pattern.search(text):
                problems.append(f"{f['file']}: shows text that proofs.forbid_text entry {n} forbids")
    return problems, warnings


def expected_problems(captured: list, flows: dict) -> tuple[list[str], list[str]]:
    last = {}
    for f, text in captured:
        last[(f.get("flow"), f.get("viewport"))] = (f, text)
    seen = {(flow, e) for (flow, _), (_, text) in last.items() if text is not None
            for e in (flows.get(flow) or {}).get("expect") or [] if literal(e).search(text)}
    problems, warnings = [], []
    for (flow, _), (f, text) in last.items():
        rules = flows.get(flow) or {}
        expect, forbid = rules.get("expect") or [], rules.get("forbid") or []
        if not (expect or forbid):
            continue
        if text is None:
            warnings.append(f"{f['file']}: no saved text to check `expect` and `forbid`; look at the image")
            continue
        for e in expect:
            if not literal(e).search(text):
                (warnings if (flow, e) in seen else problems).append(
                    f"{f['file']}: the last screen of {flow} does not show the expected `{e}`")
        for e in forbid:
            hit = literal(e).search(text)
            if hit:
                problems.append(f"{f['file']}: the last screen of {flow} shows the forbidden `{e}`: "
                                f"{snippet(text, hit.start())}")
    return problems, warnings


def digest(path: str) -> str | None:
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def settle_problems(captured: list, new_driver: bool) -> list[str]:
    """Shots taken before the page was ready. The text is read only of a bundle the settling driver wrote."""
    problems = []
    for f, text in captured:
        if f.get("settle"):
            problems.append(f"{f['file']}: taken before the page settled ({'; '.join(f['settle'])}); {RECAPTURE}")
        elif new_driver and text and not f.get("busy"):
            hit = BUSY_TEXT.search(text)
            if hit:
                problems.append(f"{f['file']}: the page text shows a busy state {snippet(text, hit.start())}; {RECAPTURE}")
    return problems


def duplicate_problems(bundle: str, captured: list) -> tuple[list[str], set[str]]:
    """Consecutive shots of one flow and viewport that are identical around a step that changes the page. Returns
    the problems and the files they name."""
    problems, named, last = [], set(), {}
    for f, _ in captured:
        key = (f.get("flow"), f.get("viewport"))
        sha = digest(os.path.join(bundle, f["file"]))
        previous = last.get(key)
        last[key] = (f, sha)
        if not (previous and sha and previous[1] == sha and f.get("actions")) or f.get("unchanged"):
            continue
        problems.append(f"{previous[0]['file']} and {f['file']}: duplicate, the same image although "
                        f"{', '.join(f['actions'])} ran between them; wait for the result of the step and capture again, "
                        'or mark the second shot with "unchanged": true')
        named |= {previous[0]["file"], f["file"]}
    return problems, named


def same_image_problems(bundle: str, captured: list, reported: set[str]) -> tuple[list[str], list[str]]:
    groups: dict = {}
    for f, _ in captured:
        sha = digest(os.path.join(bundle, f["file"]))
        if sha:
            groups.setdefault(sha, []).append(f)
    problems, warnings = [], []
    for group in groups.values():
        unmarked = [f for f in group if not f.get("unchanged")]
        if len(unmarked) < 2 or all(f["file"] in reported for f in unmarked):
            continue
        names = " and ".join(f["file"] for f in unmarked)
        if len({(f.get("flow"), f.get("viewport")) for f in unmarked}) < len(unmarked):
            problems.append(f"{names}: the same image; a step changed nothing, or mark the shot that is meant to look "
                            'the same with "unchanged": true')
        else:
            warnings.append(f"{names}: the same image in different flows")
    return problems, warnings


def before_problems(bundle: str, captured: list, before: str) -> tuple[list[str], list[str]]:
    """Identical before and after images. One such shot is normal (the change does not show in that state yet);
    a flow with nothing else proves no change."""
    mpath = os.path.join(before, "manifest.json")
    if not os.path.isfile(mpath):
        return [], []
    with open(mpath, encoding="utf-8") as fh:
        base = json.load(fh)
    old = {(f.get("flow"), f.get("shot"), f.get("viewport")): digest(os.path.join(before, f["file"]))
           for f in base.get("files", []) if f.get("kind") == "image"}
    flows: dict = {}
    for f, _ in captured:
        sha = digest(os.path.join(bundle, f["file"]))
        same = bool(sha) and old.get((f.get("flow"), f.get("shot"), f.get("viewport"))) == sha
        flows.setdefault(f.get("flow"), []).append((f, same))
    problems, warnings = [], []
    for flow, entries in flows.items():
        equal = [f["file"] for f, same in entries if same and not f.get("unchanged")]
        if not equal:
            continue
        if "flows" in base and all(same for _, same in entries):
            problems.append(f"flow {flow}: every screenshot equals its before image ({', '.join(equal)}), so it shows "
                            'no change; fix the flow, or mark the shots with "unchanged": true')
        else:
            warnings.append(f"{', '.join(equal)}: the same image before and after")
    return problems, warnings


def agreement_warnings(captured: list, flows: dict, rows: list) -> list[str]:
    warnings = []
    for name, pairs in rows:
        shown = [(f, t) for f, t in captured if t and literal(name).search(t)]
        for label, value in pairs:
            agree, differ = None, []
            for f, text in shown:
                found = list(literal(label).finditer(text))
                if not found:
                    continue
                pattern = literal(value)
                hit = next((m for m in found
                            if (v := pattern.search(text, m.end())) and v.start() - m.end() <= NEAR), None)
                if hit:
                    agree = agree or (f["file"], snippet(text, hit.start()))
                elif f"{name}: {label}" not in ((flows.get(f.get("flow")) or {}).get("agreement_ok") or []):
                    differ.append((f, snippet(text, found[0].start())))
            other = f"{agree[0]} shows {agree[1]}" if agree else "no capture shows that pair"
            warnings += [f"agreement: {f['file']}: `{name}` should show `{label}: {value}` and reads {seen}; {other}"
                         for f, seen in differ]
    return warnings


def set_problems(bundle: str, manifest: dict, forbid_text: list[str], rows: list,
                 before: str | None = None) -> tuple[list[str], list[str]]:
    captured = shots(bundle, manifest)
    problems, warnings = forbidden_problems(captured, forbid_text)
    problems += settle_problems(captured, "ui" in manifest)
    duplicates, reported = duplicate_problems(bundle, captured)
    problems += duplicates
    if manifest.get("phase") == "before" or "flows" not in manifest:
        return problems, warnings
    flows = manifest["flows"]
    for bad, warn in (expected_problems(captured, flows), same_image_problems(bundle, captured, reported),
                      before_problems(bundle, captured, before) if before else ([], [])):
        problems += bad
        warnings += warn
    if not rows:
        warnings.append("no scenario: `## Proof scenario` has no readable entity table, so agreement is not checked")
    return problems, warnings + agreement_warnings(captured, flows, rows)


def selftest() -> int:
    bad: list[str] = []

    def check(name: str, ok: bool, detail="") -> None:
        if not ok:
            bad.append(f"{name} — {detail}")

    rows = scenario_rows("Data: demo\n| Entity | What every screen that shows it must show |\n|---|---|\n"
                         "| INV-7 | Total: €120; Status: Paid |\n\nJourneys:\n- J1 a: b → c\n")
    check("scenario: the entity table is read, its header and rule are not",
          rows == [("INV-7", [("Total", "€120"), ("Status", "Paid")])], rows)
    with tempfile.TemporaryDirectory() as td:
        def bundle(*entries, phase="after", flows=None):
            files = []
            for i, (flow, text, image, extra) in enumerate(entries):
                stem = f"{flow}-s{i}-desktop"
                with open(os.path.join(td, stem + ".png"), "wb") as fh:
                    fh.write(image)
                if text is not None:
                    with open(os.path.join(td, stem + ".txt"), "w", encoding="utf-8") as fh:
                        fh.write(text)
                files.append({"kind": "image", "file": stem + ".png", "text": stem + ".txt" if text is not None else None,
                              "flow": flow, "viewport": "desktop", **extra})
            return {"phase": phase, "files": files, "flows": flows or {}}

        def run(m, forbid=(), table=()):
            return set_problems(td, m, list(forbid), list(table))

        m = bundle(("a", "Signed in as Jo@Example.test", b"1", {}))
        p = run(m, ["jo@example.test"])[0]
        check("forbid_text: a plain string is found ignoring case, and the message does not repeat it",
              len(p) == 1 and "a-s0-desktop.png" in p[0] and "entry 1" in p[0] and "example" not in p[0].lower(), p)
        check("forbid_text: a /regex/ matches", len(run(m, ["nobody", r"/\w+@example\.test/"])[0]) == 1)
        check("forbid_text: also checked on the base", len(run({**m, "phase": "before"}, ["jo@"])[0]) == 1)
        p, w = run(bundle(("a", None, b"1", {})), ["x"])
        check("forbid_text: a capture without text warns", p == [] and "no saved text" in "".join(w), (p, w))

        flows = {"a": {"expect": ["Saved"], "forbid": ["Failed"]}}
        ok = bundle(("a", "Failed", b"1", {}), ("a", "SAVED", b"2", {}), flows=flows)
        check("expect: only the last screen counts, ignoring case", run(ok)[0] == [], run(ok)[0])
        p = run(bundle(("a", "Saved", b"1", {}), ("a", "Failed", b"2", {}), flows=flows))[0]
        check("expect and forbid: each miss names the capture and the string",
              len(p) == 2 and all("a-s1-desktop.png" in x for x in p) and "`Saved`" in p[0] and "`Failed`" in p[1], p)
        check("expect: not checked on the base",
              run(bundle(("a", "old", b"1", {}), phase="before", flows=flows))[0] == [])
        check("expect: a figure is matched whole",
              len(run(bundle(("a", "120.50", b"1", {}), flows={"a": {"expect": ["120"]}}))[0]) == 1)

        p = run(bundle(("a", "x", b"same", {}), ("a", "x", b"same", {})))[0]
        check("same image: two shots of one flow are both named", len(p) == 1 and "a-s0" in p[0] and "a-s1" in p[0], p)
        p, w = run(bundle(("a", "x", b"same", {}), ("b", "x", b"same", {})))
        check("same image: across flows it only warns", p == [] and "different flows" in "".join(w), (p, w))
        check("same image: a shot marked unchanged is accepted",
              run(bundle(("a", "x", b"same", {}), ("a", "x", b"same", {"unchanged": True})))[0] == [])

        p, w = run(bundle(("a", "Total", b"1", {"viewport": "desktop"}), ("a", "x", b"2", {"viewport": "mobile"}),
                          flows={"a": {"expect": ["Total"]}}))
        check("expect: a text that only another viewport shows warns", p == [] and any("`Total`" in x for x in w), (p, w))
        old = bundle(("a", "x", b"same", {}), ("a", "x", b"same", {}))
        del old["flows"]
        check("a bundle without `flows` gets none of the new checks", run(old, table=rows) == ([], []), run(old, table=rows))
        check("no scenario: one note", len(run(bundle(("a", "x", b"1", {})))[1]) == 1)

        base = os.path.join(td, "before")
        os.makedirs(base)

        def against(after_images, base_images, flows_key=True, extra=None):
            m = bundle(*[("a", "x", img, extra or {}) for img in after_images])
            entries = []
            for i, (f, img) in enumerate(zip(m["files"], base_images)):
                f["shot"] = str(i)
                with open(os.path.join(base, f["file"]), "wb") as fh:
                    fh.write(img)
                entries.append(dict(f))
            with open(os.path.join(base, "manifest.json"), "w", encoding="utf-8") as fh:
                json.dump({"files": entries, **({"flows": {}} if flows_key else {})}, fh)
            return set_problems(td, m, [], [], before=base)

        p = against([b"1", b"2"], [b"1", b"2"])[0]
        check("before: a flow that equals its base in every shot is a problem", len(p) == 1 and "flow a" in p[0], p)
        p, w = against([b"1", b"2"], [b"1", b"9"])
        check("before: one equal shot warns", p == [] and "before and after" in "".join(w), (p, w))
        check("before: marked shots pass", against([b"1"], [b"1"], extra={"unchanged": True})[0] == [])
        check("before: a base written by the old version only warns", against([b"1"], [b"1"], flows_key=False)[0] == [])

        p = run(bundle(("a", "x", b"1", {"settle": ["busy text \"Loading…\""]}), phase="before"))[0]
        check("settle: a warning of the driver fails the bundle, the base too",
              len(p) == 1 and "a-s0-desktop.png" in p[0] and "Loading…" in p[0] and "capture again" in p[0], p)

        def busy(text, **extra):
            return run({**bundle(("a", text, b"1", extra)), "ui": {}})[0]

        check("busy text: a state in the page text fails",
              all(len(busy(t)) == 1 for t in ("Orders Loading…", "Loading sourcing... Filter", "Saving…")))
        check("busy text: a word without an ellipsis, and a shot marked busy, pass",
              busy("Loading dock 3") == [] and busy("Savings…") == [] and busy("Saving…", busy=True) == [])
        check("busy text: not read on a bundle of the old driver", run(bundle(("a", "Loading…", b"1", {})))[0] == [])

        click = {"actions": ["click"]}
        p = run(bundle(("a", "x", b"same", {}), ("a", "x", b"same", click), phase="before"))[0]
        check("duplicate: equal shots around a click fail, the base too",
              len(p) == 1 and "duplicate" in p[0] and "click ran between" in p[0], p)
        p = run(bundle(("a", "x", b"same", {}), ("a", "x", b"same", click)))[0]
        check("duplicate: reported once, not again as the same image", len(p) == 1 and "duplicate" in p[0], p)
        check("duplicate: no step between, a marked shot, another image or another flow passes on the base",
              all(run(bundle(*e, phase="before"))[0] == [] for e in (
                  [("a", "x", b"same", {}), ("a", "x", b"same", {"actions": []})],
                  [("a", "x", b"same", {}), ("a", "x", b"same", {**click, "unchanged": True})],
                  [("a", "x", b"1", {}), ("a", "x", b"2", click)],
                  [("a", "x", b"same", {}), ("b", "x", b"same", click)])))

        good = "Invoice INV-7 Total €120 Status Paid"
        check("agreement: matching figures pass",
              run(bundle(("a", good, b"1", {})), table=rows)[0] == [])
        check("agreement: a capture without the entity or the label is not judged",
              run(bundle(("a", "INV-70 Total €5", b"1", {}), ("b", "INV-7 Sent", b"2", {})), table=rows)[0] == [])
        p, w = run(bundle(("a", good, b"1", {}), ("b", "INV-7 Total €1200 Status Paid", b"2", {})), table=rows)
        check("agreement: a differing figure warns, naming the capture with both snippets",
              p == [] and len(w) == 1 and w[0].startswith("agreement: b-s1") and "€1200" in w[0]
              and "a-s0-desktop.png shows" in w[0], (p, w))
        m = bundle(("b", "INV-7 Total Status €120 Paid and more", b"1", {}), ("b", "INV-7 Total " + "x " * 30 + "€120", b"2", {}))
        w = run(m, table=rows)[1]
        check("agreement: the value must start near its label", len(w) == 1 and "b-s1" in w[0].split(";")[0], w)
        m["flows"] = {"b": {"agreement_ok": ["INV-7: Total"]}}
        check("agreement: an accepted miss is not listed", run(m, table=rows) == ([], []), run(m, table=rows))
        check("scenario: pairs in separate columns are read",
              scenario_rows("| INV-7 | Total: 1 | Status: Paid |") == [("INV-7", [("Total", "1"), ("Status", "Paid")])])
        check("expect: a zero fraction is the same figure",
              run(bundle(("a", "€120.00", b"1", {}), flows={"a": {"expect": ["€120"]}}))[0] == [])
    for b in bad:
        print(f"FAIL  {b}")
    print("selftest: " + ("FAIL" if bad else "ok"))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(selftest())
    print(__doc__, file=sys.stderr)
    sys.exit(2)
