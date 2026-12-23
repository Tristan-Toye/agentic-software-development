#!/usr/bin/env python3
"""Claude Code PreToolUse hook: when a smaller model drives the pipeline, a ruling needs a verdict of the referee.

The orchestrator makes the pipeline's decisions and writes each one to the build log as a line of a ruling kind
(ARBITRATION, GAP-RULING, PROVISIONAL-RULING, ...). On the default model that is the whole design. A session on a
smaller model (ASD_RUNNER_MODEL, --phase-models) costs half for each turn, and most turns only run scripts. Its
decisions go to the `referee` agent, which runs on the default model and reads the evidence in a context of its own.
This hook is the check. It refuses a call when all of these hold:

  1. the call writes build-log lines: a Bash command with `dossier_edit.py log`, or the `phase_checkpoint` tool with
     `log` lines;
  2. one or more of those lines is of a ruling kind (RULING_KIND);
  3. the main session's newest reply came from a model that is not `model_policy.DEFAULT_MODEL` (a forbidden model
     is `model_guard.py`'s business);
  4. the user started a guarded command in the session (/plan, /work-on, /fix-deferred, /stub);
  5. the session's referee spawns returned fewer `VERDICT <n>:` lines than the ruling lines the session wrote, plus
     the ones this call writes. A verdict counts from the result of the spawn, from the notification of a spawn
     that ran in the background, or from the hand-back message that delivers the referee's report when the result
     of its spawn only names the agent (`origin.handback` of a queued command or a user record, linked to the spawn
     by its agent id). A referee continued with SendMessage (after its turn limit, or for more rulings) counts the
     same way, from its hand-back or the notification of that call, whether the call addresses it by agent id or
     by the name or description of its spawn. One `VERDICT` line of one agent counts once.

The check counts. It does not compare the text of a ruling with the text of its verdict: both stay in the
transcript for the reader of the experiment (`ledger/token-spend.md`, C-145).

A `log` call that takes its lines from a file or a pipe hides them from this hook. In a session of points 3 and 4
the hook refuses that call and asks for the lines as arguments or as a here-document, which it reads.

A call with no ruling line passes with no file read. The transcript is read once, for a call that writes a ruling
line in a session on another model.

# Configuration

    ASD_REFEREE=0    turns the guard off (the arm of the experiment where the smaller model rules alone)

# Usage

    referee_guard.py            read the hook input on stdin (Claude Code)
    referee_guard.py --selftest

The hook fails open: unreadable input or transcript allows the call.

Exit code: always 0; the decision travels as JSON on stdout.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, HERE)
import model_guard  # noqa: E402  (the session's model and its guarded command: one reader of the transcript's shapes)
from model_policy import DEFAULT_MODEL, forbidden, in_family  # noqa: E402

PLUGIN = "agentic-software-development"
REFEREE = "referee"
CHECKPOINT = "phase_checkpoint"
LOG_CALL = re.compile(r"dossier_edit\.py\s+log\b")
# The build-log kinds that record a decision of the orchestrator. OWNER-RULING records the owner's decision.
RULING_KIND = re.compile(
    r"^(?!OWNER-)(?:[A-Z0-9_]+-)*RULING$"
    r"|^(?:ARBITRATION|AMBIGUITY-SETTLED|MUTANT-EQUIVALENT|FACT-RULED|ADR-SELECT|CONTRACT-CHANGE)$")
KIND = re.compile(r"^\W*([A-Z][A-Z0-9_]*(?:-[A-Z0-9_]+)*)\b")
VERDICT = re.compile(r"^[ \t]*(VERDICT\s+\d+\s*:.*?)[ \t\r]*$", re.M)
# A spawn that ran in the background returns in a notification, not in the result of its call.
NOTICE = re.compile(r"<task-notification>.*?<tool-use-id>([^<]+)</tool-use-id>.*?<result>(.*?)</result>", re.S)
# A spawn whose report comes back as a hand-back message: its result names the agent, the message carries the report.
AGENT_ID = re.compile(r"\bagentId:\s*([\w-]+)")
FRAME = re.compile(r"<agent-message from=\"([\w-]+)\">(.*?)</agent-message>", re.S)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_]\w*)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)", re.S)
ASK = (
    f"Spawn the agent `{PLUGIN}:{REFEREE}` in the foreground, with no `model`. For each ruling give one block: "
    "`RULING <n>`, then `QUESTION:` the decision to make, `KIND:` the build-log kind, `OPTIONS:` the possible rulings "
    "with a label each, `ANCHORS:` the places that hold the evidence as path:line (the contract member, the test, the "
    "implementation, the dossier section, the log). Do not say which option you prefer. Several rulings go in one "
    "spawn. Then write each line as its `VERDICT <n>` rules. For `NEEDS <n>` get the fact and ask again; for "
    "`OWNER <n>` ask the owner."
)
OFF = "(The owner turns this guard off with ASD_REFEREE=0.)"
# The ruling kinds in words (RULING_KIND is the rule; the selftest holds these words to it).
RULING_KINDS_TEXT = ("`ARBITRATION`, `AMBIGUITY-SETTLED`, `MUTANT-EQUIVALENT`, `FACT-RULED`, `ADR-SELECT`, `CONTRACT-CHANGE`, "
                     "or a kind that ends in `-RULING` other than `OWNER-RULING`")


def rule_text() -> str:
    """The rule of this guard for a session that starts on a model other than the default one. The runner appends it to
    the rules of such a session (run_dossier.py `referee_rule`), so the session does not learn it from a refused call."""
    return (f"this session runs on a model other than {DEFAULT_MODEL}, and such a model does not rule alone. A build-log "
            f"line of a ruling kind ({RULING_KINDS_TEXT}) needs a verdict of the referee before you write it. {ASK}")


def kind_of(line: str) -> str:
    """The kind of a build-log line: its leading upper-case token ("" when it has none)."""
    match = KIND.match(line)
    return match.group(1) if match else ""


def is_ruling(line: str) -> bool:
    return bool(RULING_KIND.match(kind_of(line)))


def _one_line(cmd: str) -> str:
    """CMD with each newline outside a quote turned into ` ; `, so the tokeniser ends a command there."""
    out, quote = [], ""
    for ch in cmd:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "\n":
            out.append(" ; ")
            continue
        out.append(ch)
    return "".join(out)


def logged_lines(cmd: str) -> tuple[list[str], bool]:
    """The lines one Bash command gives to `dossier_edit.py log`, and whether a `log` call in it takes lines this
    hook cannot see (standard input from a file or a pipe; a here-document is read)."""
    if not LOG_CALL.search(cmd):
        return [], False
    typed = [ln for m in HEREDOC.finditer(cmd) for ln in m.group(3).splitlines() if ln.strip()]
    try:
        lex = shlex.shlex(_one_line(HEREDOC.sub(" ", cmd).replace("\\\n", " ")), posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        toks = list(lex)
    except ValueError:   # a quote the tokeniser cannot close: every quoted text of the command is a candidate
        return [a or b for a, b in re.findall(r"'([^'\n]*)'|\"([^\"\n]*)\"", cmd)] + typed, False
    lines: list[str] = []
    blind = False
    for i, tok in enumerate(toks):
        if not tok.endswith("dossier_edit.py") or toks[i + 1:i + 2] != ["log"]:
            continue
        args = []
        for arg in toks[i + 3:]:                     # after `log` and the dossier
            if re.fullmatch(r"[;&|<>()]+", arg):
                break
            if not re.fullmatch(r"\d", arg):         # the 2 of `2>&1`
                args.append(arg)
        if "-" in args:
            if typed:
                lines += typed
            else:
                blind = True
        lines += [a for a in args if a != "-"]
    return lines, blind


def call_lines(tool: str, tool_input: dict) -> tuple[list[str], bool]:
    """The build-log lines one tool call writes, and whether it writes lines this hook cannot see."""
    if tool == "Bash":
        return logged_lines(str(tool_input.get("command", "")))
    if tool.endswith(CHECKPOINT):
        log = tool_input.get("log")
        return ([str(x) for x in log] if isinstance(log, list) else []), False
    return [], False


def result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return ""


def handbacks(rec: dict) -> list[tuple[str, str]]:
    """The hand-back messages one main-session record delivers, as (agent id, report). The harness delivers a
    sub-agent's report as a message from the agent: a queued-command attachment while the session works, or a user
    record between turns. Both carry `origin` with `handback`, the sender and the report; an older record only the
    `<agent-message from="...">` frame around the report. Any other record (a queue operation, a request blob, a
    tool result that quotes one) delivers nothing."""
    if rec.get("isSidechain"):
        return []
    if rec.get("type") == "attachment":
        holder = rec.get("attachment") if isinstance(rec.get("attachment"), dict) else {}
        if holder.get("type") != "queued_command":
            return []
        text = str(holder.get("prompt", ""))
    elif rec.get("type") == "user":
        holder, text = rec, model_guard.user_text(json.dumps(rec))
    else:
        return []
    origin = holder.get("origin") if isinstance(holder.get("origin"), dict) else {}
    sender = str(origin.get("from") or origin.get("senderTaskId") or "")
    if origin.get("handback") and sender:
        return [(sender, str(origin.get("handbackReportText") or origin.get("body") or ""))]
    return FRAME.findall(text)


def session_counts(transcript: str) -> tuple[bool, int, int]:
    """One read of the main session's transcript: whether the user started a guarded command, the VERDICT lines its
    referee spawns returned, and the ruling lines its build-log writes carried (a refused or failed write counts
    for nothing)."""
    guarded, written = False, 0
    waiting: dict[str, int] = {}     # tool_use id -> ruling lines of a build-log write, or -1 for a referee spawn
    referees: dict[str, str] = {}    # tool_use id of a referee spawn or follow-up -> its agent id once known, else itself
    agents: set[str] = set()         # the agent id of every referee spawn, from the result of the spawn
    names: dict[str, str] = {}       # name or description of a referee spawn -> its tool_use id
    said_by: set[tuple[str, str]] = set()   # (agent id, VERDICT line) of a result or a notification
    reports: set[tuple[str, str]] = set()   # (agent id, report) of every hand-back
    with open(transcript, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not guarded and model_guard.NAME.search(line) and model_guard.COMMAND.search(model_guard.user_text(line)):
                guarded = True
            if referees and "<task-notification>" in line:
                for ident, said in NOTICE.findall(model_guard.user_text(line)):
                    if ident.strip() in referees:
                        said_by.update((referees[ident.strip()], v) for v in VERDICT.findall(said))
            if "VERDICT" in line and ('"handback"' in line or "<agent-message" in line):
                try:
                    rec = json.loads(line)
                except ValueError:
                    rec = None
                if isinstance(rec, dict):
                    reports.update(handbacks(rec))
            uses = '"tool_use"' in line and (REFEREE in line or "dossier_edit.py" in line or CHECKPOINT in line
                                             or ("SendMessage" in line and referees)
                                             or (names and ('"Agent"' in line or '"Task"' in line)))
            if not uses and not ('"tool_result"' in line and any(i in line for i in waiting)):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            content = (rec.get("message") or {}).get("content") if isinstance(rec, dict) and not rec.get("isSidechain") else None
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    name = str(block.get("name", ""))
                    args = block.get("input") if isinstance(block.get("input"), dict) else {}
                    if name in ("Agent", "Task"):
                        called = [str(args[k]) for k in ("name", "description") if args.get(k)]
                        if str(args.get("subagent_type") or "general-purpose").split(":")[-1] != REFEREE:
                            for label in called:    # a later agent of another type takes the name over
                                names.pop(label, None)
                        else:
                            names.update((label, str(block.get("id"))) for label in called)
                            waiting[str(block.get("id"))] = -1
                            referees[str(block.get("id"))] = str(block.get("id"))
                    elif name == "SendMessage":
                        to = str(args.get("to", ""))
                        if to not in agents and to in names:
                            to = referees[names[to]]
                        if to in agents:
                            referees[str(block.get("id"))] = to
                    else:
                        count = sum(is_ruling(x) for x in call_lines(name, args)[0])
                        if count:
                            waiting[str(block.get("id"))] = count
                elif block.get("type") == "tool_result":
                    count = waiting.pop(str(block.get("tool_use_id")), None)
                    if count == -1:
                        said = result_text(block)
                        ident = str(block.get("tool_use_id"))
                        meta = rec.get("toolUseResult") if isinstance(rec.get("toolUseResult"), dict) else {}
                        for agent in AGENT_ID.findall(said) or ([str(meta["agentId"])] if meta.get("agentId") else []):
                            agents.add(agent)
                            referees[ident] = agent
                        said_by.update((referees.get(ident, ident), v) for v in VERDICT.findall(said))
                    elif count and not block.get("is_error"):
                        written += count
    # A line a result or a notification already gave is not counted again from the hand-back.
    said_by.update((agent, v) for agent, report in reports if agent in agents for v in VERDICT.findall(report))
    return guarded, len(said_by), written


def deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def decide(event: dict) -> dict | None:
    """The hook output for one PreToolUse event, or None to allow silently."""
    if (os.environ.get("ASD_REFEREE") or "1").strip() == "0":
        return None
    if event.get("agent_id") or event.get("agent_type"):
        return None   # a sub-agent's call: the orchestrator rules, a sub-agent returns
    tool_input = event.get("tool_input")
    lines, blind = call_lines(str(event.get("tool_name", "")), tool_input if isinstance(tool_input, dict) else {})
    rulings = [x for x in lines if is_ruling(x)]
    if not rulings and not blind:
        return None
    transcript = str(event.get("transcript_path", ""))
    model = model_guard.session_model(transcript) if transcript else ""
    if not model or in_family(model, DEFAULT_MODEL) or forbidden(model):
        return None
    try:
        guarded, verdicts, written = session_counts(transcript)
    except OSError:
        return None
    if not guarded:
        return None
    if blind:
        return deny(f"referee guard: this session runs on {model}, and this `dossier_edit.py log` call takes its lines "
                    "from a file or a pipe, where the guard cannot see a ruling line. Give the lines as arguments, or "
                    f"as a here-document in the same command. {OFF}")
    if written + len(rulings) <= verdicts:
        return None
    kinds = ", ".join(sorted({kind_of(x) for x in rulings}))
    return deny(f"referee guard: this session runs on {model}, and a model other than {DEFAULT_MODEL} does not rule "
                f"alone. This call writes {len(rulings)} ruling line(s) ({kinds}); the session holds "
                f"{max(verdicts - written, 0)} verdict(s) of the referee that no ruling used. {ASK} {OFF}")


def main() -> int:
    if sys.argv[1:] == ["--selftest"]:
        return selftest()
    try:
        event = json.load(sys.stdin)
        out = decide(event if isinstance(event, dict) else {})
    except Exception:  # fail open, always
        return 0
    if out:
        print(json.dumps(out))
    return 0


def selftest() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        if not ok:
            failures.append(name)
            print(f"FAIL {name} {detail}".rstrip())

    def rec(**kw) -> str:
        return json.dumps(kw)

    def user(text: str) -> str:
        return rec(type="user", message={"role": "user", "content": text})

    def reply(model: str, *blocks: dict) -> str:
        return rec(type="assistant", message={"role": "assistant", "model": model, "content": list(blocks) or [{"type": "text", "text": "ok"}]})

    def use(ident: str, name: str, **args) -> dict:
        return {"type": "tool_use", "id": ident, "name": name, "input": args}

    def result(ident: str, text: str, error: bool = False) -> str:
        return rec(type="user", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": ident, "content": [{"type": "text", "text": text}], "is_error": error}]})

    saved = os.environ.pop("ASD_REFEREE", None)
    small, start = "claude-sonnet-5-5", user(f"<command-name>/{PLUGIN}:work-on</command-name><command-args>W-1</command-args>")
    log = "python3 /p/scripts/dossier_edit.py log .discovery/dossiers/W-1.md"
    tool = f"mcp__plugin_{PLUGIN}_nav__{CHECKPOINT}"
    ask = use("a1", "Agent", subagent_type=f"{PLUGIN}:{REFEREE}", prompt="RULING 1\nQUESTION: which side is wrong?")
    two = result("a1", "VERDICT 1: test — the contract says 404 (src/api.py:12)\nVERDICT 2: none — no member changes\nNEEDS 3: the log of the red run")
    try:
        with tempfile.TemporaryDirectory() as td:
            def session(name: str, *lines: str) -> str:
                path = os.path.join(td, name + ".jsonl")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
                return path

            def bash(path: str, cmd: str, **more) -> dict | None:
                return decide({"tool_name": "Bash", "tool_input": {"command": cmd}, "transcript_path": path, **more})

            def said(out: dict | None) -> str:
                return out["hookSpecificOutput"]["permissionDecisionReason"] if out else ""

            arb = f"{log} 'ARBITRATION: test_x — the test is wrong' 'SUITE: local green'"
            large = session("large", start, reply(DEFAULT_MODEL))
            bare = session("bare", start, reply(small))
            check("the default model rules alone", bash(large, arb) is None)
            out = bash(bare, arb)
            check("a smaller model with no verdict is refused, and told how to ask",
                  "1 ruling line(s) (ARBITRATION)" in said(out) and f"{PLUGIN}:{REFEREE}" in said(out) and small in said(out), said(out)[:120])
            check("a line of no ruling kind passes with no transcript read",
                  bash("/no/such/file", f"{log} 'SUITE: local green' 'OWNER-RULING: the owner chose B'") is None)
            check("the checkpoint tool's log lines are read the same way",
                  bool(decide({"tool_name": tool, "tool_input": {"phase": "Phase 6", "summary": "s", "log": ["GAP-RULING: P2 — fill it"]}, "transcript_path": bare}))
                  and decide({"tool_name": tool, "tool_input": {"phase": "Phase 6", "summary": "s", "log": ["RETURNED: P2"]}, "transcript_path": bare}) is None)
            asked = session("asked", start, reply(small, ask), two, reply(small))
            check("two verdicts allow two ruling lines; NEEDS is no verdict",
                  bash(asked, f"{arb} 'PROVISIONAL-RULING: keep the member'") is None
                  and bool(bash(asked, f"{arb} 'PROVISIONAL-RULING: a' 'MUTANT-EQUIVALENT: m3'")))
            spent = session("spent", start, reply(small, ask), two, reply(small, use("b1", "Bash", command=arb)), result("b1", "1 line(s) written"), reply(small))
            check("a ruling already written spends its verdict", bash(spent, arb) is None
                  and "holds 1 verdict(s)" in said(bash(spent, f"{arb} 'CONTRACT-RULING: amend'")))
            failed = session("failed", start, reply(small, ask), two, reply(small, use("b1", "Bash", command=arb)), result("b1", "refused", error=True),
                             reply(small, use("b2", "Bash", command=arb)), result("b2", "refused", error=True), reply(small))
            check("a refused or failed write spends nothing", bash(failed, f"{arb} 'FACT-RULED: F-2 measured'") is None)
            check("lines from a file or a pipe are refused in that session, and only there",
                  "file or a pipe" in said(bash(bare, f"{log} - < lines.txt")) and bash(large, f"{log} - < lines.txt") is None)
            here = f"{log} - <<'EOF'\nARBITRATION: test_y — the body is wrong\nSUITE: local green\nEOF\necho done"
            check("a here-document is read", logged_lines(here) == (["ARBITRATION: test_y — the body is wrong", "SUITE: local green"], False)
                  and "1 ruling line(s)" in said(bash(bare, here)) and bash(asked, here) is None)
            late = session("late", start, reply(small, ask), result("a1", "Async agent launched."),
                           user("<task-notification>\n<task-id>x</task-id>\n<tool-use-id>a1</tool-use-id>\n<result>VERDICT 1: body — the contract says 404</result>\n</task-notification>"),
                           user("<task-notification><tool-use-id>zz</tool-use-id><result>VERDICT 1: not a referee</result></task-notification>"), reply(small))
            check("a verdict of a spawn that ran in the background counts from its notification, once",
                  bash(late, arb) is None and bool(bash(late, f"{arb} 'RULING: a second one'")))
            frame = "[Subagent hand-back] The report follows:\n  VERDICT 1: body \u2014 the contract says 404\n  VERDICT 2: test \u2014 no member changes"
            report = "VERDICT 1: body \u2014 the contract says 404\nVERDICT 2: test \u2014 no member changes"

            def origin(agent: str, name: str = f"{PLUGIN}:{REFEREE}") -> dict:
                return {"kind": "peer", "from": agent, "senderTaskId": agent, "body": frame, "handback": True,
                        "handbackReportText": report, "name": name}

            def queued(agent: str, **more) -> str:
                return rec(type="attachment", isSidechain=False, attachment={
                    "type": "queued_command", "prompt": f'<agent-message from="{agent}">\n{frame}\n</agent-message>', "origin": origin(agent, **more)})

            def peer(agent: str) -> str:
                return rec(type="user", isMeta=True, isSidechain=False, origin=origin(agent), message={
                    "role": "user", "content": f'Another Claude session sent a message:\n<agent-message from="{agent}">\n{frame}\n</agent-message>'})

            pointer = result("a1", 'This agent\'s report was delivered to you as a message from "ag1" (its SubagentHandback call).\nagentId: ag1 (use SendMessage)')
            launched = result("a1", "Async agent launched successfully.\nagentId: ag1 (internal ID)")
            echo = rec(type="queue-operation", operation="enqueue", content=f'<agent-message from="ag1">\n{frame}\n</agent-message>')
            fore = session("fore", start, reply(small, ask), echo, pointer, queued("ag1"), reply(small))
            check("a foreground spawn whose report comes as a hand-back counts its verdicts, and a queue record counts nothing",
                  bash(fore, f"{arb} 'PROVISIONAL-RULING: keep the member'") is None
                  and "holds 2 verdict(s)" in said(bash(fore, f"{arb} 'PROVISIONAL-RULING: a' 'MUTANT-EQUIVALENT: m3'")))
            back = session("back", start, reply(small, ask), launched, reply(small), peer("ag1"), peer("ag1"), reply(small))
            check("a background spawn's hand-back between turns counts, once for one report",
                  bash(back, f"{arb} 'RULING: two'") is None and bool(bash(back, f"{arb} 'RULING: two' 'RULING: three'")))
            early = session("early", start, reply(small, ask), queued("ag1"), pointer, reply(small))
            check("a hand-back read before the result of its spawn still counts", bash(early, arb) is None)
            other = session("stranger", start, reply(small, ask), pointer, queued("zz", name=f"{PLUGIN}:reviewer"), peer("zz"), reply(small))
            check("a hand-back of an agent that is not a referee spawn counts nothing", bool(bash(other, arb)))
            framed = session("framed", start, reply(small, ask), pointer,
                             rec(type="attachment", attachment={"type": "queued_command", "prompt": f'<agent-message from="ag1">\n{frame}\n</agent-message>'}), reply(small))
            check("a hand-back with only the frame counts from the frame", bash(framed, f"{arb} 'RULING: two'") is None)
            # A referee that stops early and is continued with SendMessage.
            def notice(ident: str, said_: str) -> str:
                return user(f"<task-notification>\n<task-id>ag1</task-id>\n<tool-use-id>{ident}</tool-use-id>\n<result>{said_}</result>\n</task-notification>")

            more = use("s1", "SendMessage", to="ag1", message="continue")
            resumed = result("s1", '{"success":true,"resumedAgentId":"ag1"}')
            limit = session("limit", start, reply(small, ask), launched, notice("a1", "(partial result)"), reply(small, more), resumed, peer("ag1"), reply(small))
            check("a follow-up's hand-back counts after the spawn's notification held no verdict",
                  bash(limit, f"{arb} 'RULING: two'") is None and bool(bash(limit, f"{arb} 'RULING: two' 'RULING: three'")))
            plain = session("plainnotice", start, reply(small, ask), launched, notice("a1", "(partial result)"), reply(small, more), resumed,
                            notice("s1", report), notice("s1", report), reply(small))
            check("a follow-up's verdicts in the notification of the SendMessage call count, once",
                  bash(plain, f"{arb} 'RULING: two'") is None and bool(bash(plain, f"{arb} 'RULING: two' 'RULING: three'")))
            repeat = session("repeat", start, reply(small, ask), launched, notice("a1", "VERDICT 1: body \u2014 the contract says 404"),
                             reply(small, more), resumed, peer("ag1"), reply(small))
            check("a follow-up that repeats an earlier verdict line adds only the new ones",
                  bash(repeat, f"{arb} 'RULING: two'") is None and bool(bash(repeat, f"{arb} 'RULING: two' 'RULING: three'")))
            stray = session("strayfollow", start, reply(small, ask), pointer, reply(small, use("s2", "SendMessage", to="zz", message="m")),
                            result("s2", "ok"), notice("s2", report), reply(small))
            check("a follow-up to an agent that is not a referee counts nothing", bool(bash(stray, arb)))
            called = use("a1", "Agent", subagent_type=f"{PLUGIN}:{REFEREE}", description="Rule W-1 gaps", prompt="p")
            called["input"]["name"] = "judge"
            for label, to in (("name", "judge"), ("description", "Rule W-1 gaps")):
                named = session("by" + label, start, reply(small, called), launched, notice("a1", "(partial result)"),
                                reply(small, use("s1", "SendMessage", to=to, message="continue")), resumed, notice("s1", report), reply(small))
                check(f"a follow-up addressed by the spawn's {label} counts its verdicts",
                      bash(named, f"{arb} 'RULING: two'") is None and bool(bash(named, f"{arb} 'RULING: two' 'RULING: three'")))
            taken = session("taken", start, reply(small, called), launched,
                            reply(small, {**use("x1", "Agent"), "input": {"subagent_type": "Explore", "name": "judge"}}),
                            reply(small, use("s1", "SendMessage", to="judge", message="m")), resumed, notice("s1", report), reply(small))
            check("a name that a later agent of another type took over counts nothing", bool(bash(taken, arb)))
            untyped = session("untyped", start, reply(small, called), launched,
                              reply(small, {**use("x1", "Agent"), "input": {"name": "judge", "prompt": "p"}}),
                              reply(small, use("s1", "SendMessage", to="judge", message="m")), resumed, notice("s1", report), reply(small))
            check("a later agent with no subagent_type takes the name over too", bool(bash(untyped, arb)))
            both = session("both", start, reply(small, ask), launched,
                           notice("a1", report), peer("ag1"), reply(small))
            check("a report its notification counted does not count again from its hand-back",
                  bash(both, f"{arb} 'RULING: two'") is None and bool(bash(both, f"{arb} 'RULING: two' 'RULING: three'")))
            check("a session that ran no guarded command is not judged", bash(session("other", user("fix the bug"), reply(small)), arb) is None)
            check("a forbidden model is the model guard's business", bash(session("fable", start, reply("claude-fable-5-2")), arb) is None)
            check("a sub-agent's call is not judged", bash(bare, arb, agent_id="a1") is None and bash(bare, arb, agent_type="implementer") is None)
            check("an unreadable transcript allows the call", bash(os.path.join(td, "gone.jsonl"), arb) is None)
            named = [k for k in re.findall(r"`([A-Z-]+)`", RULING_KINDS_TEXT) if not k.startswith("-")]
            check("the ruling kinds in words are the kinds of RULING_KIND: each named kind is one, OWNER-RULING is not",
                  len(named) == 7 and all(bool(RULING_KIND.match(k)) == (k != "OWNER-RULING") for k in named)
                  and RULING_KIND.match("GAP-RULING") and RULING_KIND.pattern.count("|") == 6)
            check("the rule for the start of a session names the kinds and says how to ask", RULING_KINDS_TEXT in rule_text() and ASK in rule_text() and DEFAULT_MODEL in rule_text())
            os.environ["ASD_REFEREE"] = "0"
            check("ASD_REFEREE=0 turns the guard off", bash(bare, arb) is None)
            os.environ.pop("ASD_REFEREE")
    finally:
        if saved is not None:
            os.environ["ASD_REFEREE"] = saved

    check("the lines of a command: several calls, a chain, a redirect",
          logged_lines(f"cd /w && {log} 'A: one' \"B: two\" 2>&1 | tail -1; {log} 'C: three' && echo ok") == (["A: one", "B: two", "C: three"], False))
    check("a line that continues on the next one keeps its arguments",
          logged_lines(f"{log} \\\n  'A: one' \\\n  'B: two' \\\n  > /tmp/out.txt; echo logged") == (["A: one", "B: two"], False))
    check("a command with no log call gives nothing", logged_lines("grep -n 'ARBITRATION: x' dossier.md") == ([], False))
    check("the kinds: a ruling by any prefix, never the owner's",
          all(is_ruling(x) for x in ("ARBITRATION: x", "- GAP-RULING: x", "PROVISIONAL-RULING (P3): x", "RULING: x", "ADR-SELECT: 2", "AMBIGUITY-SETTLED: m"))
          and not any(is_ruling(x) for x in ("OWNER-RULING: x", "SUITE: green", "Phase 4: a ruling was made", "RETURNED: P1", "")))

    import spawn_guard
    agent_file = os.path.join(os.path.dirname(SCRIPTS), "sub-agents", REFEREE + ".md")
    check("the referee's agent file names the default model as an exact id", spawn_guard.file_model(REFEREE) == DEFAULT_MODEL, agent_file)
    prompt = ("RULING 1\nQUESTION: which side is wrong, the test or the body?\nKIND: ARBITRATION\nOPTIONS: test | body | contract\n"
              "ANCHORS: src/api.py:12, tests/test_api.py:40, .agent-staging/W-1/red-run.log")
    check("the question format passes the spawn guard, with an anchor under the staging area",
          spawn_guard.decide({"tool_name": "Agent", "tool_input": {"subagent_type": f"{PLUGIN}:{REFEREE}", "prompt": prompt}}) is None)

    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
