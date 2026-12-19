#!/usr/bin/env python3
"""Claude Code PreToolUse hook: the pipeline does not run on a forbidden model.

The runner pins the model of the sessions it starts (`run_dossier.py`). A session that starts another way (a thread
of a desktop client, a terminal) takes the model that client has selected, and nothing checked it: one such thread
ran on a Fable model for a day. This hook is the check for every start path. It refuses a call when all three hold:

  1. the call is the pipeline's own: a Bash command that runs one of this plugin's scripts, a spawn of one of this
     plugin's agents or workflows, or a Skill call of a guarded command;
  2. the main session's newest reply was written by a model `model_policy.FORBIDDEN_MODEL` matches;
  3. the session ran a guarded command (/plan, /work-on, /fix-deferred, /stub), or the call starts one.

Any other call is never touched: a session on that model may read, edit and run the repository's own commands, and
may run the plugin's interactive commands (/research, /pattern-sweep). A sub-agent's call is never touched either:
`spawn_guard.py` decides a sub-agent's model.

The common case costs one read of the transcript's last 256 KB. The whole transcript is searched for a guarded
command only when the model is a forbidden one.

# Configuration

    ASD_MODEL_GUARD=0    turns the guard off (the owner's deliberate run on that model)

# Usage

    model_guard.py            read the hook input on stdin (Claude Code)
    model_guard.py --selftest

The hook fails open: unreadable input or transcript allows the call.

Exit code: always 0; the decision travels as JSON on stdout.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
from model_policy import DEFAULT_MODEL, forbidden  # noqa: E402

PLUGIN = "agentic-software-development"
GUARDED = ("plan", "work-on", "fix-deferred", "stub")
_NAMES = "|".join(re.escape(n) for n in GUARDED)
# A guarded command as a transcript records it: the tag of a typed command, or the bare line a runner stage starts with
# (the same two shapes `shared/claude/common.ts` reads for its orchestrator test).
COMMAND = re.compile(rf"<command-name>/?(?:[\w.-]+:)?(?:{_NAMES})</command-name>|^\s*/(?:[\w.-]+:)?(?:{_NAMES})\b", re.M)
NAME = re.compile(_NAMES)
SKILL = re.compile(rf"^(?:{PLUGIN}:)?(?:{_NAMES})$")
TAIL_BYTES = 256 * 1024


def script_names() -> set[str]:
    """The file names of this plugin's scripts (`scripts/*.py`, `*.mjs`, `*.sh`)."""
    try:
        return {n for n in os.listdir(SCRIPTS) if n.endswith((".py", ".mjs", ".sh"))}
    except OSError:
        return set()


def pipeline_call(tool: str, tool_input: dict, names: set[str]) -> str:
    """"start" for a Skill call of a guarded command, "step" for another call of the pipeline's own, "" for any other."""
    if tool == "Skill":
        return "start" if SKILL.match(str(tool_input.get("skill", "")).strip().lstrip("/")) else ""
    if tool in ("Agent", "Task"):
        return "step" if str(tool_input.get("subagent_type", "")).startswith(PLUGIN + ":") else ""
    if tool == "Workflow":
        return "step" if PLUGIN + ":" in str(tool_input.get("name", "")) else ""
    if tool == "Bash":
        cmd = str(tool_input.get("command", ""))
        if "/scripts/" not in cmd:
            return ""
        return "step" if any(n in names for n in re.findall(r"/scripts/([\w.-]+\.(?:py|mjs|sh))", cmd)) else ""
    return ""


def session_model(transcript: str) -> str:
    """The model of the main session's newest reply ("" when the transcript does not say)."""
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - TAIL_BYTES))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return ""
    for line in reversed(tail.splitlines()):
        if '"assistant"' not in line or '"model"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue   # the first line of the tail is usually cut
        if not isinstance(rec, dict) or rec.get("type") != "assistant" or rec.get("isSidechain"):
            continue
        model = (rec.get("message") or {}).get("model")
        if isinstance(model, str) and model and model != "<synthetic>":
            return model
    return ""


def user_text(line: str) -> str:
    """The text the user (or the runner) sent in one transcript line; "" for any other record.

    A tool result is a user record too, and holds no text of the user's: a file the session read may quote a command.
    So is a compaction summary: it may quote a command tag in prose. The real command record stays in the transcript.
    """
    try:
        rec = json.loads(line)
    except ValueError:
        return ""
    if not isinstance(rec, dict) or rec.get("type") != "user" or rec.get("isSidechain") or rec.get("isCompactSummary"):
        return ""
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""


def ran_guarded(transcript: str) -> bool:
    """Whether the user started a guarded command in this session (the slow path: read only for a forbidden model)."""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as fh:
            return any(NAME.search(line) and COMMAND.search(user_text(line)) for line in fh)
    except OSError:
        return False


def decide(event: dict) -> dict | None:
    """The hook output for one PreToolUse event, or None to allow silently."""
    if (os.environ.get("ASD_MODEL_GUARD") or "1").strip() == "0":
        return None
    if event.get("agent_id") or event.get("agent_type"):
        return None
    tool_input = event.get("tool_input")
    kind = pipeline_call(str(event.get("tool_name", "")), tool_input if isinstance(tool_input, dict) else {}, script_names())
    if not kind:
        return None
    transcript = str(event.get("transcript_path", ""))
    model = session_model(transcript) if transcript else ""
    if not forbidden(model):
        return None
    if kind != "start" and not ran_guarded(transcript):
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"model guard: this session runs on {model}. The pipeline's commands (/plan, /work-on, /fix-deferred, "
                f"/stub) run on {DEFAULT_MODEL}, never on this model: its output costs a multiple and it spends the "
                "account's weekly limit. Stop the command now and make no further pipeline call. Tell the owner, in one "
                f"sentence, to switch this session to {DEFAULT_MODEL} and to send the command again. "
                "(The owner turns this guard off with ASD_MODEL_GUARD=0.)"
            ),
        }
    }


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

    def check(name: str, ok: bool) -> None:
        if not ok:
            failures.append(name)
            print(f"FAIL {name}")

    def reply(model: str, side: bool = False) -> str:
        return json.dumps({"type": "assistant", "isSidechain": side, "message": {"model": model, "content": []}})

    def user(text: str) -> str:
        return json.dumps({"type": "user", "message": {"content": text}})

    names = {"validate_pipeline.py", "dossier_edit.py"}
    check("a Bash call of a plugin script is the pipeline's own",
          pipeline_call("Bash", {"command": 'python3 "/x/plugins/asd/1.0/scripts/validate_pipeline.py" --root .'}, names) == "step")
    check("a repository's own script of another name is not", pipeline_call("Bash", {"command": "python3 ./scripts/seed.py"}, names) == "")
    check("a plain command is not", pipeline_call("Bash", {"command": "git status && pnpm test"}, names) == "")
    check("a spawn of a plugin agent is; of another agent is not",
          pipeline_call("Agent", {"subagent_type": PLUGIN + ":implementer"}, names) == "step" and pipeline_call("Agent", {"subagent_type": "Explore"}, names) == "")
    check("a Skill call of a guarded command starts the pipeline; of an interactive command does not",
          pipeline_call("Skill", {"skill": PLUGIN + ":work-on"}, names) == "start" and pipeline_call("Skill", {"skill": "plan"}, names) == "start"
          and pipeline_call("Skill", {"skill": PLUGIN + ":research"}, names) == "")
    check("a Read or an Edit is never the pipeline's own", pipeline_call("Read", {"file_path": "/x/scripts/validate_pipeline.py"}, names) == "")
    check("this plugin's own scripts are found", "run_dossier.py" in script_names() and "model_policy.py" in script_names())

    saved = os.environ.pop("ASD_MODEL_GUARD", None)
    try:
        with tempfile.TemporaryDirectory() as td:
            def transcript(name: str, lines: list[str]) -> str:
                path = os.path.join(td, name)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
                return path

            command = user(f"<command-name>/{PLUGIN}:work-on</command-name><command-args>W-1</command-args>")
            script = {"command": f'python3 "{SCRIPTS}/validate_pipeline.py" --root .'}

            def call(path: str, tool: str = "Bash", tool_input: dict | None = None, **more) -> dict | None:
                return decide({"tool_name": tool, "tool_input": script if tool_input is None else tool_input, "transcript_path": path, **more})

            bad = transcript("bad.jsonl", [command, reply("claude-fable-5-2")])
            out = call(bad)
            check("a pipeline script in a /work-on session on a forbidden model is denied",
                  bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny" and "claude-fable-5-2" in out["hookSpecificOutput"]["permissionDecisionReason"]
                  and DEFAULT_MODEL in out["hookSpecificOutput"]["permissionDecisionReason"])
            check("the same session keeps its other tools", call(bad, "Bash", {"command": "git status"}) is None and call(bad, "Read", {"file_path": "/a"}) is None)
            check("a sub-agent's call is never touched", call(bad, agent_id="a1") is None)
            good = transcript("good.jsonl", [command, reply("claude-opus-5-5")])
            check("the pinned model passes", call(good) is None)
            check("a sub-agent's reply does not name the session's model",
                  call(transcript("side.jsonl", [command, reply("claude-opus-5-5"), reply("claude-fable-5-2", side=True)])) is None)
            check("the newest reply decides: a session switched to the forbidden model is denied, one switched back passes",
                  call(transcript("to.jsonl", [command, reply("claude-opus-5-5"), reply("claude-fable-5-2")])) is not None
                  and call(transcript("back.jsonl", [command, reply("claude-fable-5-2"), reply("claude-opus-5-5")])) is None)
            other = transcript("other.jsonl", [user("review this pull request"), reply("claude-fable-5-2")])
            check("a session that ran no guarded command may run the plugin's scripts on any model", call(other) is None)
            check("but a Skill call that starts a guarded command there is denied",
                  call(other, "Skill", {"skill": PLUGIN + ":plan"}) is not None and call(other, "Skill", {"skill": PLUGIN + ":research"}) is None)
            bare = transcript("bare.jsonl", [user(f"/{PLUGIN}:work-on W-1"), reply("claude-fable-5-2")])
            check("the bare command line of a runner stage names the command too", call(bare) is not None)
            blocks = json.dumps({"type": "user", "message": {"content": [{"type": "text", "text": "<command-name>/plan</command-name>"}]}})
            check("a command in a text block counts", call(transcript("blocks.jsonl", [blocks, reply("claude-fable-5-2")])) is not None)
            quoted = json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": f"<command-name>/{PLUGIN}:work-on</command-name>"}]}})
            wrote = json.dumps({"type": "assistant", "message": {"model": "claude-fable-5-2", "content": [{"type": "tool_use", "input": {"content": "<command-name>/work-on</command-name>"}}]}})
            check("a command a tool result or the session's own text quotes does not count",
                  call(transcript("quoted.jsonl", [user("fix the plugin"), wrote, quoted, user("the /plan command is slow"), reply("claude-fable-5-2")])) is None)
            summary = json.dumps({"type": "user", "isCompactSummary": True, "message": {"content": f"The user ran the tag <command-name>/{PLUGIN}:work-on</command-name> earlier."}})
            check("a compaction summary that quotes a command tag does not count",
                  call(transcript("summary.jsonl", [user("fix the plugin"), summary, reply("claude-fable-5-2")])) is None)
            check("a real command before a compaction summary still counts",
                  call(transcript("before.jsonl", [command, summary, reply("claude-fable-5-2")])) is not None)
            check("a synthetic reply is skipped", call(transcript("syn.jsonl", [command, reply("claude-fable-5-2"), reply("<synthetic>")])) is not None)
            check("no transcript, an unreadable one and an empty one allow the call",
                  call("") is None and call(os.path.join(td, "missing.jsonl")) is None and call(transcript("empty.jsonl", [])) is None)
            os.environ["ASD_MODEL_GUARD"] = "0"
            check("ASD_MODEL_GUARD=0 turns the guard off", call(bad) is None)
            os.environ.pop("ASD_MODEL_GUARD", None)
    finally:
        if saved is not None:
            os.environ["ASD_MODEL_GUARD"] = saved
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
