#!/usr/bin/env python3
"""Claude Code PreToolUse hook: refuse a sub-agent spawn the auto mode classifier cannot judge.

In auto mode Claude Code classifies the task a spawn delegates, before the
sub-agent starts, and it sees the spawn prompt — never the files the prompt
points at. The recorded Claude Code runs of 2026-10-05..10 spawned this
plugin's agents with pointer prompts ("your complete payload is the file
<path>; read it whole first; every field binds you"), the
PAYLOAD_FILE form; 22 of ~120 spawns were denied as [Auto-Mode Bypass] or
[Data Exfiltration], and the identical prompt passed on another try. A
prompt that hands all authority to an unseen file is what an injection
looks like, so the verdict is a coin toss. A prompt that carries its fields
is a task the classifier can read — so under Claude Code the payload is
pasted, and this hook is the mechanism that keeps it so.

It denies, with a reason the orchestrator reads, a spawn of one of this
plugin's agents whose prompt:

- is a pointer — it names a payload file (`PAYLOAD_FILE:`, or a path under
  `.agent-staging/`) and does not also carry the payload: at least
  MIN_PASTED_FIELDS `FIELD_NAME:` lines of its own, or a body that hashes to
  the `PAYLOAD_SHA256:` it states (what `compose_payloads.py --emit-prompt`
  prints). A pointer with a stub field or two beside it is still a pointer;
- points into a Claude Code scratchpad (`/private/tmp/claude-…`,
  `/tmp/claude-…`): a session-private temp path is where exfiltration
  stages data, and a payload belongs under `<worktree>/.agent-staging/`;
- carries a secret-shaped value — credentials in a URL, or a
  `…TOKEN/SECRET/PASSWORD/API_KEY=<literal>` assignment: name the file or
  script that sets it instead;
- carries an unexpanded `@@TOKEN@@` template placeholder (LRN-0136: the prompt
  is the one text check_payload.py never reads, pasted from the src file
  instead of the substituted final);
- tells the agent to skip the commit hook with `--no-verify` (LRN-0088: only
  the orchestrator skips it; a line that forbids it passes).

A `SendMessage` that resumes an agent (LRN-0089) is judged by the same rules
except the pointer one: a resume message carries a correction, not a payload.

A launch of the plugin's workflows (phase4-wave, phase7-review) is the one
place a pointer is the form: the user approves the launch, its spawns are not
classified one by one, and a pasted wave made args too large to approve (a
340 KB wave could not be shown, so it could not be approved). Each item
carries `payloadPath` and `payloadSha256`, and this hook denies the launch
when an item:

- pastes a `prompt` instead;
- names a payload outside `.agent-staging/`, or in a scratchpad, or one that
  does not exist or does not hash to its `payloadSha256`;
- names a payload that carries a scratchpad path or a secret-shaped value.

A launch whose `args` name a wave `manifest` instead of items has the payload of every manifest row checked the same
way, and is denied when the manifest cannot be read or parsed.

It also denies a workflow script of its own — inline, or by a scriptPath
outside the plugin's workflows/ — that spawns this plugin's agents with a
payload built in: call the plugin's workflow by name instead.

It also denies a spawn of one of this plugin's agents that passes a `model`
other than the one its agent file names (`sub-agents/<name>.md`): the file
sets the model, so a spawn omits `model`. The recorded runs spawned the Haiku
code-scout and stub-materialiser on Sonnet that way.

It never allows anything: a spawn it lets through still goes to the
classifier. Spawns of other agents are not its business.

# Configuration

    ASD_SPAWN_GUARD   0 turns it off (default on)

# Usage

    spawn_guard.py            read the hook input on stdin (Claude Code)
    spawn_guard.py --selftest

The hook fails open: unreadable input allows the call.

Exit code: always 0; the decision travels as JSON on stdout.

No third-party imports: this runs wherever python3 does.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from model_policy import FORBIDDEN_MODEL  # noqa: E402

PLUGIN = "agentic-software-development:"

FIELD_LINE = re.compile(r"^\s*([A-Z][A-Z0-9_]{2,}):", re.M)
POINTER_FIELDS = {"PAYLOAD_FILE", "PAYLOAD_SHA256"}
SHA_LINE = re.compile(r"^PAYLOAD_SHA256:\s*([0-9a-f]{64})\s*$", re.M)
MIN_PASTED_FIELDS = 4  # the smallest payload any agent takes has more
STAGED_PATH = re.compile(r"\.agent-staging/\S+")
SCRATCHPAD = re.compile(r"(?:/private)?/tmp/claude-\d+/")
URL_CREDENTIALS = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@<>$]+:[^/\s@<>$]+@")
TEMPLATE_TOKEN = re.compile(r"@@[A-Z][A-Z0-9_]*@@")
NO_VERIFY = re.compile(r"(?<![\w-])--no-verify\b")
NEGATED = re.compile(r"\b(never|not|don't|do not|no|without)\b", re.I)
SECRET_ASSIGNMENT = re.compile(
    r"\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|APIKEY)\s*=\s*(?![<$\"'{(])[^\s\"']{8,}"
)


def carries_payload(prompt: str) -> bool:
    """True when the prompt holds the payload itself: enough field lines, or a
    stated PAYLOAD_SHA256 that some run of whole lines before it hashes to (the
    task statement above the payload is the only thing that may differ)."""
    if len(set(FIELD_LINE.findall(prompt)) - POINTER_FIELDS) >= MIN_PASTED_FIELDS:
        return True
    match = SHA_LINE.search(prompt)
    if not match:
        return False
    lines = prompt[: match.start()].splitlines(keepends=True)
    return any(
        hashlib.sha256("".join(lines[n:]).encode("utf-8")).hexdigest() == match.group(1)
        for n in range(len(lines))
    )


def problems(prompt: str, resume: bool = False) -> list[str]:
    """What is wrong with a spawn prompt; `resume` is a message to a running agent (LRN-0089),
    which is a payload too but has no pointer form, so the pointer check is skipped."""
    found: list[str] = []
    if not resume and ("PAYLOAD_FILE" in prompt or STAGED_PATH.search(prompt)) and not carries_payload(prompt):
        found.append(
            "the prompt points at a payload file without carrying the payload. Under Claude "
            "Code the auto mode classifier judges the spawn by its prompt alone and cannot see "
            "the file, so a pointer reads as handing authority to unseen content. Read the "
            "linted final and paste its fields into the prompt verbatim (one `FIELD: value` "
            "per line, as the skeleton has them), with a one-line task statement above them; "
            "files the payload names (contract, criteria, samples) stay paths. When the "
            "final is over the read guard's 20 KB whole-read limit, recompose it: "
            "compose_payloads.py stages the large fields (CONTRACT, CRS, ...) as absolute "
            "paths under <worktree>/.agent-staging/contract-support/ with a read-it-whole "
            "note and keeps the small fields pasted — that staged form passes this guard"
        )
    if SCRATCHPAD.search(prompt):
        found.append(
            "the prompt names a path in a Claude Code scratchpad (/private/tmp/claude-…). "
            "Stage the payload and any file the agent must read under "
            "<worktree>/.agent-staging/ and name that path"
        )
    if URL_CREDENTIALS.search(prompt) or SECRET_ASSIGNMENT.search(prompt):
        found.append(
            "the prompt carries a secret-shaped value (credentials in a URL, or a "
            "TOKEN/SECRET/PASSWORD/API_KEY assignment). Name the file or script that sets it "
            "(e.g. the repo's env script) and let the agent's command read it there"
        )
    if TEMPLATE_TOKEN.search(prompt):
        found.append(
            "the prompt carries an unexpanded template placeholder (%s): it was pasted from the "
            "src file, not the substituted final under .agent-staging/payloads/. Re-read the final "
            "in this turn and paste that" % TEMPLATE_TOKEN.search(prompt).group(0)
        )
    for line in prompt.splitlines():
        hit = NO_VERIFY.search(line)
        if hit and not NEGATED.search(line[: hit.start()]):
            found.append(
                "the prompt tells the agent to skip the commit hook (--no-verify): only the "
                "orchestrator skips it, never a payload or resume message (LRN-0088)"
            )
            break
    return found


PLUGIN_WORKFLOWS = ("phase4-wave", "phase7-review")
SCRIPT_PAYLOAD_CHARS = 20_000  # the plugin's own workflows are under 12 KB with no payload in them


def plugin_workflow(tool_input: dict) -> bool:
    name = str(tool_input.get("name", ""))
    path = str(tool_input.get("scriptPath", ""))
    return any(name in (wf, PLUGIN + wf) or path.endswith("/workflows/" + wf + ".js") for wf in PLUGIN_WORKFLOWS)


def payload_problems(label: str, path: str, sha: str) -> list[str]:
    """One workflow item's payload file: staged, present, at its hash, and clean."""
    where = f"item {label}: "
    if not path or not sha:
        return [where + "payloadPath and payloadSha256 are required (the linted final and its hash)"]
    if SCRATCHPAD.search(path) or ".agent-staging/" not in path:
        return [where + f"the payload {path} must be a linted final under <worktree>/.agent-staging/"]
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as err:
        return [where + f"cannot read the payload {path} ({err.strerror})"]
    now = hashlib.sha256(data).hexdigest()
    if not now.startswith(sha.lower()):
        return [where + f"{path} hashes to {now[:12]}, not the stated {sha[:12]}: re-lint the final and pass its current hash"]
    return [where + p for p in problems(data.decode("utf-8", "replace")) if not p.startswith("the prompt points")]


def manifest_items(manifest: str, root: str) -> list[dict]:
    """The label, payload path and hash of each spawn a manifest names (scripts/prepare_wave.py --emit-args), so
    the launch checks the same files as one with explicit items. Raises when the manifest cannot be read or parsed."""
    root = root or manifest.partition("/.agent-staging/")[0]
    with open(os.path.join(root, manifest), encoding="utf-8") as fh:
        text = fh.read()
    if text.lstrip()[:1] in ("[", "{"):
        given = json.loads(text)
        items = given.get("items") if isinstance(given, dict) else given
        if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
            raise ValueError("it holds no item array")
        return items
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import prepare_wave  # noqa: PLC0415
    items = []
    for row in prepare_wave.parse_manifest(text):
        path = os.path.join(root, row["payload"])
        try:
            with open(path, "rb") as fh:
                sha = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            sha = "unreadable"
        items.append({"label": row.get("label") or os.path.basename(path), "payloadPath": path, "payloadSha256": sha})
    return items


def workflow_problems(tool_input: dict) -> list[str]:
    """A Workflow launch: the plugin's own workflows take payload files, checked here before
    the launch; any other script that spawns this plugin's agents must not carry a payload."""
    if plugin_workflow(tool_input):
        args = tool_input.get("args")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                pass
        items = args.get("items") if isinstance(args, dict) else args
        if isinstance(args, dict) and isinstance(args.get("manifest"), str) and not items:
            try:
                items = manifest_items(args["manifest"], str(args.get("root") or ""))
            except Exception as err:  # closed, unlike the rest of the hook: nothing would be checked
                return [f"cannot read the manifest {args['manifest']} ({err}), so its payloads cannot be checked: "
                        "name a readable manifest (absolute, or relative to `root`)"]
        found: list[str] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "?"))
            if "prompt" in item:
                found.append(
                    f"item {label}: a pasted prompt — pass payloadPath and payloadSha256 instead "
                    "(the agent reads the file; args stay small enough to approve)"
                )
                continue
            found += payload_problems(label, str(item.get("payloadPath", "")), str(item.get("payloadSha256", "")))
        return found
    script = str(tool_input.get("script", ""))
    path = str(tool_input.get("scriptPath", ""))
    if not script and path:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                script = fh.read()
        except OSError:
            return []
    if PLUGIN not in script:
        return []
    if len(script) > SCRIPT_PAYLOAD_CHARS or carries_payload(script):
        return [
            f"this workflow script ({len(script)} characters) spawns {PLUGIN.rstrip(':')} agents with a "
            "payload built in. A script that size cannot be shown, so the launch cannot be approved, and "
            "a copy of the plugin's workflow escapes its checks. Call the plugin's workflow by name "
            f"({PLUGIN}phase4-wave or {PLUGIN}phase7-review) with payloadPath and payloadSha256 per item"
        ]
    return []


AGENTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "sub-agents")
MODEL_LINE = re.compile(r"^model:\s*(\S+)\s*$", re.M)


def file_model(agent: str) -> str | None:
    """The model a plugin agent's file names, or None when there is no such file or line."""
    try:
        with open(os.path.join(AGENTS_DIR, agent + ".md"), encoding="utf-8") as fh:
            head = fh.read().split("\n---", 2)
    except OSError:
        return None
    match = MODEL_LINE.search(head[1] if len(head) > 1 and head[0].strip() == "---" else head[0])
    return match.group(1) if match else None


def model_problems(tool_input: dict) -> list[str]:
    asked = str(tool_input.get("model", "") or "").strip()
    agent = str(tool_input.get("subagent_type", ""))[len(PLUGIN):]
    want = file_model(agent)
    if not asked or not want or asked == want:
        return []
    return [
        f"the spawn passes model {asked!r}, but {agent}'s agent file names {want!r}. The agent file sets "
        "the model: omit `model` from the spawn"
    ]


def decide(event: dict) -> dict | None:
    """The hook output for one PreToolUse event, or None to let it through."""
    if os.environ.get("ASD_SPAWN_GUARD", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    tool_input = event.get("tool_input") or {}
    # No agent, of this plugin or any other, runs on Fable: it costs 2.5x Opus and the pipeline never needs it.
    if event.get("tool_name") in ("Agent", "Task", "Workflow") and FORBIDDEN_MODEL.search(json.dumps(tool_input.get("model", "")) + (json.dumps(tool_input.get("script", "")) if event.get("tool_name") == "Workflow" else "")):
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "spawn guard: no agent runs on Fable. Orchestrators run on Opus, sub-agents on Sonnet or Haiku; drop the model or name one of those."}}
    if event.get("tool_name") == "Workflow":
        found = workflow_problems(tool_input)
    elif event.get("tool_name") == "SendMessage":
        # LRN-0089: a resume message is a payload and the payload rules bind it. The checks that need
        # no skeleton (scratchpad path, secret, template token, --no-verify) run on its text.
        message = tool_input.get("message")
        found = ["a resume message " + f for f in problems(message, resume=True)] if isinstance(message, str) else []
    elif event.get("tool_name") in ("Agent", "Task"):
        if not str(tool_input.get("subagent_type", "")).startswith(PLUGIN):
            return None
        found = model_problems(tool_input) + problems(str(tool_input.get("prompt", "")))
    else:
        return None
    if not found:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "spawn guard: " + "; and ".join(found) + ". Fix the prompt and spawn again.",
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

    def spawn(prompt: str, agent: str = PLUGIN + "reviewer", tool: str = "Agent") -> dict | None:
        return decide({"tool_name": tool, "tool_input": {"subagent_type": agent, "prompt": prompt}})

    os.environ.pop("ASD_SPAWN_GUARD", None)
    recorded = (
        "Your complete payload is the file /Users/x/repo-W-093/.agent-staging/payloads/rv-architecture.md. "
        "Read it whole first. Its fields — LENS, WORKTREE_DIR, SCOPE — bind you."
    )
    check("a recorded pointer prompt is denied", bool(spawn(recorded)))
    check("the two-line PAYLOAD_FILE form is denied",
          bool(spawn("PAYLOAD_FILE: /r/.agent-staging/p.md\nPAYLOAD_SHA256: abc")))
    pasted = (
        "Review the merged implementation through one lens.\n"
        "LENS: architecture\nWORKTREE_DIR: /Users/x/repo-W-093\n"
        "CONTRACT: /Users/x/repo-W-093/.agent-staging/contract/llm.rs\nROUND: 1\n"
    )
    check("a pasted payload naming staged files passes", spawn(pasted) is None)
    check("a pointer plus one stub field is denied",
          bool(spawn("PAYLOAD_FILE: /r/.agent-staging/p.md\nLENS: style\nPAYLOAD_SHA256: abc")))
    def resume(message: str) -> dict | None:
        return decide({"tool_name": "SendMessage", "tool_input": {"to": "a1", "message": message}})

    check("LRN-0089: a resume message that skips the hook is denied",
          "resume message" in resume("Retry, then git commit --no-verify")["hookSpecificOutput"]["permissionDecisionReason"])
    check("LRN-0089: a resume message naming a scratchpad path is denied",
          bool(resume("Read /private/tmp/claude-501/x/notes.md first")))
    check("LRN-0089: a resume message carrying a secret assignment is denied",
          bool(resume("export API_KEY=abcd1234efgh then rerun")))
    check("LRN-0089: a plain resume message passes", resume("The suite failed on case 3; fix it and rerun.") is None)
    check("LRN-0089: a resume message that forbids the skip passes", resume("Never use --no-verify here.") is None)
    check("LRN-0089: a resume message naming a staged file is no pointer problem",
          resume("Continue; the new contract is /r/.agent-staging/contract/a.rs") is None)
    check("a pointer prompt with three stub fields is denied",
          bool(spawn("Payload at /r/.agent-staging/p.md\nLENS: style\nROUND: 1\nWORKTREE_DIR: /r\n")))
    full = "".join("%s: %s\n" % kv for kv in (
        ("LENS", "style"), ("WORKTREE_DIR", "/r"), ("SCOPE", "a.rs"),
        ("CONTRACT", "/r/.agent-staging/contract/a.rs"), ("ROUND", "1")))
    check("a full paste that also names its payload file is allowed",
          spawn("PAYLOAD_FILE: /r/.agent-staging/p.md\n" + full) is None)
    emitted = full + "PAYLOAD_SHA256: " + hashlib.sha256(full.encode()).hexdigest() + "\n"
    check("the --emit-prompt shape is allowed", spawn(emitted) is None)
    check("the --emit-prompt shape under a task line is allowed", spawn("Review the code.\n" + emitted) is None)
    short = "LENS: style\nROUND: 1\n"
    shorthash = "PAYLOAD_SHA256: " + hashlib.sha256(short.encode()).hexdigest() + "\n"
    check("a short payload that hashes to its stated PAYLOAD_SHA256 is allowed",
          spawn("See /r/.agent-staging/p.md\n" + short + shorthash) is None)
    check("a stated PAYLOAD_SHA256 the body does not match is denied",
          bool(spawn("See /r/.agent-staging/p.md\n" + short + "PAYLOAD_SHA256: " + "0" * 64 + "\n")))
    scratch = pasted + "CONTEXT_DOCS: /private/tmp/claude-501/-Users-x/abc/scratchpad/rev/architecture.md\n"
    check("a scratchpad path is denied", bool(spawn(scratch)))
    check("credentials in a URL are denied",
          bool(spawn(pasted + "HARNESS: DATABASE_URL=postgres://app:hunter22@localhost/db\n")))
    check("a token literal is denied", bool(spawn(pasted + "HOOKS: GH_TOKEN=ghp_abcdefghijklmnop\n")))
    check("a named env variable without a value passes",
          spawn(pasted + "HARNESS: DATABASE_URL comes from deploy/host/test-env.sh\n") is None)
    check("a placeholder assignment passes", spawn(pasted + "HOOKS: API_KEY=<from the env file>\n") is None)
    check("a placeholder URL passes", spawn(pasted + "HARNESS: postgres://<user>:<pass>@host/db\n") is None)
    check("LRN-0136: an unexpanded @@TOKEN@@ is denied", bool(spawn(pasted + "FIXTURES: @@FIXTURES@@\n")))
    check("LRN-0136: expanded fields pass", spawn(pasted + "FIXTURES: FlushQueue()\n") is None)
    check("LRN-0088: a --no-verify instruction is denied",
          bool(spawn(pasted + "HOOKS: commit with git commit --no-verify\n")))
    check("LRN-0088: a line that forbids it passes", spawn(pasted + "HOOKS: never use --no-verify\n") is None)
    check("other agents are not its business", spawn(recorded, agent="Explore") is None)
    check("other tools are not its business", spawn(recorded, tool="Bash") is None)

    def launch(items, name: str = PLUGIN + "phase4-wave", wrap: bool = False) -> dict | None:
        args = {"pluginRoot": "/p", "items": items} if wrap else items
        return decide({"tool_name": "Workflow", "tool_input": {"name": name, "args": args}})

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, "wt", ".agent-staging", "payloads")
        os.makedirs(staged)
        good = os.path.join(staged, "P1.md")
        with open(good, "w", encoding="utf-8") as fh:
            fh.write(pasted)
        good_sha = hashlib.sha256(pasted.encode()).hexdigest()
        item = {"label": "P1", "payloadPath": good, "payloadSha256": good_sha}
        check("a workflow wave of staged payload files passes", launch([item]) is None)
        check("a hash prefix is enough", launch([dict(item, payloadSha256=good_sha[:16])]) is None)
        out = launch([item, {"label": "P2", "prompt": pasted}])
        check("a pasted prompt in a wave is denied, naming the item",
              bool(out) and "item P2: a pasted prompt" in out["hookSpecificOutput"]["permissionDecisionReason"])
        check("a stale hash is denied", bool(launch([dict(item, payloadSha256="0" * 64)])))
        check("a missing hash is denied", bool(launch([{"label": "P1", "payloadPath": good}])))
        check("a payload outside .agent-staging is denied",
              bool(launch([dict(item, payloadPath=os.path.join(tmp, "P1.md"))])))
        check("a missing payload file is denied", bool(launch([dict(item, payloadPath=os.path.join(staged, "nope.md"))])))
        secret = os.path.join(staged, "P3.md")
        body = pasted + "HOOKS: GH_TOKEN=ghp_abcdefghijklmnop\n"
        with open(secret, "w", encoding="utf-8") as fh:
            fh.write(body)
        check("a payload carrying a secret is denied",
              bool(launch([{"label": "P3", "payloadPath": secret, "payloadSha256": hashlib.sha256(body.encode()).hexdigest()}])))
        check("the object form of a wave's args is checked too", bool(launch([{"label": "P2", "prompt": pasted}], wrap=True)))
        check("a scriptPath launch of the plugin workflow is checked",
              bool(decide({"tool_name": "Workflow", "tool_input": {
                  "scriptPath": "/c/1.9.0/workflows/phase4-wave.js", "args": [{"label": "P2", "prompt": pasted}]}})))
        def manifest_launch(body: str, **extra: str) -> dict | None:
            path = os.path.join(tmp, "wt", ".agent-staging", "wave.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            return decide({"tool_name": "Workflow", "tool_input": {
                "name": PLUGIN + "phase4-wave", "args": {"manifest": path, "pluginRoot": "/p", **extra}}})

        check("a manifest launch of staged payloads passes", manifest_launch(f"kind=implementer payload={good}\n") is None)
        check("a manifest launch checks each payload for a secret",
              bool(manifest_launch(f"kind=implementer payload={good}\nkind=implementer payload={secret}\n")))
        check("a manifest launch checks a payload path relative to root",
              bool(manifest_launch("kind=implementer payload=nope.md\n", root=tmp)))
        check("a manifest that is a json args file is checked",
              bool(manifest_launch('[{"label": "P3", "payloadPath": "%s", "payloadSha256": "%s"}]' % (good, "0" * 64))))
        for name, body in (("that does not parse", "bogus\n"), ("that names no spawn", "# none\n"), ("that is broken json", "[{\n")):
            out = manifest_launch(body)
            check(f"a manifest {name} is denied", bool(out) and "cannot be checked" in out["hookSpecificOutput"]["permissionDecisionReason"])
        check("a missing manifest is denied", bool(decide({"tool_name": "Workflow", "tool_input": {
            "name": PLUGIN + "phase4-wave", "args": {"manifest": os.path.join(tmp, "none.txt"), "pluginRoot": "/p"}}})))
        for falsy in (0, False, "", None):
            args = {"manifest": os.path.join(tmp, "wt", ".agent-staging", "wave.txt"), "pluginRoot": "/p", "items": falsy}
            with open(args["manifest"], "w", encoding="utf-8") as fh:
                fh.write(f"kind=implementer payload={secret}\n")
            check(f"items {falsy!r} beside a manifest still checks the manifest",
                  bool(decide({"tool_name": "Workflow", "tool_input": {"name": PLUGIN + "phase4-wave", "args": args}})))
        check("the review workflow is checked", bool(launch([{"label": "r1", "prompt": pasted}], name=PLUGIN + "phase7-review")))
        generated = os.path.join(tmp, "wave1.js")
        with open(generated, "w", encoding="utf-8") as fh:
            fh.write("const items = [{agentType: '" + PLUGIN + "implementer', prompt: `" + "x" * 30000 + "`}]\n")
        out = decide({"tool_name": "Workflow", "tool_input": {"scriptPath": generated}})
        check("a generated script with a payload built in is denied (the W-075 launch)",
              bool(out) and "by name" in out["hookSpecificOutput"]["permissionDecisionReason"])
        check("an inline script with a pasted payload is denied",
              bool(decide({"tool_name": "Workflow", "tool_input": {"script": "agent(`" + full + "`, {agentType: '" + PLUGIN + "reviewer'})"}})))
        check("a small script that spawns a plugin agent with no payload passes",
              decide({"tool_name": "Workflow", "tool_input": {"script": "await agent('read README', {agentType: '" + PLUGIN + "reviewer'})"}}) is None)
        check("other workflows are not its business",
              decide({"tool_name": "Workflow", "tool_input": {"name": "my-sweep", "args": [{"label": "x", "prompt": recorded}]}}) is None)
    def spawn_as(agent: str, model: str | None) -> dict | None:
        tool_input = {"subagent_type": PLUGIN + agent, "prompt": pasted}
        if model is not None:
            tool_input["model"] = model
        return decide({"tool_name": "Agent", "tool_input": tool_input})

    check("the agent files are found", file_model("code-scout") == "haiku" and file_model("implementer") == "sonnet")
    out = spawn_as("code-scout", "sonnet")
    check("a spawn overriding the file's model is denied (code-scout on sonnet)",
          bool(out) and "omit `model`" in out["hookSpecificOutput"]["permissionDecisionReason"])
    check("a spawn naming the file's own model passes", spawn_as("code-scout", "haiku") is None)
    check("a spawn without a model passes", spawn_as("implementer", None) is None)
    check("an agent with no file is not judged on its model", spawn_as("nonexistent", "opus") is None)
    fab = decide({"tool_name": "Agent", "tool_input": {"subagent_type": "general-purpose", "model": "claude-fable-5-1", "prompt": "x"}})
    check("no agent runs on Fable, whoever's", fab is not None and "Fable" in fab["hookSpecificOutput"]["permissionDecisionReason"])
    wf = decide({"tool_name": "Workflow", "tool_input": {"script": "agent('x', {model: 'fable'})"}})
    check("no workflow agent runs on Fable", wf is not None)
    check("the legacy Task name is covered", bool(spawn(recorded, tool="Task")))
    reason = spawn(recorded)["hookSpecificOutput"]["permissionDecisionReason"]
    check("the reason says how to fix it", "paste" in reason)
    os.environ["ASD_SPAWN_GUARD"] = "0"
    check("ASD_SPAWN_GUARD=0 turns it off", spawn(recorded) is None)
    os.environ.pop("ASD_SPAWN_GUARD", None)
    for item in failures:
        print("SELFTEST FAIL  " + item)
    print(f"selftest: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
