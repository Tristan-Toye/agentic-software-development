#!/usr/bin/env python3
"""The ticket system of the pipeline, one call per action. The repository profile picks the backend.

    tracker.py check   --root R                                  is the tracker reachable with the token? JSON
    tracker.py get     --root R --ticket KEY                     {key, title, url, state, description}
    tracker.py relations --root R --ticket KEY                   {key, parent, blocked_by, blocks, states, open_blocked_by, open_blocks}
    tracker.py comment --root R --ticket KEY --body-file F       one comment; {"url": ...}
    tracker.py attach  --root R --ticket KEY --file P --title T  upload a file to the ticket; {"url": ...}
    tracker.py create  --root R --title T --body-file F          a new ticket in `tracker.team`; {key, url}
    tracker.py --selftest

Exit status: 0 done, 1 an error (the message names it, never the token), 2 a usage error, 3 the profile's
`tracker.kind` has no backend here (`none`; `jira` goes through the Atlassian MCP tools in the phase prose).

`create` asks nothing itself. The caller gets the owner's yes first (references/owner-questions.md).

Backends (profile `tracker.kind`; with `tracker.via: mcp` a `linear` repository exits 3 for every action and the
message names the Linear MCP call that replaces it, because a script cannot call an MCP tool):
  linear  The Linear GraphQL API (`ASD_LINEAR_API_URL` replaces https://api.linear.app/graphql, for tests).
          A file upload is three steps: the `fileUpload` mutation returns a signed URL and its headers, a PUT
          sends the bytes there, and the asset URL goes on the issue: an image or a video is embedded in a
          comment, any other file becomes an attachment (`attachmentCreate`).
  jira    exit 3: the phases call the Atlassian MCP tools, as before the profile existed.
  none    exit 3: the repository has no ticket system.

The token: the file `tracker.token_file` names (`~` is expanded), read at call time; when the profile names no
file, or the file does not exist, the macOS keychain item `asd-linear` (`security find-generic-password -s
asd-linear -w`). The token goes only into the request header. It is never printed, logged, put in the
environment or on a command line, and an error text that holds it is redacted.
Spec: references/formats/repo-profile.md (tracker keys), references/work-on/phase-1.md and phase-9.md.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import repo_profile  # noqa: E402

LINEAR_API = "https://api.linear.app/graphql"
KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]*-\d+$")
KEYCHAIN_SERVICE = "asd-linear"
TIMEOUT = 60
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_UNSUPPORTED = 0, 1, 2, 3


class TrackerError(Exception):
    """A failed call. The text is safe to print: it never holds the token."""


class Unsupported(Exception):
    """The profile's tracker.kind has no backend in this script."""


# ---------------------------------------------------------------------------
# the token
# ---------------------------------------------------------------------------

def keychain_token() -> str | None:
    """The token in the macOS keychain, or None. The token is the command's output, never its argument."""
    try:
        p = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    tok = p.stdout.strip()
    return tok if p.returncode == 0 and tok else None


def read_token(token_file: str | None) -> str:
    if token_file:
        path = os.path.expanduser(token_file)
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    tok = fh.read().strip()
            except (OSError, UnicodeDecodeError) as err:
                raise TrackerError(f"cannot read the token file {path}: {type(err).__name__}") from None
            if not tok:
                raise TrackerError(f"the token file {path} is empty")
            return tok
    tok = keychain_token()
    if tok:
        return tok
    where = f"the token file {os.path.expanduser(token_file)} does not exist and " if token_file else ""
    raise TrackerError(f"no Linear token: {where}the keychain has no `{KEYCHAIN_SERVICE}` item; set "
                       "`tracker.token_file` in the repository profile")


# ---------------------------------------------------------------------------
# the Linear backend
# ---------------------------------------------------------------------------

FINISHED_TYPES = {"completed", "canceled", "cancelled", "done"}
FINISHED_NAMES = {"done", "completed", "canceled", "cancelled", "closed"}


def is_finished(st: dict) -> bool:
    """A related ticket whose state is history: Linear state type completed/canceled (a Jira statusCategory
    done is passed as type `done`). Such a ticket never blocks and is not recorded in `blocked_by`/`blocks`."""
    return (st.get("type") or "").lower() in FINISHED_TYPES or (st.get("state") or "").lower() in FINISHED_NAMES


class Linear:
    def __init__(self, token: str, team: str | None):
        self._token = token
        self.team = team
        self.api = os.environ.get("ASD_LINEAR_API_URL") or LINEAR_API

    def _safe(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    def gql(self, query: str, variables: dict | None = None) -> dict:
        body = json.dumps({"query": query, "variables": variables or {}}).encode()
        req = urllib.request.Request(self.api, data=body, method="POST", headers={
            "Content-Type": "application/json", "Authorization": self._token})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                data = json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as err:
            detail = ""
            with contextlib.suppress(Exception):
                detail = err.read().decode(errors="replace")[:300]
            raise TrackerError(self._safe(f"Linear API: HTTP {err.code} {detail}".strip())) from None
        except (urllib.error.URLError, OSError, ValueError) as err:
            raise TrackerError(self._safe(f"Linear API: {type(err).__name__}: {err}")) from None
        if data.get("errors"):
            msgs = "; ".join(str(e.get("message", e)) for e in data["errors"])
            raise TrackerError(self._safe(f"Linear API: {msgs}"))
        return data.get("data") or {}

    def check(self) -> dict:
        viewer = self.gql("query { viewer { id } }").get("viewer") or {}
        if not viewer.get("id"):
            raise TrackerError("Linear API: no viewer; the token is not accepted")
        return {"ok": True, "kind": "linear"}

    def _issue(self, key: str) -> dict:
        q = ("query($id: String!) { issue(id: $id) { id identifier title url description state { name } } }")
        issue = self.gql(q, {"id": key}).get("issue")
        if not issue:
            raise TrackerError(f"Linear has no issue {key}")
        return issue

    def get(self, key: str) -> dict:
        i = self._issue(key)
        return {"key": i["identifier"], "title": i.get("title") or "", "url": i.get("url") or "",
                "state": (i.get("state") or {}).get("name") or "", "description": i.get("description") or ""}

    def relations(self, key: str) -> dict:
        """The ticket's parent and its blocking relations. Linear's `blocks` relation reads "issue blocks
        relatedIssue": the tickets that block this one are the `blocks` relations pointing at it (inverse), the
        tickets it blocks are its own `blocks` relations."""
        q = ("query($id: String!) { issue(id: $id) { identifier parent { identifier } "
             "relations { nodes { type relatedIssue { identifier state { name type } } } } "
             "inverseRelations { nodes { type issue { identifier state { name type } } } } } }")
        issue = self.gql(q, {"id": key}).get("issue")
        if not issue:
            raise TrackerError(f"Linear has no issue {key}")
        states: dict[str, dict] = {}

        def keys(nodes: list, side: str) -> list[str]:
            found = []
            for n in nodes:
                other = n.get(side) or {}
                if n.get("type") == "blocks" and other.get("identifier"):
                    found.append(other["identifier"])
                    st = other.get("state") or {}
                    states[other["identifier"]] = {"state": st.get("name") or "", "type": st.get("type") or ""}
            return sorted(set(found))
        blocked_by = keys((issue.get("inverseRelations") or {}).get("nodes") or [], "issue")
        blocks = keys((issue.get("relations") or {}).get("nodes") or [], "relatedIssue")
        return {"key": issue["identifier"], "parent": (issue.get("parent") or {}).get("identifier") or None,
                "blocked_by": blocked_by, "blocks": blocks, "states": states,
                "open_blocked_by": [k for k in blocked_by if not is_finished(states[k])],
                "open_blocks": [k for k in blocks if not is_finished(states[k])]}

    def _comment(self, issue_id: str, body: str) -> dict:
        q = ("mutation($input: CommentCreateInput!) { commentCreate(input: $input) "
             "{ success comment { id url } } }")
        r = self.gql(q, {"input": {"issueId": issue_id, "body": body}}).get("commentCreate") or {}
        if not r.get("success"):
            raise TrackerError("Linear API: commentCreate did not succeed")
        return r.get("comment") or {}

    def comment(self, key: str, body: str) -> dict:
        c = self._comment(self._issue(key)["id"], body)
        return {"url": c.get("url") or ""}

    def _upload(self, path: str) -> str:
        name = os.path.basename(path)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        size = os.path.getsize(path)
        q = ("mutation($contentType: String!, $filename: String!, $size: Int!) { fileUpload(contentType: "
             "$contentType, filename: $filename, size: $size) { success uploadFile { uploadUrl assetUrl "
             "headers { key value } } } }")
        r = self.gql(q, {"contentType": ctype, "filename": name, "size": size}).get("fileUpload") or {}
        up = r.get("uploadFile") or {}
        if not r.get("success") or not up.get("uploadUrl") or not up.get("assetUrl"):
            raise TrackerError("Linear API: fileUpload returned no upload URL")
        headers = {"Content-Type": ctype, "Cache-Control": "public, max-age=31536000"}
        headers.update({h["key"]: h["value"] for h in up.get("headers") or []})
        with open(path, "rb") as fh:
            data = fh.read()
        req = urllib.request.Request(up["uploadUrl"], data=data, method="PUT", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT * 5) as resp:
                resp.read()
        except urllib.error.HTTPError as err:
            raise TrackerError(f"the upload of {name} failed: HTTP {err.code}") from None
        except (urllib.error.URLError, OSError) as err:
            raise TrackerError(f"the upload of {name} failed: {type(err).__name__}") from None
        return up["assetUrl"]

    def attach(self, key: str, path: str, title: str) -> dict:
        if not os.path.isfile(path):
            raise TrackerError(f"no file {path}")
        issue = self._issue(key)
        asset = self._upload(path)
        ctype = mimetypes.guess_type(path)[0] or ""
        if ctype.startswith(("image/", "video/")):
            # Linear shows an image or a video inline only in a comment or a description
            c = self._comment(issue["id"], f"**{title}**\n\n![{title}]({asset})")
            return {"url": asset, "via": "comment", "comment_url": c.get("url") or ""}
        q = ("mutation($input: AttachmentCreateInput!) { attachmentCreate(input: $input) "
             "{ success attachment { id url } } }")
        r = self.gql(q, {"input": {"issueId": issue["id"], "title": title, "url": asset}}).get("attachmentCreate") or {}
        if not r.get("success"):
            raise TrackerError("Linear API: attachmentCreate did not succeed")
        return {"url": asset, "via": "attachment"}

    def create(self, title: str, body: str) -> dict:
        if not self.team:
            raise TrackerError("the repository profile names no `tracker.team`; a new issue needs one")
        q = "query($key: String!) { teams(filter: { key: { eq: $key } }) { nodes { id key } } }"
        nodes = ((self.gql(q, {"key": self.team}).get("teams") or {}).get("nodes")) or []
        if not nodes:
            raise TrackerError(f"Linear has no team {self.team}")
        q = ("mutation($input: IssueCreateInput!) { issueCreate(input: $input) "
             "{ success issue { identifier url } } }")
        r = self.gql(q, {"input": {"teamId": nodes[0]["id"], "title": title, "description": body}}).get("issueCreate") or {}
        if not r.get("success") or not r.get("issue"):
            raise TrackerError("Linear API: issueCreate did not succeed")
        return {"key": r["issue"]["identifier"], "url": r["issue"].get("url") or ""}


LINEAR_MCP = {
    "check": "call mcp__linear-server__get_team with the profile's tracker.team; a result means the MCP is reachable",
    "get": "call mcp__linear-server__get_issue with id <KEY>",
    "relations": ("call mcp__linear-server__get_issue with id <KEY> and includeRelations true; the result's parent "
                  "is the parent ticket, `blockedBy` the tickets that block it, `blocks` the ones it blocks; read each "
                  "one's state with get_issue: a state of type completed or canceled is finished"),
    "comment": "call mcp__linear-server__save_comment with issueId <KEY> and the body file's text as body",
    "attach": ("call mcp__linear-server__prepare_attachment_upload (issue <KEY>, filename, contentType, size), "
               "PUT the file's bytes to the uploadUrl it returns with its headers, "
               "then mcp__linear-server__create_attachment_from_upload (issue <KEY>, assetUrl, title). "
               "For several files batch it: all prepare calls in one message, one `proof_run.py put-uploads --manifest <file>` "
               "Bash call, all create calls in one message"),
    "create": "call mcp__linear-server__save_issue with team <tracker.team>, title and the body file's text as description",
}


def backend(root: str, cmd: str = "check"):
    try:
        t = repo_profile.load(root)["tracker"]
    except repo_profile.ProfileError as err:
        raise TrackerError(f"the repository profile does not load: {err}") from None
    kind = t.get("kind")
    if kind == "linear" and t.get("via") == "mcp":
        raise Unsupported(f"tracker.via is mcp: Linear goes through the Linear MCP tools in the session, not this "
                          f"script. For {cmd}: {LINEAR_MCP[cmd]}")
    if kind == "linear":
        return Linear(read_token(t.get("token_file")), t.get("team"))
    if kind == "jira":
        raise Unsupported("tracker.kind is jira: Jira calls go through the Atlassian MCP tools in the phase "
                          "prose (references/work-on/phase-1.md, phase-9.md); tracker.py has no Jira backend")
    raise Unsupported(f"tracker.kind is {kind}: this repository has no ticket system")


def norm_key(key: str) -> str:
    if not KEY_RE.match(key or ""):
        raise TrackerError(f"{key!r} is not a ticket key such as ENG-123")
    return key.upper()


def read_body(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as err:
        raise TrackerError(f"cannot read {path}: {err.strerror}") from None
    if not text.strip():
        raise TrackerError(f"{path} is empty")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("check", "get", "relations", "comment", "attach", "create"):
        p = sub.add_parser(name)
        p.add_argument("--root", default=".")
        if name in ("get", "relations", "comment", "attach"):
            p.add_argument("--ticket", required=True)
        if name in ("comment", "create"):
            p.add_argument("--body-file", required=True)
        if name == "attach":
            p.add_argument("--file", required=True)
        if name in ("attach", "create"):
            p.add_argument("--title", required=True)
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not args.cmd:
        ap.print_help(sys.stderr)
        return EXIT_USAGE
    try:
        b = backend(args.root, args.cmd)
        if args.cmd == "check":
            out = b.check()
        elif args.cmd == "get":
            out = b.get(norm_key(args.ticket))
        elif args.cmd == "relations":
            out = b.relations(norm_key(args.ticket))
        elif args.cmd == "comment":
            out = b.comment(norm_key(args.ticket), read_body(args.body_file))
        elif args.cmd == "attach":
            out = b.attach(norm_key(args.ticket), args.file, args.title)
        else:
            out = b.create(args.title, read_body(args.body_file))
    except Unsupported as err:
        print(f"tracker: {err}", file=sys.stderr)
        return EXIT_UNSUPPORTED
    except TrackerError as err:
        print(f"tracker: {err}", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(out))
    return EXIT_OK


# ---------------------------------------------------------------------------
# selftest: a fake Linear API on localhost
# ---------------------------------------------------------------------------

def selftest() -> int:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    token = "lin_api_SELFTEST_secret_0123456789"
    seen: list[dict] = []
    uploads: dict[str, bytes] = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, obj) -> None:
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_PUT(self):  # the signed upload URL
            n = int(self.headers.get("Content-Length") or 0)
            if self.headers.get("x-goog-meta-test") != "1" or self.headers.get("Authorization"):
                self._send(403, {"error": "bad upload headers"})
                return
            uploads[self.path] = self.rfile.read(n)
            self._send(200, {})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n))
            q, v = req["query"], req.get("variables") or {}
            seen.append({"auth": self.headers.get("Authorization"), "query": q, "vars": v})
            if self.headers.get("Authorization") != token:
                self._send(401, {"errors": [{"message": "Authentication required"}]})
                return
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if "viewer" in q:
                self._send(200, {"data": {"viewer": {"id": "u1"}}})
            elif "inverseRelations" in q:
                self._send(200, {"data": {"issue": {"identifier": v["id"], "parent": {"identifier": "ENG-700"},
                    "relations": {"nodes": [{"type": "blocks", "relatedIssue": {"identifier": "ENG-785",
                                        "state": {"name": "Todo", "type": "unstarted"}}},
                                            {"type": "blocks", "relatedIssue": {"identifier": "ENG-786",
                                        "state": {"name": "Canceled", "type": "canceled"}}},
                                            {"type": "related", "relatedIssue": {"identifier": "ENG-1"}}]},
                    "inverseRelations": {"nodes": [{"type": "blocks", "issue": {"identifier": "ENG-783",
                                        "state": {"name": "In Progress", "type": "started"}}},
                                                   {"type": "blocks", "issue": {"identifier": "ENG-782",
                                        "state": {"name": "Done", "type": "completed"}}},
                                                   {"type": "duplicate", "issue": {"identifier": "ENG-2"}}]}}}})
            elif "issue(id:" in q:
                if v["id"] == "ENG-404":
                    self._send(200, {"data": {"issue": None}, "errors": [{"message": "Entity not found: Issue"}]})
                else:
                    self._send(200, {"data": {"issue": {"id": "uuid-1", "identifier": v["id"], "title": "Make it so",
                                                        "url": f"https://linear.app/x/issue/{v['id']}", "description": "d",
                                                        "state": {"name": "In Progress"}}}})
            elif "commentCreate" in q:
                self._send(200, {"data": {"commentCreate": {"success": True, "comment": {
                    "id": "c1", "url": "https://linear.app/x/issue/ENG-1#comment-c1"}}}})
            elif "fileUpload" in q:
                self._send(200, {"data": {"fileUpload": {"success": True, "uploadFile": {
                    "uploadUrl": f"{base}/upload/{v['filename']}", "assetUrl": f"https://uploads.linear.app/a/{v['filename']}",
                    "headers": [{"key": "x-goog-meta-test", "value": "1"}]}}}})
            elif "attachmentCreate" in q:
                self._send(200, {"data": {"attachmentCreate": {"success": True, "attachment": {"id": "a1", "url": v["input"]["url"]}}}})
            elif "teams(" in q:
                nodes = [{"id": "team-1", "key": "ENG"}] if v["key"] == "ENG" else []
                self._send(200, {"data": {"teams": {"nodes": nodes}}})
            elif "issueCreate" in q:
                self._send(200, {"data": {"issueCreate": {"success": True, "issue": {
                    "identifier": "ENG-900", "url": "https://linear.app/x/issue/ENG-900"}}}})
            else:
                self._send(400, {"errors": [{"message": "unknown query"}]})

    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        print(f"{'PASS' if ok else 'FAIL'} — {name}" + (f": {detail}" if detail and not ok else ""))
        failures += 0 if ok else 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    saved = {k: os.environ.get(k) for k in ("ASD_PROFILE", "ASD_LINEAR_API_URL")}
    global keychain_token
    real_keychain = keychain_token
    keychain_token = lambda: None  # noqa: E731 — the selftest never reads the real keychain
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tok_file = os.path.join(tmp, "token.bin")
            with open(tok_file, "w") as fh:
                fh.write(token + "\n")
            prof = os.path.join(tmp, "profile.json")

            def profile(**tracker) -> None:
                with open(prof, "w") as fh:
                    json.dump({"tracker": tracker}, fh)

            os.environ["ASD_PROFILE"] = prof
            os.environ["ASD_LINEAR_API_URL"] = f"http://127.0.0.1:{server.server_address[1]}/graphql"

            def run(*argv: str) -> tuple[int, str, str]:
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    rc = main(list(argv) + ["--root", tmp])
                o, e = out.getvalue(), err.getvalue()
                check(f"`{argv[0]}` prints no token", token not in o + e)
                return rc, o, e

            profile(kind="linear", team="ENG", token_file=tok_file)
            rc, o, _ = run("check")
            check("check: exit 0 and ok", rc == 0 and json.loads(o) == {"ok": True, "kind": "linear"}, o)
            check("the token travels only in the Authorization header",
                  seen and seen[-1]["auth"] == token and token not in json.dumps(seen[-1]["vars"]))
            rc, o, _ = run("get", "--ticket", "eng-12")
            g = json.loads(o) if rc == 0 else {}
            check("get: a lowercase key is looked up by its identifier",
                  g.get("key") == "ENG-12" and g.get("state") == "In Progress"
                  and set(g) == {"key", "title", "url", "state", "description"}, o)
            rc, o, _ = run("relations", "--ticket", "eng-784")
            check("relations: parent, blockers, blocked tickets, their states; finished ones are left out of open_*",
                  rc == 0 and json.loads(o) == {
                      "key": "ENG-784", "parent": "ENG-700", "blocked_by": ["ENG-782", "ENG-783"],
                      "blocks": ["ENG-785", "ENG-786"],
                      "states": {"ENG-782": {"state": "Done", "type": "completed"},
                                 "ENG-783": {"state": "In Progress", "type": "started"},
                                 "ENG-785": {"state": "Todo", "type": "unstarted"},
                                 "ENG-786": {"state": "Canceled", "type": "canceled"}},
                      "open_blocked_by": ["ENG-783"], "open_blocks": ["ENG-785"]}, o)
            rc, _, e = run("get", "--ticket", "ENG-404")
            check("get: an unknown issue exits 1 and says why", rc == 1 and "Entity not found" in e, e)
            rc, _, e = run("get", "--ticket", "not a key")
            check("get: a malformed key exits 1", rc == 1 and "not a ticket key" in e, e)
            body = os.path.join(tmp, "body.md")
            with open(body, "w") as fh:
                fh.write("PR: https://github.com/o/r/pull/1\n")
            rc, o, _ = run("comment", "--ticket", "ENG-1", "--body-file", body)
            check("comment: exit 0 and the comment URL", rc == 0 and json.loads(o)["url"].endswith("#comment-c1"), o)
            check("comment: the body is sent as written",
                  seen[-1]["vars"]["input"] == {"issueId": "uuid-1", "body": "PR: https://github.com/o/r/pull/1\n"})
            png = os.path.join(tmp, "proof.png")
            with open(png, "wb") as fh:
                fh.write(b"\x89PNG fake")
            rc, o, _ = run("attach", "--ticket", "ENG-1", "--file", png, "--title", "GUI proof")
            a = json.loads(o) if rc == 0 else {}
            check("attach: an image goes up and is embedded in a comment",
                  a.get("via") == "comment" and a.get("url", "").endswith("/proof.png")
                  and uploads.get("/upload/proof.png") == b"\x89PNG fake"
                  and "![GUI proof](https://uploads.linear.app/a/proof.png)" in seen[-1]["vars"]["input"]["body"], o)
            log = os.path.join(tmp, "itest.log")
            with open(log, "w") as fh:
                fh.write("12 passed\n")
            rc, o, _ = run("attach", "--ticket", "ENG-1", "--file", log, "--title", "Integration tests")
            a = json.loads(o) if rc == 0 else {}
            check("attach: any other file becomes an attachment on the issue",
                  a.get("via") == "attachment" and "attachmentCreate" in seen[-1]["query"]
                  and seen[-1]["vars"]["input"]["title"] == "Integration tests", o)
            rc, o, _ = run("create", "--title", "New thing", "--body-file", body)
            c = json.loads(o) if rc == 0 else {}
            check("create: the issue goes to the profile's team", c.get("key") == "ENG-900"
                  and seen[-1]["vars"]["input"]["teamId"] == "team-1", o)
            profile(kind="linear", team="NOPE", token_file=tok_file)
            rc, _, e = run("create", "--title", "x", "--body-file", body)
            check("create: an unknown team exits 1", rc == 1 and "no team NOPE" in e, e)
            profile(kind="linear", token_file=tok_file)
            rc, _, e = run("create", "--title", "x", "--body-file", body)
            check("create: no tracker.team exits 1", rc == 1 and "tracker.team" in e, e)

            with open(tok_file, "w") as fh:
                fh.write("lin_api_WRONG_token\n")
            profile(kind="linear", token_file=tok_file)
            rc, _, e = run("check")
            check("check: a refused token exits 1 and the text holds no token",
                  rc == 1 and "401" in e and "lin_api_WRONG_token" not in e, e)
            profile(kind="linear", token_file=os.path.join(tmp, "missing.bin"))
            calls = len(seen)
            rc, _, e = run("check")
            check("no token file and no keychain item: exit 1 before any call, names the key to set",
                  rc == 1 and "tracker.token_file" in e and len(seen) == calls, e)
            keychain_token = lambda: token  # noqa: E731
            rc, o, _ = run("check")
            check("the keychain is the fallback when the token file is absent", rc == 0, o)
            keychain_token = lambda: None  # noqa: E731

            profile(kind="jira")
            rc, _, e = run("get", "--ticket", "PROJ-1")
            check("jira: exit 3, the Atlassian MCP tools stay in the prose", rc == 3 and "Atlassian MCP" in e, e)
            profile(kind="linear", via="mcp", team="ENG")
            calls = len(seen)
            rc, _, e = run("attach", "--ticket", "ENG-7", "--file", png, "--title", "t")
            check("linear via mcp: exit 3 before any call, and the message names the MCP calls for the action",
                  rc == 3 and "prepare_attachment_upload" in e and "create_attachment_from_upload" in e
                  and len(seen) == calls, e)
            rc, _, e = run("get", "--ticket", "ENG-7")
            check("linear via mcp: get names get_issue", rc == 3 and "mcp__linear-server__get_issue" in e, e)
            profile(kind="none")
            rc, _, e = run("attach", "--ticket", "X-1", "--file", png, "--title", "t")
            check("none: exit 3", rc == 3 and "no ticket system" in e, e)
            with open(prof, "w") as fh:
                fh.write("{}")
            rc, _, e = run("check")
            check("no profile settings (the defaults): jira, exit 3", rc == 3, e)
            with open(prof, "w") as fh:
                json.dump({"tracker": {"kind": "gitlab"}}, fh)
            rc, _, e = run("check")
            check("a bad profile exits 1, never a silent default", rc == 1 and "profile" in e, e)
            check("no environment variable carries the token", all(token not in (v or "") for v in os.environ.values()))
    finally:
        keychain_token = real_keychain
        server.shutdown()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print(f"selftest: {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
