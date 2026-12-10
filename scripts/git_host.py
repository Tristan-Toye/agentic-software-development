#!/usr/bin/env python3
"""The one door to the git host (pull requests and CI): GitHub by default, Bitbucket Cloud when the profile says so.

The pipeline speaks ONE vocabulary to its git host: the subset of the `gh` command line listed under "Vocabulary".
Which host answers is a repository fact, stated once in the profile:

    "delivery": {"host": "github" | "bitbucket", "token_file": "<path>", "token_var": "<NAME>"}

  github     (default) the call is handed to `gh` unchanged.
  bitbucket  the call is translated to the Bitbucket Cloud REST API (2.0) and answered in gh's shapes: the same
             `--json` field names, the same check buckets, the same exit codes. Workspace and repository come from the
             `origin` remote (or `--repo workspace/slug`). The token: `delivery.token_file` (`~` expanded), read at
             call time and never printed or put on a command line; when `delivery.token_var` is set the file is a
             `KEY=value` file and that key is the token, otherwise the whole file is the token. With no token file,
             the environment variable `BITBUCKET_TOKEN`.

Use from a script:  `git_host.command(root)` is the argv prefix to run instead of `["gh"]` (`ASD_GH_BIN` still
replaces it in tests). Use from a shell or an agent: `python3 scripts/git_host.py pr view 12 --json state`.

Vocabulary (Bitbucket backend; anything else exits 2 with `git_host: not supported on bitbucket: ...`, never a guess):
  pr view <number|branch> [--json FIELDS] [--jq EXPR]
  pr list [--head B] [--base B] [--state open|closed|merged|all] [--limit N] [--json FIELDS] [--jq EXPR]
  pr create --title T (--body B | --body-file F) [--base B] [--head B] [--draft]        prints the PR's URL
  pr edit <number|branch> [--title T] [--body B | --body-file F] [--base B]
  pr ready <number|branch> [--undo]   pr close <number|branch> [--comment C] [--delete-branch]
  pr comment <number|branch> (--body B | --body-file F)
  pr merge <number|branch> [--merge|--squash|--rebase] [--delete-branch] [--match-head-commit SHA] [--subject S] [--body B]
  pr checks <number|branch> [--json FIELDS]      one check per pipeline step of the PR's head commit
  run list [--branch B] [--commit SHA] [--status S] [--limit N] [--json FIELDS] [--jq EXPR]
  run view <build number> [--json FIELDS] [--jq EXPR] [--job STEP] [--log | --log-failed]
  run rerun <build number> [--failed]            starts a new pipeline on the same target (Bitbucket re-runs whole pipelines)
  ci start --pr <number>                          adapter verb: start the pull-request pipeline of a PR's head
  auth status
PR `--json` fields: number, title, body, state, isDraft, url, headRefName, baseRefName, headRefOid, mergeable,
mergeStateStatus, mergedAt, mergeCommit, createdAt, files, comments, statusCheckRollup, autoMergeRequest (always null).
Run fields: databaseId, status, conclusion, workflowName, name, headSha, headBranch, url, createdAt, jobs.
Not on Bitbucket: `pr reopen` (a declined PR cannot be reopened), `pr merge --auto`, `pr update-branch`, `api`, `stack`.

`--jq` takes the paths the pipeline uses: `.a.b`, `.[0].a`, `.[].a`, `length`.

    python3 scripts/git_host.py --host [--root DIR]     print the host in force
    python3 scripts/git_host.py --selftest
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import repo_profile  # noqa: E402

API = "https://api.bitbucket.org/2.0"
HOSTS = ("github", "bitbucket")
REMOTE_RE = re.compile(r"bitbucket\.org[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")


class HostError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


class Unsupported(HostError):
    def __init__(self, what: str):
        super().__init__(f"not supported on bitbucket: {what}", 2)


# ------------------------------------------------------------------ profile


def host(root: str = ".") -> str:
    """The git host of `root`: `delivery.host` of its profile."""
    return str(repo_profile.load(root).get("delivery", {}).get("host") or "github")


def command(root: str = ".") -> list[str]:
    """The argv prefix that speaks the gh vocabulary for `root`. `ASD_GH_BIN` (tests) wins."""
    fake = os.environ.get("ASD_GH_BIN")
    if fake:
        return shlex.split(fake)
    return ["gh"] if host(root) == "github" else [sys.executable, os.path.abspath(__file__)]


def rewrite(cmd: list[str], root: str = ".") -> list[str]:
    """`cmd` with a leading `gh` replaced by the host command of `root`; any other command unchanged."""
    return command(root) + cmd[1:] if cmd and cmd[0] == "gh" else cmd


def read_token(root: str) -> str:
    d = repo_profile.load(root).get("delivery", {})
    path, var = d.get("token_file"), d.get("token_var")
    if path:
        path = os.path.expanduser(path)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError) as err:
            raise HostError(f"cannot read delivery.token_file {path}: {type(err).__name__}") from None
        if not var:
            tok = text.strip()
        else:
            tok = ""
            for line in text.splitlines():
                key, sep, val = line.strip().partition("=")
                if sep and key.strip().removeprefix("export ").strip() == var:
                    tok = val.strip().strip("'\"")
            if not tok:
                raise HostError(f"delivery.token_file {path} has no {var}= line")
        if not tok:
            raise HostError(f"delivery.token_file {path} is empty")
        return tok
    tok = os.environ.get(var or "BITBUCKET_TOKEN", "").strip()
    if not tok:
        raise HostError("no Bitbucket token: set delivery.token_file (and delivery.token_var for a KEY=value file) "
                        "in the repository profile, or export BITBUCKET_TOKEN")
    return tok


def remote_slug(root: str) -> tuple[str, str]:
    p = subprocess.run(["git", "-C", root, "remote", "get-url", "origin"], capture_output=True, text=True, check=False)
    m = REMOTE_RE.search(p.stdout.strip())
    if not m:
        raise HostError(f"the origin remote ({p.stdout.strip() or 'none'}) is not a bitbucket.org repository; pass --repo workspace/slug")
    return m.group(1), m.group(2)


# --------------------------------------------------------------------- http


def curl_http(token: str):
    """An http(method, url, body=None, raw=False) -> (status, parsed JSON or text) over curl; the token goes in on stdin."""
    def http(method: str, url: str, body=None, raw: bool = False):
        # A raw read is a step log: Bitbucket serves it as octet-stream and answers 406 to "Accept: application/json".
        cfg = f'header = "Authorization: Bearer {token}"\nheader = "Accept: {"*/*" if raw else "application/json"}"\n'
        # --globoff: a pipeline or step id is `{uuid}`, which curl would otherwise expand as a glob and send without braces.
        cmd = ["curl", "-sS", "-L", "--globoff", "--max-time", "120", "-K", "-", "-X", method, "-w", "\n%{http_code}", url]
        if body is not None:
            cfg += 'header = "Content-Type: application/json"\n'
            cmd += ["--data-binary", json.dumps(body)]
        try:
            p = subprocess.run(cmd, input=cfg, capture_output=True, text=True, timeout=150)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise HostError(f"bitbucket: {method} {url}: {type(err).__name__}") from None
        if p.returncode != 0:
            raise HostError(f"bitbucket: {method} {url}: curl exit {p.returncode}: {p.stderr.strip()[:200]}")
        text, _, code = p.stdout.rpartition("\n")
        status = int(code) if code.isdigit() else 0
        if raw:
            return status, text
        try:
            return status, json.loads(text) if text.strip() else {}
        except ValueError:
            return status, {"error": {"message": text.strip()[:300]}}
    return http


def _msg(data) -> str:
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)[:300]
    return str(data)[:300]


class Bitbucket:
    def __init__(self, workspace: str, slug: str, http):
        self.ws, self.slug, self.http = workspace, slug, http
        self.base = f"{API}/repositories/{workspace}/{slug}"
        self.web = f"https://bitbucket.org/{workspace}/{slug}"

    # -- transport
    def call(self, method: str, path: str, body=None, ok=(200, 201, 202, 204), raw: bool = False):
        url = path if path.startswith("http") else self.base + path
        status, data = self.http(method, url, body, raw)
        if status not in ok:
            raise HostError(f"bitbucket: {method} {path.split('?')[0]}: HTTP {status}: {data[:300] if raw else _msg(data)}")
        return data

    def pages(self, path: str, limit: int) -> list[dict]:
        out: list[dict] = []
        url = path
        while url and len(out) < limit:
            data = self.call("GET", url)
            out += data.get("values", [])
            url = data.get("next")
        return out[:limit]

    # -- pull requests
    def pr_raw(self, ref: str) -> dict:
        if str(ref).isdigit():
            return self.call("GET", f"/pullrequests/{ref}")
        q = urllib.parse.quote(f'source.branch.name="{ref}"')
        rows = self.pages(f"/pullrequests?q={q}&state=OPEN&state=MERGED&state=DECLINED&state=SUPERSEDED&sort=-created_on&pagelen=20", 20)
        opened = [r for r in rows if r.get("state") == "OPEN"]
        if not (opened or rows):
            raise HostError(f'no pull requests found for branch "{ref}"')
        return (opened or rows)[0]

    def full_sha(self, short: str) -> str:
        return str(self.call("GET", f"/commit/{short}").get("hash") or short) if short else ""

    def conflicts(self, number) -> bool:
        rows = self.pages(f"/pullrequests/{number}/diffstat?pagelen=100", 2000)
        return any(r.get("status") == "merge conflict" for r in rows)

    def pr_fields(self, pr: dict, fields: list[str]) -> dict:
        number = pr.get("id")
        src, dst = pr.get("source") or {}, pr.get("destination") or {}
        state = {"OPEN": "OPEN", "MERGED": "MERGED"}.get(str(pr.get("state")), "CLOSED")
        want = set(fields)
        row: dict = {
            "number": number, "title": pr.get("title") or "", "body": pr.get("description") or "", "state": state,
            "isDraft": bool(pr.get("draft")), "url": ((pr.get("links") or {}).get("html") or {}).get("href") or f"{self.web}/pull-requests/{number}",
            "headRefName": (src.get("branch") or {}).get("name") or "", "baseRefName": (dst.get("branch") or {}).get("name") or "",
            "createdAt": pr.get("created_on"), "autoMergeRequest": None,
            "mergedAt": (pr.get("closed_on") or pr.get("updated_on")) if state == "MERGED" else None,
            "mergeCommit": {"oid": (pr.get("merge_commit") or {}).get("hash")} if pr.get("merge_commit") else None,
        }
        if "headRefOid" in want:
            row["headRefOid"] = self.full_sha((src.get("commit") or {}).get("hash") or "")
        if want & {"mergeable", "mergeStateStatus"}:
            if state != "OPEN":
                row["mergeable"], row["mergeStateStatus"] = "UNKNOWN", "UNKNOWN"
            elif self.conflicts(number):
                row["mergeable"], row["mergeStateStatus"] = "CONFLICTING", "DIRTY"
            else:
                row["mergeable"], row["mergeStateStatus"] = "MERGEABLE", "DRAFT" if row["isDraft"] else "CLEAN"
        if "files" in want:
            row["files"] = [{"path": ((r.get("new") or r.get("old") or {}).get("path")), "additions": r.get("lines_added") or 0,
                             "deletions": r.get("lines_removed") or 0}
                            for r in self.pages(f"/pullrequests/{number}/diffstat?pagelen=100", 5000)]
        if "comments" in want:
            row["comments"] = [{"body": (c.get("content") or {}).get("raw") or "", "createdAt": c.get("created_on"),
                                "author": {"login": (c.get("user") or {}).get("nickname") or (c.get("user") or {}).get("display_name") or ""},
                                "url": ((c.get("links") or {}).get("html") or {}).get("href") or ""}
                               for c in self.pages(f"/pullrequests/{number}/comments?pagelen=100", 1000) if not c.get("deleted")]
        if "statusCheckRollup" in want:
            row["statusCheckRollup"] = [
                {"__typename": "CheckRun", "name": c["name"], "workflowName": c["workflow"], "detailsUrl": c["link"],
                 "status": "COMPLETED" if c["bucket"] != "pending" else "IN_PROGRESS",
                 "conclusion": {"pass": "SUCCESS", "fail": "FAILURE", "cancel": "CANCELLED", "skipping": "SKIPPED"}.get(c["bucket"], "")}
                for c in self.checks((src.get("commit") or {}).get("hash") or "")]
        return {k: row.get(k) for k in fields} if fields else row

    # -- pipelines
    def pipelines(self, limit: int = 100) -> list[dict]:
        return self.pages(f"/pipelines/?sort=-created_on&pagelen={min(max(limit, 1), 100)}", limit)

    def pipeline(self, number: str) -> dict:
        return self.call("GET", f"/pipelines/{number}")

    @staticmethod
    def branch_of(p: dict) -> str:
        t = p.get("target") or {}
        return str(t.get("source") or t.get("ref_name") or "")

    def run_fields(self, p: dict, fields: list[str]) -> dict:
        t = p.get("target") or {}
        sel = t.get("selector") or {}
        status, conclusion = _state(p.get("state") or {})
        name = f"{sel.get('type') or 'default'}: {sel.get('pattern')}" if sel.get("pattern") else str(sel.get("type") or "default")
        row = {"databaseId": p.get("build_number"), "status": status, "conclusion": conclusion, "workflowName": name, "name": name,
               "headSha": (t.get("commit") or {}).get("hash") or "", "headBranch": self.branch_of(p),
               "url": f"{self.web}/pipelines/results/{p.get('build_number')}", "createdAt": p.get("created_on")}
        if "jobs" in fields:
            row["jobs"] = [{"databaseId": s.get("uuid"), "name": s.get("name") or "step", "status": _state(s.get("state") or {})[0],
                            "conclusion": _state(s.get("state") or {})[1], "url": self.step_link(p, s)} for s in self.steps(p)]
        return {k: row.get(k) for k in fields} if fields else row

    def steps(self, p: dict) -> list[dict]:
        return self.pages(f"/pipelines/{p.get('uuid')}/steps/?pagelen=100", 500)

    def step_link(self, p: dict, s: dict) -> str:
        return f"{self.web}/pipelines/results/{p.get('build_number')}/steps/{urllib.parse.quote(str(s.get('uuid')), safe='')}"

    def checks(self, sha: str) -> list[dict]:
        """One check per step of the newest pipeline of each selector that ran on `sha` (a prefix is enough)."""
        if not sha:
            return []
        newest: dict[str, dict] = {}
        for p in self.pipelines(100):
            h = str(((p.get("target") or {}).get("commit") or {}).get("hash") or "")
            if h and (h.startswith(sha) or sha.startswith(h)):
                sel = (p.get("target") or {}).get("selector") or {}
                newest.setdefault(f"{sel.get('type')}:{sel.get('pattern')}", p)
        out: list[dict] = []
        for p in newest.values():
            workflow = self.run_fields(p, ["workflowName"])["workflowName"]
            steps = self.steps(p)
            if not steps:
                status, conclusion = _state(p.get("state") or {})
                out.append({"name": workflow, "workflow": workflow, "link": f"{self.web}/pipelines/results/{p.get('build_number')}",
                            "bucket": _bucket(status, conclusion), "state": (conclusion or status).upper()})
            for s in steps:
                status, conclusion = _state(s.get("state") or {})
                out.append({"name": s.get("name") or "step", "workflow": workflow, "link": self.step_link(p, s),
                            "bucket": _bucket(status, conclusion), "state": (conclusion or status).upper()})
        return out

    def step_log(self, p: dict, step_uuid: str) -> str:
        status, text = self.http("GET", f"{self.base}/pipelines/{p.get('uuid')}/steps/{urllib.parse.quote(step_uuid, safe='')}/log", None, True)
        if status == 404:
            return ""
        if status != 200:
            raise HostError(f"bitbucket: step log: HTTP {status}: {text[:200]}")
        return text

    def start(self, target: dict) -> dict:
        return self.call("POST", "/pipelines/", {"target": target})


def _state(state: dict) -> tuple[str, str]:
    """A pipeline or step state -> gh's (status, conclusion)."""
    name = str(state.get("name") or "").upper()
    if name == "COMPLETED":
        result = str((state.get("result") or {}).get("name") or "").upper()
        return "completed", {"SUCCESSFUL": "success", "STOPPED": "cancelled", "NOT_RUN": "skipped"}.get(result, "failure")
    return ("queued", "") if name in ("PENDING", "READY", "") else ("in_progress", "")


def _bucket(status: str, conclusion: str) -> str:
    if status != "completed":
        return "pending"
    return {"success": "pass", "cancelled": "cancel", "skipped": "skipping"}.get(conclusion, "fail")


# ---------------------------------------------------------------------- cli


def jq(data, expr: str):
    expr = expr.strip()
    if expr == "length":
        return len(data)
    cur = [data]
    spread = False
    for tok in re.findall(r"\[\d*\]|[A-Za-z_][A-Za-z0-9_]*", expr):
        if tok == "[]":
            cur, spread = [x for c in cur for x in (c or [])], True
        elif tok.startswith("["):
            cur = [c[int(tok[1:-1])] if isinstance(c, list) and len(c) > int(tok[1:-1]) else None for c in cur]
        else:
            cur = [c.get(tok) if isinstance(c, dict) else None for c in cur]
    if re.sub(r"\[\d*\]|[A-Za-z_][A-Za-z0-9_]*|\.", "", expr):
        raise Unsupported(f"--jq {expr!r} (paths only: .a.b, .[0].a, .[].a, length)")
    return cur if spread else cur[0]


def emit(data, fields_given: bool, expr: str | None) -> None:
    if expr:
        got = jq(data, expr)
        for item in got if isinstance(got, list) and "[]" in expr else [got]:
            print(item if isinstance(item, str) else json.dumps(item))
    elif fields_given:
        print(json.dumps(data))


class Args:
    """gh-style argv: positionals, `--flag value`, `--flag=value` and bare switches."""
    SWITCHES = {"--draft", "--delete-branch", "--merge", "--squash", "--rebase", "--auto", "--failed", "--log", "--log-failed",
                "--admin", "--watch", "--fill", "--undo"}

    def __init__(self, argv: list[str]):
        self.pos: list[str] = []
        self.opt: dict[str, str] = {}
        self.sw: set[str] = set()
        short = {"-R": "--repo", "-B": "--base", "-H": "--head", "-t": "--title", "-b": "--body", "-F": "--body-file",
                 "-L": "--limit", "-q": "--jq", "-s": "--state", "-d": "--delete-branch"}
        i = 0
        while i < len(argv):
            a = short.get(argv[i], argv[i])
            if a.startswith("--") and "=" in a:
                k, _, v = a.partition("=")
                self.opt[k] = v
            elif a in self.SWITCHES:
                self.sw.add(a)
            elif a.startswith("--"):
                if i + 1 >= len(argv):
                    raise HostError(f"{a} needs a value", 2)
                self.opt[a] = argv[i + 1]
                i += 1
            else:
                self.pos.append(a)
            i += 1

    def fields(self) -> list[str]:
        return [f for f in self.opt.get("--json", "").split(",") if f]

    def body(self) -> str | None:
        if "--body-file" in self.opt:
            path = self.opt["--body-file"]
            return sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
        return self.opt.get("--body")


def current_branch(root: str) -> str:
    p = subprocess.run(["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=False)
    return p.stdout.strip()


def cmd_pr(bb: Bitbucket, verb: str, a: Args, root: str) -> int:
    fields = a.fields()
    if verb == "list":
        state = a.opt.get("--state", "open")
        states = {"open": ["OPEN"], "merged": ["MERGED"], "closed": ["DECLINED", "SUPERSEDED"],
                  "all": ["OPEN", "MERGED", "DECLINED", "SUPERSEDED"]}.get(state)
        if not states:
            raise HostError(f"pr list --state {state}: open, closed, merged or all", 2)
        clauses = [f'source.branch.name="{a.opt["--head"]}"'] if "--head" in a.opt else []
        clauses += [f'destination.branch.name="{a.opt["--base"]}"'] if "--base" in a.opt else []
        query = "".join(f"&state={s}" for s in states) + (f"&q={urllib.parse.quote(' AND '.join(clauses))}" if clauses else "")
        limit = int(a.opt.get("--limit", "30"))
        rows = bb.pages(f"/pullrequests?sort=-created_on&pagelen={min(limit, 50)}{query}", limit)
        data = [bb.pr_fields(r, fields) for r in rows]
        if fields or "--jq" in a.opt:
            emit(data, bool(fields), a.opt.get("--jq"))
        else:
            for r in data:
                print(f"{r['number']}\t{r['title']}\t{r['headRefName']}\t{r['state']}")
        return 0
    if verb == "create":
        title, body = a.opt.get("--title"), a.body()
        if not title:
            raise HostError("pr create needs --title (and --body or --body-file); --fill is not supported on bitbucket", 2)
        head = a.opt.get("--head") or current_branch(root)
        payload = {"title": title, "description": body or "", "source": {"branch": {"name": head}}, "draft": "--draft" in a.sw}
        if "--base" in a.opt:
            payload["destination"] = {"branch": {"name": a.opt["--base"]}}
        pr = bb.call("POST", "/pullrequests", payload)
        print(bb.pr_fields(pr, ["url"])["url"])
        return 0
    ref = a.pos[0] if a.pos else current_branch(root)
    if verb == "reopen":
        raise Unsupported("pr reopen (a declined pull request cannot be reopened; to start CI again use `ci start --pr N`)")
    if verb == "update-branch":
        raise Unsupported("pr update-branch (merge the base into the branch and push)")
    pr = bb.pr_raw(ref)
    number = pr["id"]
    if verb == "view":
        data = bb.pr_fields(pr, fields)
        if fields or "--jq" in a.opt:
            emit(data, bool(fields), a.opt.get("--jq"))
        else:
            print(f"#{data['number']} {data['title']}\n{data['state']}{' (draft)' if data['isDraft'] else ''}  "
                  f"{data['headRefName']} -> {data['baseRefName']}\n{data['url']}\n\n{data['body']}")
        return 0
    if verb in ("edit", "ready"):
        payload: dict = {"title": a.opt.get("--title") or pr.get("title")}
        body = a.body() if verb == "edit" else None
        if body is not None:
            payload["description"] = body
        if verb == "edit" and "--base" in a.opt:
            payload["destination"] = {"branch": {"name": a.opt["--base"]}}
        if verb == "ready":
            payload["draft"] = "--undo" in a.sw
        out = bb.call("PUT", f"/pullrequests/{number}", payload)
        print(bb.pr_fields(out, ["url"])["url"])
        return 0
    if verb == "comment":
        body = a.body()
        if not body:
            raise HostError("pr comment needs --body or --body-file", 2)
        bb.call("POST", f"/pullrequests/{number}/comments", {"content": {"raw": body}})
        return 0
    if verb == "close":
        if a.opt.get("--comment"):
            bb.call("POST", f"/pullrequests/{number}/comments", {"content": {"raw": a.opt["--comment"]}})
        bb.call("POST", f"/pullrequests/{number}/decline")
        if "--delete-branch" in a.sw:
            branch = ((pr.get("source") or {}).get("branch") or {}).get("name") or ""
            bb.call("DELETE", f"/refs/branches/{urllib.parse.quote(branch, safe='')}", ok=(204, 404))
        return 0
    if verb == "merge":
        if "--auto" in a.sw:
            raise Unsupported("pr merge --auto (wait for the checks, then merge)")
        want = a.opt.get("--match-head-commit")
        if want:
            head = bb.full_sha(((pr.get("source") or {}).get("commit") or {}).get("hash") or "")
            if not (head.startswith(want) or want.startswith(head)):
                raise HostError(f"pull request #{number} head {head[:12]} does not match --match-head-commit {want[:12]}")
        strategy = "squash" if "--squash" in a.sw else "rebase_fast_forward" if "--rebase" in a.sw else "merge_commit"
        payload = {"type": "pullrequest", "merge_strategy": strategy, "close_source_branch": "--delete-branch" in a.sw}
        message = "\n\n".join(x for x in (a.opt.get("--subject"), a.opt.get("--body")) if x)
        if message:
            payload["message"] = message
        bb.call("POST", f"/pullrequests/{number}/merge", payload)
        return 0
    if verb == "checks":
        if "--watch" in a.sw:
            raise Unsupported("pr checks --watch (poll with wait_ci.py)")
        checks = bb.checks(((pr.get("source") or {}).get("commit") or {}).get("hash") or "")
        if not checks:
            branch = ((pr.get("source") or {}).get("branch") or {}).get("name") or ref
            print(f"no checks reported on the '{branch}' branch", file=sys.stderr)
            return 1
        if fields or "--jq" in a.opt:
            emit([{k: c.get(k) for k in fields} if fields else c for c in checks], bool(fields), a.opt.get("--jq"))
        else:
            for c in checks:
                print(f"{c['name']}\t{c['bucket']}\t{c['link']}")
        if any(c["bucket"] in ("fail", "cancel") for c in checks):
            return 1
        return 8 if any(c["bucket"] == "pending" for c in checks) else 0
    raise Unsupported(f"pr {verb}")


def cmd_run(bb: Bitbucket, verb: str, a: Args) -> int:
    fields = a.fields()
    if verb == "list":
        limit = int(a.opt.get("--limit", "20"))
        rows = bb.pipelines(100)
        if "--branch" in a.opt:
            rows = [p for p in rows if bb.branch_of(p) == a.opt["--branch"]]
        if "--commit" in a.opt:
            sha = a.opt["--commit"]
            rows = [p for p in rows if (h := str(((p.get("target") or {}).get("commit") or {}).get("hash") or "")) and (h.startswith(sha) or sha.startswith(h))]
        data = [bb.run_fields(p, fields or ["databaseId", "status", "conclusion", "workflowName", "headBranch", "headSha", "url"]) for p in rows]
        if "--status" in a.opt:
            want = a.opt["--status"]
            full = [bb.run_fields(p, ["status", "conclusion"]) for p in rows]
            data = [d for d, f in zip(data, full) if want in (f["status"], f["conclusion"])]
        data = data[:limit]
        if fields or "--jq" in a.opt:
            emit(data, bool(fields), a.opt.get("--jq"))
        else:
            for r in data:
                print("\t".join(str(r.get(k)) for k in ("databaseId", "status", "conclusion", "workflowName", "headBranch")))
        return 0
    if not a.pos:
        raise HostError(f"run {verb} needs a build number", 2)
    p = bb.pipeline(a.pos[0])
    if verb == "view":
        if a.sw & {"--log", "--log-failed"}:
            steps = bb.steps(p)
            if "--job" in a.opt:
                wanted = urllib.parse.unquote(a.opt["--job"])
                steps = [s for s in steps if s.get("uuid") == wanted]
                if not steps:
                    raise HostError(f"pipeline {a.pos[0]} has no step {wanted}")
            elif "--log-failed" in a.sw:
                steps = [s for s in steps if _bucket(*_state(s.get("state") or {})) == "fail"]
            for s in steps:
                for line in bb.step_log(p, str(s.get("uuid"))).splitlines():
                    print(f"{s.get('name') or 'step'}\t{line}")
            return 0
        data = bb.run_fields(p, fields)
        if fields or "--jq" in a.opt:
            emit(data, bool(fields), a.opt.get("--jq"))
        else:
            print(f"{data['workflowName']} #{data['databaseId']}: {data['conclusion'] or data['status']}\n{data['url']}")
        return 0
    if verb == "rerun":
        t = dict(p.get("target") or {})
        new = bb.start({k: v for k, v in t.items() if k in ("type", "ref_type", "ref_name", "selector", "commit", "source",
                                                             "destination", "destination_commit", "pullrequest")})
        print(f"{bb.web}/pipelines/results/{new.get('build_number')}")
        return 0
    raise Unsupported(f"run {verb}")


def cmd_ci(bb: Bitbucket, verb: str, a: Args) -> int:
    if verb != "start" or "--pr" not in a.opt:
        raise HostError("usage: ci start --pr <number>", 2)
    pr = bb.pr_raw(a.opt["--pr"])
    src, dst = pr.get("source") or {}, pr.get("destination") or {}
    new = bb.start({"type": "pipeline_pullrequest_target", "source": (src.get("branch") or {}).get("name"),
                    "destination": (dst.get("branch") or {}).get("name"),
                    "destination_commit": {"hash": (dst.get("commit") or {}).get("hash")},
                    "commit": {"hash": (src.get("commit") or {}).get("hash")}, "pullrequest": {"id": str(pr["id"])},
                    "selector": {"type": "pull-requests", "pattern": "**"}})
    print(f"{bb.web}/pipelines/results/{new.get('build_number')}")
    return 0


def run_bitbucket(argv: list[str], root: str, http=None) -> int:
    try:
        if len(argv) < 2:
            raise HostError("usage: git_host.py <pr|run|ci|auth> <verb> [args]; see the file's header", 2)
        group, verb, a = argv[0], argv[1], Args(argv[2:])
        if group not in ("pr", "run", "ci", "auth"):
            raise Unsupported(f"{group} {verb}")
        if "--repo" in a.opt:
            ws, _, slug = a.opt["--repo"].partition("/")
        else:
            ws, slug = remote_slug(root)
        bb = Bitbucket(ws, slug, http or curl_http(read_token(root)))
        if group == "auth":
            user = bb.call("GET", f"{API}/user")
            print(f"bitbucket.org: logged in as {user.get('display_name') or user.get('nickname') or 'the token owner'} ({ws}/{slug})")
            return 0
        if group == "pr":
            return cmd_pr(bb, verb, a, root)
        return cmd_run(bb, verb, a) if group == "run" else cmd_ci(bb, verb, a)
    except HostError as err:
        print(f"git_host: {err}", file=sys.stderr)
        return err.code
    except repo_profile.ProfileError as err:
        print(f"git_host: {err}", file=sys.stderr)
        return 2


# ----------------------------------------------------------------- selftest


def selftest() -> int:
    failures: list[str] = []

    def check(label: str, cond: bool) -> None:
        if not cond:
            failures.append(label)

    import contextlib
    import io
    import tempfile

    calls: list[tuple[str, str, dict]] = []
    pr = {"id": 7, "title": "T", "description": "B", "state": "OPEN", "draft": True, "created_on": "2026-01-01",
          "links": {"html": {"href": "https://bitbucket.org/w/r/pull-requests/7"}},
          "source": {"branch": {"name": "feat/x"}, "commit": {"hash": "abc123abc123"}},
          "destination": {"branch": {"name": "development"}, "commit": {"hash": "def456def456"}}}
    pipe = {"uuid": "{p1}", "build_number": 41, "state": {"name": "COMPLETED", "result": {"name": "FAILED"}}, "created_on": "2026-01-02",
            "target": {"type": "pipeline_pullrequest_target", "source": "feat/x", "commit": {"hash": "abc123abc123ffff"},
                       "selector": {"type": "pull-requests", "pattern": "**"}}}
    steps = [{"uuid": "{s1}", "name": "build", "state": {"name": "COMPLETED", "result": {"name": "SUCCESSFUL"}}},
             {"uuid": "{s2}", "name": "test", "state": {"name": "COMPLETED", "result": {"name": "FAILED"}}},
             {"uuid": "{s3}", "name": "deploy", "state": {"name": "PENDING"}}]
    conflict = {"on": False}

    def http(method, url, body=None, raw=False):
        calls.append((method, url, body))
        path = url.split("/repositories/w/r", 1)[-1]
        if raw:
            return (200, "line one\nFAILED two") if "%7Bs2%7D/log" in path else (404, "")
        if method == "GET" and path.startswith("/pullrequests/7/diffstat"):
            return 200, {"values": [{"status": "merge conflict" if conflict["on"] else "modified", "new": {"path": "a.py"}, "lines_added": 3, "lines_removed": 1}]}
        if method == "GET" and path == "/pullrequests/7":
            return 200, pr
        if method == "GET" and path.startswith("/pullrequests?"):
            return 200, {"values": [pr] if "feat/x" in urllib.parse.unquote(path) or "q=" not in path else []}
        if method == "GET" and path.startswith("/commit/"):
            return 200, {"hash": "abc123abc123" + "0" * 28}
        if method == "GET" and path.startswith("/pipelines/?"):
            return 200, {"values": [pipe]}
        if method == "GET" and path == "/pipelines/41":
            return 200, pipe
        if method == "GET" and "/steps/" in path:
            return 200, {"values": steps}
        if method == "POST" and path == "/pullrequests":
            return 201, dict(pr, id=8, links={"html": {"href": "https://bitbucket.org/w/r/pull-requests/8"}})
        if method == "PUT" and path == "/pullrequests/7":
            return 200, pr
        if method == "POST" and path in ("/pullrequests/7/merge", "/pullrequests/7/decline", "/pullrequests/7/comments"):
            return 200, {}
        if method == "POST" and path == "/pipelines/":
            return 201, {"build_number": 42}
        return 404, {"error": {"message": "Resource not found"}}

    def go(*argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = run_bitbucket(list(argv) + ["--repo", "w/r"], ".", http)
        return rc, out.getvalue().strip(), err.getvalue().strip()

    rc, out, _ = go("pr", "view", "7", "--json", "number,state,isDraft,headRefName,baseRefName,headRefOid,mergeable,mergeStateStatus,url")
    row = json.loads(out)
    check("pr view maps the gh fields", rc == 0 and row == {
        "number": 7, "state": "OPEN", "isDraft": True, "headRefName": "feat/x", "baseRefName": "development",
        "headRefOid": "abc123abc123" + "0" * 28, "mergeable": "MERGEABLE", "mergeStateStatus": "DRAFT",
        "url": "https://bitbucket.org/w/r/pull-requests/7"})
    conflict["on"] = True
    rc, out, _ = go("pr", "view", "7", "--json", "mergeable,mergeStateStatus")
    check("a conflicting diffstat reads CONFLICTING/DIRTY", json.loads(out) == {"mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"})
    conflict["on"] = False
    rc, out, _ = go("pr", "view", "7", "--json", "headRefName", "--jq", ".headRefName")
    check("--jq prints a bare string", rc == 0 and out == "feat/x")
    rc, out, _ = go("pr", "view", "feat/x", "--json", "number")
    check("pr view by branch finds the PR", rc == 0 and json.loads(out) == {"number": 7})
    rc, out, _ = go("pr", "list", "--head", "feat/x", "--state", "open", "--json", "number", "--limit", "1")
    check("pr list --head", rc == 0 and json.loads(out) == [{"number": 7}])
    rc, out, _ = go("pr", "list", "--head", "other", "--json", "number")
    check("pr list with no match is []", rc == 0 and json.loads(out) == [])
    rc, out, _ = go("pr", "list", "--json", "number", "--jq", "length")
    check("--jq length", out == "1")
    rc, out, _ = go("pr", "view", "7", "--json", "files,statusCheckRollup")
    row = json.loads(out)
    check("files and the check rollup", row["files"] == [{"path": "a.py", "additions": 3, "deletions": 1}]
          and [c["conclusion"] for c in row["statusCheckRollup"]] == ["SUCCESS", "FAILURE", ""])

    calls.clear()
    rc, out, _ = go("pr", "create", "--title", "New", "--body", "text", "--base", "development", "--head", "feat/y", "--draft")
    sent = [c for c in calls if c[0] == "POST"][0][2]
    check("pr create posts a draft and prints the URL", rc == 0 and out.endswith("/pull-requests/8") and sent == {
        "title": "New", "description": "text", "source": {"branch": {"name": "feat/y"}}, "draft": True,
        "destination": {"branch": {"name": "development"}}})
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as fh:
        fh.write("from a file")
    calls.clear()
    rc, _, _ = go("pr", "edit", "7", "--body-file", fh.name)
    os.unlink(fh.name)
    check("pr edit --body-file keeps the title", rc == 0 and [c[2] for c in calls if c[0] == "PUT"] == [{"title": "T", "description": "from a file"}])
    calls.clear()
    rc, _, _ = go("pr", "ready", "7")
    check("pr ready clears draft", rc == 0 and [c[2] for c in calls if c[0] == "PUT"] == [{"title": "T", "draft": False}])
    calls.clear()
    rc, _, _ = go("pr", "ready", "7", "--undo")
    check("pr ready --undo sets draft", rc == 0 and [c[2] for c in calls if c[0] == "PUT"] == [{"title": "T", "draft": True}])
    calls.clear()
    rc, _, _ = go("pr", "merge", "7", "--squash", "--delete-branch", "--match-head-commit", "abc123abc123" + "0" * 28)
    check("pr merge --squash", rc == 0 and [c[2] for c in calls if c[1].endswith("/merge")] == [
        {"type": "pullrequest", "merge_strategy": "squash", "close_source_branch": True}])
    calls.clear()
    rc, _, err = go("pr", "merge", "7", "--match-head-commit", "f" * 40)
    check("a moved head refuses the merge", rc == 1 and "does not match" in err and not any(c[1].endswith("/merge") for c in calls))
    rc, _, err = go("pr", "merge", "7", "--auto")
    check("--auto is refused, loudly", rc == 2 and "not supported on bitbucket" in err)
    rc, _, err = go("pr", "reopen", "7")
    check("reopen is refused before any call", rc == 2 and "cannot be reopened" in err)
    rc, _, err = go("api", "repos/x/y")
    check("api is refused", rc == 2 and "not supported on bitbucket: api" in err)
    rc, _, _ = go("pr", "close", "7")
    check("pr close declines", rc == 0 and any(c[1].endswith("/pullrequests/7/decline") for c in calls))

    rc, out, _ = go("pr", "checks", "7", "--json", "name,state,bucket,link,workflow")
    rows = json.loads(out)
    check("pr checks: one check per step, gh buckets, exit 1 on a failure",
          rc == 1 and [(r["name"], r["bucket"]) for r in rows] == [("build", "pass"), ("test", "fail"), ("deploy", "pending")]
          and rows[1]["link"] == "https://bitbucket.org/w/r/pipelines/results/41/steps/%7Bs2%7D" and rows[0]["workflow"] == "pull-requests: **")
    saved = pipe["target"]["commit"]["hash"]
    pipe["target"]["commit"]["hash"] = "999999"
    rc, _, err = go("pr", "checks", "7", "--json", "name")
    check("no pipeline on the head says no checks reported", rc == 1 and "no checks reported on the 'feat/x' branch" in err)
    pipe["target"]["commit"]["hash"] = saved

    rc, out, _ = go("run", "list", "--branch", "feat/x", "--limit", "30", "--json", "databaseId,status,conclusion,workflowName,headSha,url")
    check("run list maps a pipeline", rc == 0 and json.loads(out) == [{
        "databaseId": 41, "status": "completed", "conclusion": "failure", "workflowName": "pull-requests: **",
        "headSha": "abc123abc123ffff", "url": "https://bitbucket.org/w/r/pipelines/results/41"}])
    rc, out, _ = go("run", "list", "--status", "in_progress", "--json", "databaseId,headBranch,status")
    check("run list --status filters", rc == 0 and json.loads(out) == [])
    rc, out, _ = go("run", "list", "--commit", "abc123abc123", "--json", "databaseId")
    check("run list --commit takes a prefix", json.loads(out) == [{"databaseId": 41}])
    rc, out, _ = go("run", "view", "41", "--json", "headSha", "--jq", ".headSha")
    check("run view --jq .headSha", out == "abc123abc123ffff")
    rc, out, _ = go("run", "view", "41", "--json", "jobs")
    check("run view jobs are the steps", [j["databaseId"] for j in json.loads(out)["jobs"]] == ["{s1}", "{s2}", "{s3}"])
    rc, out, _ = go("run", "view", "41", "--log-failed")
    check("--log-failed prints the failed step's log", rc == 0 and out.splitlines() == ["test\tline one", "test\tFAILED two"])
    rc, out, _ = go("run", "view", "41", "--job", "%7Bs2%7D", "--log")
    check("--job takes the encoded step id", rc == 0 and "FAILED two" in out)
    calls.clear()
    rc, out, _ = go("run", "rerun", "41", "--failed")
    check("run rerun starts the same target again", rc == 0 and out.endswith("/results/42")
          and [c[2]["target"]["source"] for c in calls if c[0] == "POST"] == ["feat/x"])
    calls.clear()
    rc, out, _ = go("ci", "start", "--pr", "7")
    sent = [c[2]["target"] for c in calls if c[0] == "POST"][0]
    check("ci start posts a pull-request target", rc == 0 and sent["type"] == "pipeline_pullrequest_target" and sent["pullrequest"] == {"id": "7"}
          and sent["commit"] == {"hash": "abc123abc123"} and sent["destination"] == "development")

    check("jq paths", jq([{"a": {"b": 1}}], ".[0].a.b") == 1 and jq([{"a": 1}, {"a": 2}], ".[].a") == [1, 2])
    try:
        jq({}, ".a | select(.b)")
        check("an unknown jq form is refused", False)
    except Unsupported:
        pass
    check("remote forms", all((m := REMOTE_RE.search(u)) and m.groups() == ("ws", "repo") for u in (
        "git@bitbucket.org:ws/repo.git", "git@ssh.bitbucket.org:ws/repo.git", "https://user@bitbucket.org/ws/repo", "ssh://git@bitbucket.org/ws/repo.git")))

    with tempfile.TemporaryDirectory() as tmp:
        saved_env = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_GH_BIN", "BITBUCKET_TOKEN")}
        try:
            os.environ.pop("ASD_GH_BIN", None)
            os.environ.pop("BITBUCKET_TOKEN", None)
            prof, envf = os.path.join(tmp, "p.json"), os.path.join(tmp, ".env")
            with open(envf, "w") as fh:
                fh.write("OTHER=1\nexport BB='s3cret'\n")
            os.environ["ASD_PROFILE"] = prof
            with open(prof, "w") as fh:
                json.dump({"version": 1}, fh)
            check("github is the default host", host(tmp) == "github" and command(tmp) == ["gh"] and rewrite(["gh", "pr", "view"], tmp) == ["gh", "pr", "view"])
            with open(prof, "w") as fh:
                json.dump({"version": 1, "delivery": {"host": "bitbucket", "token_file": envf, "token_var": "BB"}}, fh)
            check("bitbucket routes through this file", host(tmp) == "bitbucket" and command(tmp)[-1] == os.path.abspath(__file__)
                  and rewrite(["gh", "pr", "view"], tmp)[-2:] == ["pr", "view"] and rewrite(["git", "status"], tmp) == ["git", "status"])
            check("token_var reads one key of a KEY=value file", read_token(tmp) == "s3cret")
            with open(prof, "w") as fh:
                json.dump({"version": 1, "delivery": {"host": "bitbucket", "token_file": envf, "token_var": "NOPE"}}, fh)
            try:
                read_token(tmp)
                check("a missing key is an error", False)
            except HostError as err:
                check("the error names the key, not the file's content", "NOPE" in str(err) and "s3cret" not in str(err))
            with open(prof, "w") as fh:
                json.dump({"version": 1, "delivery": {"host": "bitbucket"}}, fh)
            try:
                read_token(tmp)
                check("no token is an error", False)
            except HostError:
                pass
            os.environ["ASD_GH_BIN"] = "python3 fake.py"
            check("ASD_GH_BIN wins", command(tmp) == ["python3", "fake.py"])
            with open(prof, "w") as fh:
                json.dump({"version": 1, "delivery": {"host": "gitlab"}}, fh)
            try:
                repo_profile.load(tmp)
                check("an unknown host does not validate", False)
            except repo_profile.ProfileError:
                pass
        finally:
            for k, v in saved_env.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    for f in failures:
        print(f"FAIL: {f}")
    print(f"git_host selftest: {'ok' if not failures else f'{len(failures)} failure(s)'}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--selftest"]:
        return selftest()
    root = "."
    if argv[:1] == ["--host"]:
        if argv[1:2] == ["--root"] and len(argv) > 2:
            root = argv[2]
        print(host(root))
        return 0
    try:
        which = host(root)
    except repo_profile.ProfileError as err:
        print(f"git_host: {err}", file=sys.stderr)
        return 2
    if which == "github":
        os.execvp("gh", ["gh", *argv])
    return run_bitbucket(argv, root)


if __name__ == "__main__":
    sys.exit(main())
