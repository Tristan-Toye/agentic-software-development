#!/usr/bin/env python3
"""The tools of the owner agent (`/owner`, primary-agents/owner.md): one session that owns some dossiers or a track.

Usage:
    owner_tools.py mode [priority|normal] [--track T] [--root R]      show or set the mode
    owner_tools.py track [--add IDS] [--remove IDS] [--batch B] [--handoff FILE] [--track T]
    owner_tools.py status [--track T]          mode, dossiers, runs, open questions, priority marks
    owner_tools.py answer QID [--option K] [--text T|-] [--why W] [--build-log FILE|none] [--user-approved]
    owner_tools.py block [ID TOOL_USE_ID --action once|deny|always [--rule R] [--user-approved]] [--track T]
    owner_tools.py watch [--once] [--guard] [--resume] [--interval S] [--track T]
    owner_tools.py send ID (--text T | --rulings FILE) [--interval S] [--max-wait S] [--chat-timeout S]
    owner_tools.py mark on|off [--track T]     run scheduling priority (run_dossier.py priority), not the mode
    owner_tools.py --selftest

IDS is `W-1,W-2`, a range `W-61..W-70`, or a `seed-<slug>`. The repository is --root, or the current one.

Two different things are called priority. The MODE (`priority owner` or `owner`) is how the owner agent behaves; only
`mode` changes it. The priority MARK of a dossier (`<key>.priority.json`) is run scheduling: its runs skip the queue and
the slot cap; only `mark` and `run_dossier.py priority` change it. Neither command changes the other.

State: `$ASD_AGENTIC_DIR` or `~/.agentic`, `owner/<repo>[.<track>].json` (mode, dossiers, batch, hand-off, marks) and
`.watch.json` beside it (what the watcher already reported; its mtime is the watcher's heartbeat).

`watch` prints one line per change, prefixed with the mode: `QUESTION <id>` (open question; every open one at start),
`REPLY <id>` (the run answered a follow-up), `RUN <key> <old> -> <state>` (done, failed, stopped or parked),
`CHAT <key> answered|failed` (a message to a finished run got its end), `BLOCKED <key> <tool_use_id> <tool>: <target>`
(a call auto mode refused in the run's current stage process, not ruled on yet). It reads the mode each poll, so a mode switch
needs no restart. `--guard` runs the watcher as a child and restarts it when it exits or its heartbeat goes stale; the
only process it kills is that child. `--resume` keeps what was reported before. `--once` polls one time.

`block` lists those open refusals, or rules on one through the dashboard's Blocked card (`once`, `deny`, or `always`
with --user-approved, since a standing rule is the user's): the ruling answers the run's newest open question with the
exact command named, which is what lets the classifier pass the retry. A free-text "allow" through `answer` does not
name the command and is refused again.

`send` passes `run_dossier.py chat` a long ASD_CHAT_TIMEOUT (default 21600 s; the runner's 1800 s kills a fix round)
and tries again while the run's session is still answering the last message.

Exit codes: 0 ok, 1 refused or failed, 2 unusable input, 3 `send` gave up waiting.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ask_owner  # noqa: E402
import dossier_edit  # noqa: E402
import run_dossier  # noqa: E402

RUNNER = os.path.join(HERE, "run_dossier.py")
CHAT_TIMEOUT_S = 21600
INTERVAL_S = {"priority": 15.0, "owner": 60.0}
LABEL = {"priority": "priority owner", "owner": "owner"}
MODE_WORDS = {"priority": "priority", "priority-owner": "priority", "normal": "owner", "owner": "owner"}
REPORTED_STATES = ("done", "failed", "stopped", "parked")
STALE_S = 300.0
ID_RE = re.compile(r"(?:[A-Z][A-Z0-9]*-\d+|seed-[a-z0-9][a-z0-9-]*)")
RANGE_RE = re.compile(r"([A-Z][A-Z0-9]*)-(\d+)\.\.(?:\1-)?(\d+)")


class Refused(Exception):
    """A command that cannot run; `code` is the exit code."""

    def __init__(self, why: str, code: int = 2) -> None:
        super().__init__(why)
        self.code = code


# ---------------------------------------------------------------- state


def owner_dir() -> str:
    d = os.path.join(os.environ.get("ASD_AGENTIC_DIR") or os.path.expanduser("~/.agentic"), "owner")
    os.makedirs(d, exist_ok=True)
    return d


class Track:
    """One owner's state: the repository, and the track when one repository has several owners."""

    def __init__(self, root: str | None, name: str | None) -> None:
        root = root or run_dossier.repo_of(os.getcwd())
        if not root:
            raise Refused("not inside a git repository; pass --root")
        if name and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
            raise Refused(f"bad track name {name!r}: lowercase words joined by dashes")
        self.root = os.path.abspath(root)
        self.repo = run_dossier.main_repo_name(self.root)
        self.name = name or ""
        base = os.path.join(owner_dir(), self.repo + (f".{name}" if name else ""))
        self.path = base + ".json"
        self.watch_path = base + ".watch.json"

    def load(self) -> dict:
        d = run_dossier.read_json(self.path, {}) or {}
        return {"mode": "owner", "since": "", "dossiers": [], "batch": "", "handoff": "", "marked": [], **d}

    def save(self, state: dict) -> None:
        run_dossier.write_json(self.path, state)

    def dossiers(self, state: dict | None = None) -> set[str]:
        """The listed ids, plus every dossier whose `batch:` or `parent:` is the track's batch (read each time, so a
        dossier planned later joins)."""
        state = state or self.load()
        ids = set(state["dossiers"])
        if state["batch"]:
            want = re.compile(rf"^(?:batch|parent):\s*{re.escape(state['batch'])}\s*$", re.M)
            for path in glob.glob(os.path.join(self.root, ".discovery", "dossiers", "*.md")):
                m = re.match(r"([A-Z][A-Z0-9]*-\d+)", os.path.basename(path))
                try:
                    with open(path, encoding="utf-8", errors="replace") as fh:
                        head = fh.read(4000)
                except OSError:
                    continue
                if m and want.search(head.split("\n---", 1)[0]):
                    ids.add(m.group(1))
        return ids

    def owned(self, state: dict | None = None) -> set[str]:
        ids = self.dossiers(state)
        if not ids:
            raise Refused("this owner has no dossiers yet: `owner_tools.py track --add W-1,W-2` or `--batch NAME`")
        return ids

    def line(self, state: dict) -> str:
        return f"[{LABEL[state['mode']]}] {self.repo}" + (f" track {self.name}" if self.name else "")


def parse_ids(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,\s]+", text or ""):
        if not part:
            continue
        m = RANGE_RE.fullmatch(part)
        if m:
            prefix, lo, hi = m.group(1), m.group(2), int(m.group(3))
            if not int(lo) <= hi <= int(lo) + 500:
                raise Refused(f"bad range {part!r}")
            out += [f"{prefix}-{n:0{len(lo)}d}" for n in range(int(lo), hi + 1)]
        elif ID_RE.fullmatch(part):
            out.append(part)
        else:
            raise Refused(f"bad dossier id {part!r}")
    return out


# ---------------------------------------------------------------- reading runs and questions


def id_of_key(repo: str, key: str) -> str:
    return key[len(repo) + 1:].split(".")[0] if key.startswith(repo + ".") else ""


def runs_of(track: Track, ids: set[str]) -> dict[str, str]:
    """{run key: state} of the owned dossiers; a working state with a dead runner reads `stopped`."""
    out = {}
    d = run_dossier.runs_dir()
    for name in sorted(os.listdir(d)):
        if not name.endswith(".runner.json"):
            continue
        key = name[: -len(".runner.json")]
        if id_of_key(track.repo, key) not in ids:
            continue
        st = run_dossier.read_json(os.path.join(d, name), {}) or {}
        state = st.get("state") or "?"
        if state in run_dossier.LIVE_STATES and not run_dossier.alive(st.get("pid")):
            state = "stopped"
        out[key] = state
    return out


def chats_of(track: Track, ids: set[str]) -> dict[str, str]:
    """{run key: thinking|idle|failed} of the messages sent to finished runs."""
    out = {}
    d = run_dossier.runs_dir()
    for name in sorted(os.listdir(d)):
        if not name.endswith(".chat.json"):
            continue
        key = name[: -len(".chat.json")]
        if id_of_key(track.repo, key) not in ids:
            continue
        ch = run_dossier.read_json(os.path.join(d, name), {}) or {}
        state = ch.get("state") or ""
        if state == "thinking" and ch.get("pid") and not run_dossier.alive(ch.get("pid")):
            state = "failed"
        out[key] = state
    return out


def question_lines(path: str) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                try:
                    out.append(json.loads(raw))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def open_questions(track: Track, ids: set[str]) -> dict[str, list[dict]]:
    out = {}
    for path in sorted(glob.glob(os.path.join(ask_owner.store_dir(), glob.escape(track.repo) + ".*.jsonl"))):
        lines = question_lines(path)
        if not lines or lines[0].get("kind") != "question" or ask_owner.final_answer(lines) is not None:
            continue
        first = lines[0]
        if first.get("dossier") in ids or id_of_key(track.repo, str(first.get("run") or "")) in ids:
            out[os.path.basename(path)[: -len(".jsonl")]] = lines
    return out


def short(text: str, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + " [cut]"


# ---------------------------------------------------------------- mode, track, status, mark


def cmd_mode(a: argparse.Namespace) -> int:
    track = Track(a.root, a.track)
    state = track.load()
    if a.mode:
        mode = MODE_WORDS.get(a.mode.strip().lower().replace(" ", "-"))
        if not mode:
            raise Refused(f"unknown mode {a.mode!r}: priority or normal")
        if mode != state["mode"] or not state["since"]:
            state.update(mode=mode, since=run_dossier.now())
            track.save(state)
    ids = sorted(track.dossiers(state))
    print(track.line(state) + (f" since {state['since']}" if state["since"] else "") + ": " + (", ".join(ids) or "no dossiers yet"))
    return 0


def cmd_track(a: argparse.Namespace) -> int:
    track = Track(a.root, a.track)
    state = track.load()
    add, remove = parse_ids(a.add), parse_ids(a.remove)
    state["dossiers"] = sorted((set(state["dossiers"]) | set(add)) - set(remove))
    if a.batch is not None:
        state["batch"] = a.batch.strip()
    if a.handoff is not None:
        state["handoff"] = a.handoff.strip()
    track.save(state)
    print(track.line(state) + ": " + (", ".join(sorted(track.dossiers(state))) or "no dossiers yet")
          + (f"; batch {state['batch']}" if state["batch"] else "") + (f"; hand-off {state['handoff']}" if state["handoff"] else ""))
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    track = Track(a.root, a.track)
    state = track.load()
    ids = track.owned(state)
    print(track.line(state) + f": {len(ids)} dossiers" + (f"; hand-off {state['handoff']}" if state["handoff"] else "; no hand-off file set"))
    runs = runs_of(track, ids)
    chats = chats_of(track, ids)
    for key, st in runs.items():
        print(f"RUN {key} {st}" + (" (answering a message)" if chats.get(key) == "thinking" else ""))
    for qid, lines in open_questions(track, ids).items():
        print(f"QUESTION {qid}: {short(lines[0].get('text', ''))}")
    for dossier in sorted(ids):
        mark = run_dossier.priority_of(f"{track.repo}.{dossier}")
        if mark:
            print(f"MARKED {dossier}: run scheduling priority since {mark.get('since')}"
                  + ("" if dossier in state["marked"] else " (not set by this owner)"))
    return 0


def set_mark(track: Track, dossier: str, on: bool) -> bool:
    cmd = [sys.executable, RUNNER, "priority", dossier, "--root", track.root]
    cmd += ["--on", "--reason", "owner agent" + (f", track {track.name}" if track.name else "")] if on else ["--off"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    print((p.stdout or p.stderr).strip())
    return p.returncode == 0


def cmd_mark(a: argparse.Namespace) -> int:
    """`on` marks the owned dossiers that have no mark; `off` clears only the marks this owner set."""
    track = Track(a.root, a.track)
    state = track.load()
    marked = set(state["marked"])
    bad = 0
    if a.switch == "on":
        for dossier in sorted(track.owned(state)):
            if run_dossier.priority_of(f"{track.repo}.{dossier}"):
                continue
            if set_mark(track, dossier, True):
                marked.add(dossier)
            else:
                bad += 1
    else:
        for dossier in sorted(marked):
            if set_mark(track, dossier, False):
                marked.discard(dossier)
            else:
                bad += 1
    state["marked"] = sorted(marked)
    track.save(state)
    print(f"marked by this owner: {', '.join(state['marked']) or 'none'} (the mode stays {LABEL[state['mode']]})")
    return 1 if bad else 0


# ---------------------------------------------------------------- answer


def api_base() -> str:
    return f"http://127.0.0.1:{os.environ.get('ASD_QUESTIONS_PORT') or 7317}"


def dossier_file(roots: list[str], dossier: str) -> str:
    if not ID_RE.fullmatch(dossier or ""):
        return ""
    for root in roots:
        hits = sorted(glob.glob(os.path.join(glob.escape(root), ".discovery", "dossiers", f"{dossier}-*.md")))
        if hits:
            return hits[0]
    return ""


def cmd_answer(a: argparse.Namespace) -> int:
    lines = ask_owner.read_lines(a.id)
    q = lines[0] if lines else {}
    text = (sys.stdin.read() if a.text == "-" else a.text or "").strip()
    if not a.option and not text:
        raise Refused("give --option, --text, or both")
    if q.get("topic") == "visual-review" and not a.user_approved:
        raise Refused(f"{a.id} is a visual review: an answer approves the design. Ask the user, then pass --user-approved", 1)
    body = {"kind": "answer", **({"option": a.option} if a.option else {}), **({"text": text} if text else {})}
    req = urllib.request.Request(f"{api_base()}/api/questions/{urllib.parse.quote(a.id)}/messages",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise Refused(f"{a.id}: the dashboard refused the answer ({e.code}): {e.read()[:200].decode(errors='replace')}", 1)
    except (urllib.error.URLError, OSError) as e:
        raise Refused(f"{a.id}: the dashboard at {api_base()} does not answer ({e}); nothing was sent", 1)
    print(f"answered {a.id}" + (f" with option {a.option}" if a.option else ""))
    if a.build_log == "none":
        return 0
    roots = [str(q.get("root") or "")] + ([a.root] if a.root else [])
    path = a.build_log or dossier_file([r for r in roots if r], str(q.get("dossier") or ""))
    if not path:
        print(f"build log: no dossier file for {q.get('dossier')}; log the ruling by hand")
        return 0
    label = next((o.get("label", "") for o in q.get("options") or [] if o.get("key") == a.option), "")
    ruled = (f"[option {a.option}] " if a.option else "") + short(text or label, 300)
    why = f" (why: {short(a.why, 200)})" if a.why else ""
    print(dossier_edit.log_or_say(path, [f"OWNER-RULING ({ask_owner.today()}): {a.id} — {ruled}{why} (owner agent)"]))
    return 0


# ---------------------------------------------------------------- blocks

# A runner line that starts a new stage process: a block an older process hit has no one left waiting on it.
NEW_PROCESS = re.compile(r"^(stage \d+ start|start /|restarting stage|resumed after)")
# A refusal because the classifier could not be reached, not because it judged the call.
TRANSIENT_BLOCK = re.compile(r"classifier (is )?unavailable", re.I)


def open_blocks(key: str, limit: int = 5) -> list[dict]:
    """The refused calls of run `key` nobody ruled on, newest first, one per target (runstore.ts readBlocks)."""
    try:
        with open(os.path.join(run_dossier.runs_dir(), key + ".jsonl"), encoding="utf-8") as fh:
            raw = fh.read().splitlines()
    except OSError:
        return []
    events = []
    for line in raw:
        if "block" not in line and '"runner"' not in line:
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    start = 0
    for i, o in enumerate(events):
        if o.get("kind") == "runner" and NEW_PROCESS.match(str(o.get("text") or "")):
            start = i + 1
    lines = [o for o in events[start:] if o.get("event") in ("blocked", "block-ruling")]
    ruled = {str(o.get("tool_use_id") or "") for o in lines if o.get("event") == "block-ruling"}
    always = {str(o.get("target") or "") for o in lines if o.get("event") == "block-ruling" and o.get("scope") == "always"}
    out, seen = [], set()
    for o in reversed(lines):
        target = str(o.get("target") or "")
        if o.get("event") != "blocked" or str(o.get("tool_use_id") or "") in ruled or target in always:
            continue
        if TRANSIENT_BLOCK.search(str(o.get("reason") or "")) or target in seen:
            continue
        seen.add(target)
        out.append({"id": str(o.get("tool_use_id") or ""), "ts": str(o.get("ts") or ""), "tool": str(o.get("tool") or ""),
                    "target": target, "reason": str(o.get("reason") or "")})
        if len(out) >= limit:
            break
    return out


def block_line(key: str, b: dict) -> str:
    return f"BLOCKED {key} {b['id']} {b['tool']}: {short(b['target'], 300)} — {short(b['reason'], 120)}"


def cmd_block(a: argparse.Namespace) -> int:
    track = Track(a.root, a.track)
    state = track.load()
    ids = track.owned(state)
    if not a.id:
        # A finished run waits on nobody: its refusals are history (block_report.py), not open.
        keys = [k for k, st in runs_of(track, ids).items() if st in run_dossier.LIVE_STATES]
        found = [block_line(k, b) for k in keys for b in open_blocks(k)]
        print("\n".join(found) if found else "no open blocks")
        return 0
    if not a.tool_use_id or not a.action:
        raise Refused("give ID TOOL_USE_ID --action once|deny|always, or no ID to list", 2)
    if a.action == "always" and not a.user_approved:
        raise Refused("a standing rule is the user's to approve: ask the user, then pass --user-approved", 1)
    key = f"{track.repo}.{a.id}"
    if not any(b["id"] == a.tool_use_id for b in open_blocks(key, 50)):
        raise Refused(f"{key} has no open block {a.tool_use_id} (ruled already, or from an older stage process)", 1)
    body = {"action": a.action, "by": "owner agent", **({"rule": a.rule} if a.rule else {})}
    url = f"{api_base()}/api/runs/{urllib.parse.quote(track.repo)}/{urllib.parse.quote(a.id)}/blocks/{urllib.parse.quote(a.tool_use_id)}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            reply = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise Refused(f"{key}: the dashboard refused the ruling ({e.code}): {e.read()[:200].decode(errors='replace')}", 1)
    except (urllib.error.URLError, OSError) as e:
        raise Refused(f"{key}: the dashboard at {api_base()} does not answer ({e}); nothing was ruled", 1)
    print(f"ruled {a.action} on {key} {a.tool_use_id}" + (f": {reply['output']}" if reply.get("output") else ""))
    return 0


# ---------------------------------------------------------------- watch


def poll(track: Track, seen: dict) -> list[str]:
    """The lines for what changed since `seen`, which it updates."""
    state = track.load()
    ids = track.owned(state)
    out = []
    asked = seen.setdefault("asked", {})
    now_open = open_questions(track, ids)
    for qid, lines in now_open.items():
        replies = [ln for ln in lines[1:] if ln.get("from") == "agent"]
        first = lines[0]
        if qid not in asked:
            rec = first.get("recommendation")
            out.append(f"QUESTION {qid} ({first.get('dossier')}): {short(first.get('text', ''))}" + (f" | recommends {rec}" if rec else ""))
        elif len(replies) > asked[qid]:
            out.append(f"REPLY {qid}: {short(replies[-1].get('text', ''))}")
        asked[qid] = len(replies)
    for qid in [q for q in asked if q not in now_open]:
        del asked[qid]
    runs, old = runs_of(track, ids), seen.get("runs")
    for key, st in runs.items():
        was = (old or {}).get(key)
        # The first look reports only failures: `status` lists the rest, and every finished run is not news.
        if was != st and st in REPORTED_STATES and (old is not None or st == "failed"):
            out.append(f"RUN {key} {was or 'new'} -> {st}")
    seen["runs"] = runs
    chats, old = chats_of(track, ids), seen.get("chats")
    for key, st in chats.items():
        if old is not None and old.get(key) == "thinking" and st != "thinking":
            out.append(f"CHAT {key} " + ("answered" if st == "idle" else "failed"))
    seen["chats"] = chats
    reported = set(seen.get("blocks") or [])
    now_blocked = set()
    for key, st in runs.items():
        if st not in run_dossier.LIVE_STATES:
            continue
        for b in open_blocks(key):
            now_blocked.add(b["id"])
            if b["id"] not in reported:
                out.append(block_line(key, b))
    seen["blocks"] = sorted(now_blocked)
    return [f"[{LABEL[state['mode']]}] {line}" for line in out]


def interval_of(a: argparse.Namespace, track: Track) -> float:
    return a.interval or INTERVAL_S.get(track.load()["mode"], 60.0)


def watch_loop(a: argparse.Namespace, track: Track) -> int:
    seen = (run_dossier.read_json(track.watch_path, {}) or {}) if a.resume or a.once else {}
    while True:
        try:
            for line in poll(track, seen):
                print(line, flush=True)
            run_dossier.write_json(track.watch_path, seen)
        except Refused:
            raise
        except Exception as e:  # one bad poll never ends the watch
            print(f"ERROR watch: {type(e).__name__}: {short(e)}", flush=True)
        if a.once:
            return 0
        # Sleep in short steps, so a switch to priority mode takes effect at once.
        start = time.monotonic()
        while time.monotonic() - start < interval_of(a, track):
            time.sleep(min(1.0, interval_of(a, track)))


def watch_guard(a: argparse.Namespace, track: Track) -> int:
    base = [sys.executable, os.path.abspath(__file__), "watch", "--root", track.root]
    base += (["--track", track.name] if track.name else []) + (["--interval", str(a.interval)] if a.interval else [])
    stale = float(os.environ.get("ASD_OWNER_STALE_S") or STALE_S)
    child: list[subprocess.Popen] = []

    def end(*_):
        if child and child[-1].poll() is None:
            child[-1].kill()
        sys.exit(0)

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)
    track.owned()   # refuse here, not in a restart loop
    resume, backoff = a.resume, 1.0
    while True:
        started = time.time()
        child.append(subprocess.Popen(base + (["--resume"] if resume else [])))
        del child[:-1]
        resume = True
        why = ""
        while not why:
            time.sleep(min(1.0, stale / 5))
            if child[-1].poll() is not None:
                why = f"the watcher ended (exit {child[-1].returncode})"
                break
            try:
                beat = os.path.getmtime(track.watch_path)
            except OSError:
                beat = 0.0
            if time.time() - max(beat, started) > max(stale, 3 * interval_of(a, track)):
                child[-1].kill()
                child[-1].wait()
                why = "the watcher made no poll for too long"
        backoff = 1.0 if time.time() - started > 600 else min(60.0, backoff * 2)
        print(f"ERROR {why}; restarting it in {backoff:.0f}s", flush=True)
        time.sleep(backoff)


def cmd_watch(a: argparse.Namespace) -> int:
    track = Track(a.root, a.track)
    return watch_guard(a, track) if a.guard else watch_loop(a, track)


# ---------------------------------------------------------------- send


def rulings_text(root: str, path: str) -> str:
    """The one-line message that points at a rulings file, which must be in `<repo>/.agent-staging/`: a scratchpad
    path is gone, or unreadable, for the run that gets it."""
    full = os.path.realpath(path if os.path.isabs(path) else os.path.join(root, path))
    staging = os.path.realpath(os.path.join(root, ".agent-staging"))
    if os.path.commonpath([full, staging]) != staging or not os.path.isfile(full):
        raise Refused(f"the rulings file must be an existing file in {staging}: {path}")
    return (f"Owner rulings: read {os.path.join('.agent-staging', os.path.relpath(full, staging))} and do every item in "
            "this turn. Stay in the turn until the branches are pushed, then reply with the pushed head SHAs.")


def cmd_send(a: argparse.Namespace) -> int:
    track = Track(a.root, None)
    run_dossier.check_ident(a.id, "dossier id")
    text = (a.text or "").strip()
    if a.rulings:
        text = (rulings_text(track.root, a.rulings) + " " + text).strip()
    if not text:
        raise Refused("give --text or --rulings")
    env = dict(os.environ, ASD_CHAT_TIMEOUT=str(a.chat_timeout))
    runner = os.environ.get("ASD_OWNER_RUNNER") or RUNNER   # the tests' knob
    until = time.monotonic() + a.max_wait
    while True:
        p = subprocess.run([sys.executable, runner, "chat", a.id, "--root", track.root, "--text", text],
                           capture_output=True, text=True, env=env, timeout=120)
        said = (p.stdout + p.stderr).strip()
        if p.returncode == 0:
            print(said)
            return 0
        if "still answering" not in said:
            print(said, file=sys.stderr)
            return 1
        if time.monotonic() >= until:
            print(f"{a.id}: still busy after {a.max_wait:.0f}s; nothing was sent", file=sys.stderr)
            return 3
        time.sleep(a.interval)


# ---------------------------------------------------------------- selftest

FAKE_RUNNER = r'''
import os, sys
d = os.environ["ASD_FAKE_DIR"]
n = os.path.join(d, "calls")
with open(n, "a") as fh:
    fh.write(os.environ.get("ASD_CHAT_TIMEOUT", "") + " " + " ".join(sys.argv[1:]).replace("\n", " ") + "\n")
if len(open(n).readlines()) < int(os.environ.get("ASD_FAKE_BUSY", "1")) + 1:
    print("demo.W-1: the agent is still answering the last message", file=sys.stderr); sys.exit(2)
print("sent to demo.W-1; the reply follows on the dashboard")
'''


def selftest() -> int:
    import contextlib
    import io
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    fails = []

    def check(name: str, cond: bool) -> None:
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            fails.append(name)

    def run(*argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = main(list(argv))
        return rc, buf.getvalue()

    posted: list[dict] = []
    status = [201]

    class Api(BaseHTTPRequestHandler):
        def do_POST(self):
            posted.append({"path": self.path, "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            self.send_response(status[0])
            self.end_headers()
            self.wfile.write(b'{"error": "already answered"}' if status[0] != 201 else b"{}")

        def log_message(self, *_):
            pass

    saved = dict(os.environ)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        root = os.path.join(tmp, "demo")
        os.makedirs(os.path.join(root, ".discovery", "dossiers"))
        os.makedirs(os.path.join(root, ".agent-staging"))
        subprocess.run(["git", "init", "-q", root], check=True)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ.update(ASD_AGENTIC_DIR=os.path.join(tmp, "a"), ASD_RUNS_DIR=os.path.join(tmp, "runs"),
                          ASD_QUESTIONS_DIR=os.path.join(tmp, "q"), ASD_QUESTIONS_PORT=str(server.server_port), ASD_FAKE_DIR=tmp)
        runs, qs = run_dossier.runs_dir(), ask_owner.store_dir()

        def put(path: str, *objs) -> None:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("".join(json.dumps(o) + "\n" for o in objs))

        def runner(key: str, state: str, pid: int = 0) -> None:
            put(os.path.join(runs, key + ".runner.json"), {"state": state, "pid": pid or os.getpid()})

        def question(qid: str, dossier: str, *more, **kw) -> None:
            put(os.path.join(qs, qid + ".jsonl"), {"from": "agent", "kind": "question", "text": f"Keep {dossier}?", "dossier": dossier,
                                                    "root": root, "recommendation": "A",
                                                    "options": [{"key": "A", "label": "keep it"}], **kw}, *more)

        dossier = os.path.join(root, ".discovery", "dossiers", "W-1-thing.md")
        with open(dossier, "w") as fh:
            fh.write("---\nid: W-1\nbatch: sku\n---\n\n## Build log\n")
        with open(os.path.join(root, ".discovery", "dossiers", "W-9-other.md"), "w") as fh:
            fh.write("---\nid: W-9\n---\n\nbatch: sku\n\n## Build log\n")
        try:
            r = ["--root", root]
            rc, out = run("mode", *r)
            check("a new owner is in normal mode", rc == 0 and out.startswith("[owner] demo"))
            rc, out = run("mode", "priority", *r)
            check("one word sets priority mode, and it is stored", rc == 0 and "[priority owner]" in run("mode", *r)[1])
            check("normal sets it back", "[owner]" in run("mode", "normal", *r)[1])
            check("an unknown mode is refused", run("mode", "fast", *r)[0] == 2)
            check("a track has its own mode", "[priority owner] demo track t" in run("mode", "priority", "--track", "t", *r)[1]
                  and "[owner]" in run("mode", *r)[1])
            check("an owner with no dossiers cannot watch", run("watch", "--once", *r)[0] == 2)
            check("ids: lists and ranges", parse_ids("W-008..W-010, W-2 seed-a-b") == ["W-008", "W-009", "W-010", "W-2", "seed-a-b"])
            rc, out = run("track", "--batch", "sku", "--add", "W-2", *r)
            check("a batch adds its dossiers by front matter only", rc == 0 and "W-1, W-2" in out and "W-9" not in out)

            question("demo.W-1.Q1", "W-1")
            question("demo.W-9.Q1", "W-9")
            question("demo.W-2.Q1", "W-2", {"from": "owner", "kind": "answer", "option": "A"})
            runner("demo.W-1", "running")
            runner("demo.W-2", "done")
            runner("demo.W-9", "failed")
            rc, out = run("watch", "--once", *r)
            check("the first poll reports the owned open question only",
                  "QUESTION demo.W-1.Q1" in out and "recommends A" in out and "W-9" not in out and "W-2" not in out)
            check("a second poll is silent", run("watch", "--once", *r)[1] == "")
            question("demo.W-1.Q1", "W-1", {"from": "owner", "kind": "followup", "text": "why?"},
                     {"from": "agent", "kind": "reply", "text": "because"})
            runner("demo.W-1", "done")
            put(os.path.join(runs, "demo.W-2.chat.json"), {"state": "thinking", "pid": os.getpid()})
            run("mode", "priority", *r)
            rc, out = run("watch", "--once", *r)
            check("a reply and a finished run are reported, with the new mode",
                  "[priority owner] REPLY demo.W-1.Q1: because" in out and "[priority owner] RUN demo.W-1 running -> done" in out)
            put(os.path.join(runs, "demo.W-2.chat.json"), {"state": "idle"})
            check("the end of a message to a finished run is reported", "CHAT demo.W-2 answered" in run("watch", "--once", *r)[1])
            gone = subprocess.Popen([sys.executable, "-c", ""])
            gone.wait()
            runner("demo.W-1", "running", gone.pid)
            check("a dead runner reads stopped", "-> stopped" in run("watch", "--once", *r)[1])
            rc, out = run("status", *r)
            check("status shows the mode, runs and questions",
                  "[priority owner]" in out and "RUN demo.W-2 done" in out and "QUESTION demo.W-1.Q1" in out and "W-9" not in out)

            rc, out = run("answer", "demo.W-1.Q1", "--option", "A", "--why", "the user ruled it", *r)
            with open(dossier) as fh:
                logged = fh.read()
            check("answer posts to the question's messages",
                  rc == 0 and posted[-1] == {"path": "/api/questions/demo.W-1.Q1/messages", "body": {"kind": "answer", "option": "A"}})
            check("answer logs an OWNER-RULING line", "OWNER-RULING (" in logged and "[option A] keep it (why: the user ruled it) (owner agent)" in logged)
            status[0] = 409
            rc, out = run("answer", "demo.W-1.Q1", "--text", "too late", *r)
            with open(dossier) as fh:
                check("a refused answer fails and logs nothing", rc == 1 and "409" in out and "too late" not in fh.read())
            status[0] = 201
            question("demo.W-1.Q2", "W-1", topic="visual-review")
            n = len(posted)
            check("a visual review is the user's to approve", run("answer", "demo.W-1.Q2", "--option", "A", *r)[0] == 1 and len(posted) == n)
            check("with the user's approval it is sent", run("answer", "demo.W-1.Q2", "--option", "A", "--user-approved", "--build-log", "none", *r)[0] == 0)

            run("mode", "normal", *r)
            run_dossier.write_json(run_dossier.priority_path("demo.W-2"), {"since": "x", "reason": "user"})
            rc, out = run("mark", "on", *r)
            check("mark on marks the unmarked dossiers and keeps the mode", rc == 0 and run_dossier.priority_of("demo.W-1") is not None
                  and "marked by this owner: W-1 (the mode stays owner)" in out)
            run("mark", "off", *r)
            check("mark off clears only this owner's marks",
                  run_dossier.priority_of("demo.W-1") is None and run_dossier.priority_of("demo.W-2") is not None)
            run("mode", "priority", *r)
            check("a mode switch sets no mark", run_dossier.priority_of("demo.W-1") is None)

            rulings = os.path.join(root, ".agent-staging", "w1-owner-round1.md")
            with open(rulings, "w") as fh:
                fh.write("fix it\n")
            fake = os.path.join(tmp, "fake_runner.py")
            with open(fake, "w") as fh:
                fh.write(FAKE_RUNNER)
            os.environ["ASD_OWNER_RUNNER"] = fake
            rc, out = run("send", "W-1", "--rulings", ".agent-staging/w1-owner-round1.md", "--interval", "0", *r)
            with open(os.path.join(tmp, "calls")) as fh:
                calls = fh.read().splitlines()
            check("send tries again while the session is busy, with a long chat timeout",
                  rc == 0 and len(calls) == 2 and calls[0].startswith("21600 chat W-1") and "read .agent-staging/w1-owner-round1.md" in calls[1])
            os.environ["ASD_FAKE_BUSY"] = "99"
            check("send gives up after max-wait", run("send", "W-1", "--text", "hi", "--max-wait", "0", *r)[0] == 3)
            with open(fake, "w") as fh:
                fh.write("import sys; print('no session to talk to', file=sys.stderr); sys.exit(1)\n")
            check("another failure is not retried", run("send", "W-1", "--text", "hi", *r)[0] == 1)
            outside = os.path.join(tmp, "note.md")
            with open(outside, "w") as fh:
                fh.write("x\n")
            check("a rulings file outside .agent-staging is refused", run("send", "W-1", "--rulings", outside, *r)[0] == 2)

            # Blocks: refusals of the run's current stage process the owner has not ruled on.
            runner("demo.W-1", "waiting")
            put(os.path.join(runs, "demo.W-1.jsonl"),
                {"kind": "runner", "text": "stage 1 start"},
                {"kind": "update", "event": "blocked", "tool": "Bash", "target": "older process", "tool_use_id": "t0", "reason": "[Undermining Oversight]"},
                {"kind": "runner", "text": "stage 2 start"},
                {"kind": "update", "event": "blocked", "tool": "Bash", "target": "python3 dossier_edit.py log D 'X'", "tool_use_id": "t1", "reason": "[Undermining Oversight]"},
                {"kind": "update", "event": "blocked", "tool": "Bash", "target": "gh pr view", "tool_use_id": "t2", "reason": "Classifier unavailable"},
                {"kind": "update", "event": "blocked", "tool": "Bash", "target": "ruled call", "tool_use_id": "t3", "reason": "r"},
                {"kind": "update", "event": "block-ruling", "tool_use_id": "t3", "scope": "once"})
            rc, out = run("block", *r)
            check("block lists only the current process's unruled, judged refusals",
                  rc == 0 and "BLOCKED demo.W-1 t1 Bash: python3 dossier_edit.py log D 'X'" in out
                  and not any(t in out for t in (" t0 ", " t2 ", " t3 ")))
            seen_blocks: dict = {}
            first, again = poll(Track(root, None), seen_blocks), poll(Track(root, None), seen_blocks)
            check("watch reports a new block once", sum("BLOCKED demo.W-1 t1" in ln for ln in first) == 1
                  and not any("BLOCKED" in ln for ln in again))
            n = len(posted)
            rc, out = run("block", "W-1", "t1", "--action", "once", *r)
            check("block once posts to the Blocked card's endpoint",
                  rc == 0 and posted[-1] == {"path": "/api/runs/demo/W-1/blocks/t1", "body": {"action": "once", "by": "owner agent"}})
            check("a standing rule is the user's to approve", run("block", "W-1", "t1", "--action", "always", *r)[0] == 1 and len(posted) == n + 1)
            check("an unknown block is refused without a post", run("block", "W-1", "nope", "--action", "once", *r)[0] == 1 and len(posted) == n + 1)
            check("a ruling needs an action", run("block", "W-1", "t1", *r)[0] == 2)
            runner("demo.W-1", "done")

            # The guard: a real watcher child, killed once; the guard restarts it and it keeps what it reported.
            question("demo.W-1.Q3", "W-1")
            log = os.path.join(tmp, "guard.log")
            with open(log, "w") as fh:
                guard = subprocess.Popen([sys.executable, os.path.abspath(__file__), "watch", "--guard", "--interval", "0.2", *r],
                                         stdout=fh, stderr=subprocess.STDOUT)

            def wait_for(want: str) -> bool:
                until = time.time() + 30
                while time.time() < until:
                    with open(log) as fh:
                        if want in fh.read():
                            return True
                    time.sleep(0.1)
                return False

            try:
                check("the guarded watcher reports the open question", wait_for("QUESTION demo.W-1.Q3"))
                # A track with no dossiers makes the next poll refuse: the child ends and the guard restarts it.
                track = Track(root, None)
                good = track.load()
                track.save({**good, "dossiers": [], "batch": ""})
                check("the guard restarts a watcher that ended", wait_for("restarting it"))
                question("demo.W-1.Q4", "W-1")
                track.save(good)
                check("the restarted watcher reports the next question", wait_for("QUESTION demo.W-1.Q4"))
                with open(log) as fh:
                    check("and not the old one again", fh.read().count("QUESTION demo.W-1.Q3") == 1)
            finally:
                guard.terminate()
                guard.wait(timeout=30)
        finally:
            server.shutdown()
            server.server_close()
            os.environ.clear()
            os.environ.update(saved)
    print("all ok" if not fails else f"{len(fails)} FAILED")
    return 1 if fails else 0


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="The tools of the owner agent (/owner).")
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")

    def command(name: str, fn, track: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument("--root", help="repository root (default: the repository of the current directory)")
        if track:
            p.add_argument("--track", help="the track name, when one repository has several owners")
        return p

    command("mode", cmd_mode).add_argument("mode", nargs="?", help="priority or normal")
    p = command("track", cmd_track)
    p.add_argument("--add", default="")
    p.add_argument("--remove", default="")
    p.add_argument("--batch", help="own every dossier whose batch: or parent: is this")
    p.add_argument("--handoff", help="the hand-off file a new owner session reads")
    command("status", cmd_status)
    command("mark", cmd_mark).add_argument("switch", choices=["on", "off"])
    p = command("answer", cmd_answer, track=False)
    p.add_argument("id")
    p.add_argument("--option")
    p.add_argument("--text", help="`-` reads stdin")
    p.add_argument("--why", help="why this ruling, for the build log")
    p.add_argument("--build-log", help="the dossier file (default: found by the question), or `none`")
    p.add_argument("--user-approved", action="store_true", help="the user approved this visual review")
    p = command("block", cmd_block)
    p.add_argument("id", nargs="?", help="the dossier id of the run; leave out to list the open blocks")
    p.add_argument("tool_use_id", nargs="?")
    p.add_argument("--action", choices=["once", "deny", "always"])
    p.add_argument("--rule", help="for always: the permissions.allow rule (default: the exact call)")
    p.add_argument("--user-approved", action="store_true", help="the user approved a standing rule")
    p = command("watch", cmd_watch)
    p.add_argument("--once", action="store_true")
    p.add_argument("--guard", action="store_true")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--interval", type=float, default=0.0, help="seconds (default: 15 in priority mode, 60 otherwise)")
    p = command("send", cmd_send, track=False)
    p.add_argument("id")
    p.add_argument("--text")
    p.add_argument("--rulings", help="a file in <repo>/.agent-staging/")
    p.add_argument("--interval", type=float, default=60.0)
    p.add_argument("--max-wait", type=float, default=21600.0)
    p.add_argument("--chat-timeout", type=int, default=CHAT_TIMEOUT_S)
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.cmd:
        ap.print_usage(sys.stderr)
        return 2
    try:
        return a.fn(a)
    except Refused as e:
        print(f"owner_tools.py {a.cmd}: {e}", file=sys.stderr)
        return e.code


if __name__ == "__main__":
    sys.exit(main())
