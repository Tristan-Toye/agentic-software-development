#!/usr/bin/env python3
"""Visual review layer 4: a rust-analyzer call hierarchy over LSP stdio.

Adapted from the D0 spike (research/d0/scripts/ra_calls.py), now with a hard
deadline. The transport is lsp_client.LspClient: every wait is bounded by
`timeout` seconds for the WHOLE session, and on expiry, or over
CODE_NAV_RA_MAX_MB of resident memory (default 4096), the server's process
group is killed and RaError is raised. At most CODE_NAV_RA_SLOTS sessions
(default 2) run on the machine; one that gets no slot within
CODE_NAV_RA_SLOT_WAIT seconds (default 10) raises RaError `busy`. Whole-repo
builds pass `batch_limits()`: the same slots, a 600 s wait outside the deadline
(VR_RA_SLOT_WAIT) and no memory cap unless VR_RA_MAX_MB sets one. Stdlib only. For whole-repo builds `outgoing_for_file(rel)` batches one file (documentSymbol, then the
outgoing calls of each fn), `set_deadline(s)` resets the clock per file, requests retry on "content modified"
(-32801/-32802), and `options=FAST_OPTIONS` (build scripts, proc macros, check-on-save and cache priming off, verified in the
rust-analyzer manual) keeps indexing to seconds; calls visible only in macro-expanded code are then missed. D0 measured 16 s to the first answer and 3 GB RSS on
config-harness, so this runs on request only.

    from vr_ra import RaClient
    with RaClient(root, timeout=120) as ra:
        r = ra.call_hierarchy("crates/harness/src/tools/step.rs", 1816, 14)
        # {"item": {...}, "incoming": [{"item": {...}, "ranges": [...]}], "outgoing": [...]}

Items are {"name","path","line","col","detail"}; `path` is absolute, `line` and
`col` are 1-based and come from the SELECTION range (D0: rust-analyzer's item
range starts at the doc comment, the selection range at the name).

    vr_ra.py --selftest        (starts a fake LSP server from this same file)
    vr_ra.py --fake-server [hang|hog|modified|noinit]   (used by the selftest)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lsp_client import SLOT_DIR_ENV, SLOT_WAIT, LspClient, LspError, cap_mb, env_seconds, path_of, read_message, take_slot, uri_of, write_message  # noqa: E402


# Initialization options for a whole-repo batch run (vr_refresh.py). Names are the rust-analyzer settings without
# the `rust-analyzer.` prefix (documented: cargo.buildScripts.enable, procMacro.enable, checkOnSave, cachePriming.enable,
# diagnostics.enable). Build scripts and proc macros off means no `cargo check` of the dependency tree and no
# proc-macro server; calls made only inside macro-expanded code are not resolved. `cargo.noDeps` was tried and rejected:
# it drops the dependency edges between workspace crates, so no cross-crate call resolves (measured on config-harness).
# Instead the server runs with a private CARGO_HOME (see `_private_cargo_home`).
# The target and the features are the ones of the module layer (vr_extract.CM_TARGET, --all-features): on another host,
# code under `#[cfg(target_os = "linux")]` would be cfg'd out, so its calls would never resolve (and every function of
# such a file was polled until its timeout).
RA_TARGET = "x86_64-unknown-linux-gnu"
FAST_OPTIONS = {"cargo": {"buildScripts": {"enable": False}, "target": RA_TARGET, "features": "all"},
                "procMacro": {"enable": False}, "checkOnSave": False,
                "cachePriming": {"enable": False}, "diagnostics": {"enable": False}}


def _private_cargo_home():
    """(env, tmpdir): an environment whose CARGO_HOME is a scratch directory that links the real registry and git caches.

    Every `cargo metadata` call of rust-analyzer takes cargo's package-cache lock in CARGO_HOME. Another cargo build on
    the machine holds that lock for tens of seconds ("Blocking waiting for file lock on package cache": measured 36 s per
    call on config-harness under load), which is the usual reason a whole session ran out of its clock. The lock file of the
    private directory is ours alone; the caches are read through links."""
    import tempfile
    real = os.environ.get("CARGO_HOME") or os.path.join(os.path.expanduser("~"), ".cargo")
    tmp = tempfile.mkdtemp(prefix="asd-cargo-home-")
    for name in ("registry", "git", "config.toml", "config"):
        src = os.path.join(real, name)
        if os.path.exists(src):
            os.symlink(src, os.path.join(tmp, name))
    env = dict(os.environ, CARGO_HOME=tmp)
    env.setdefault("RUSTUP_HOME", os.path.join(os.path.expanduser("~"), ".rustup"))
    return env, tmp


class RaError(LspError):
    """The language server died, timed out, grew over its memory cap or answered with an error."""


RA_MAX_MB_ENV = "CODE_NAV_RA_MAX_MB"
RA_MAX_MB_DEFAULT = 4096
RA_SLOTS_ENV = "CODE_NAV_RA_SLOTS"
RA_SLOTS_DEFAULT = 2
RA_SLOT_WAIT_ENV = "CODE_NAV_RA_SLOT_WAIT"
BATCH_MAX_MB_ENV = "VR_RA_MAX_MB"  # 0 (the default): no cap
BATCH_SLOT_WAIT_ENV = "VR_RA_SLOT_WAIT"
BATCH_SLOT_WAIT = 600.0


def batch_limits() -> dict:
    """The limits of a whole-repo build (vr_extract, vr_refresh), for RaClient: no memory cap unless VR_RA_MAX_MB
    sets one, and a long wait for one of the same machine-wide slots, outside the session's deadline."""
    return {"max_rss_mb": cap_mb(BATCH_MAX_MB_ENV, 0), "slot_wait": env_seconds(BATCH_SLOT_WAIT_ENV, BATCH_SLOT_WAIT),
            "wait_in_deadline": False}


class RaClient(LspClient):
    name = "rust-analyzer"
    error_class = RaError
    slot_set = "ra"

    def __init__(self, root: str, cmd=("rust-analyzer",), timeout: float = 120.0, options: dict | None = None,
                 max_rss_mb: int | None = None, slot_wait: float | None = None, wait_in_deadline: bool = True):
        """The limits left None are those of one interactive lookup; batch callers pass `batch_limits()`."""
        super().__init__(root, cmd, timeout,
                         max_rss_mb=cap_mb(RA_MAX_MB_ENV, RA_MAX_MB_DEFAULT) if max_rss_mb is None else max_rss_mb,
                         slots=cap_mb(RA_SLOTS_ENV, RA_SLOTS_DEFAULT),
                         slot_wait=env_seconds(RA_SLOT_WAIT_ENV, SLOT_WAIT) if slot_wait is None else slot_wait,
                         wait_in_deadline=wait_in_deadline)
        self.options = options
        self.quiescent = False
        self.version = None

    def _on_message(self, msg: dict) -> None:
        if msg.get("method") == "experimental/serverStatus" and "id" not in msg:
            self.quiescent = bool((msg.get("params") or {}).get("quiescent"))

    # -- lifecycle
    def start(self) -> "RaClient":
        try:
            self._start()
        except BaseException:  # a failed start leaves no server, no slot and no private cargo home
            self.dispose()
            self._drop_home()
            raise
        return self

    def _start(self) -> None:
        env = None
        if self.options and self.cmd and self.cmd[0] == "rust-analyzer":
            env, self._home = _private_cargo_home()
        self.spawn(env)
        uri = uri_of(self.root)
        r = self._request("initialize", {
            "processId": os.getpid(), "rootUri": uri, "initializationOptions": self.options or {},
            "capabilities": {"experimental": {"serverStatusNotification": True},
                             "window": {"workDoneProgress": True},
                             "textDocument": {"callHierarchy": {},
                                              "documentSymbol": {"hierarchicalDocumentSymbolSupport": True}}},
            "workspaceFolders": [{"uri": uri, "name": "ws"}]})
        self.version = (r.get("result", {}).get("serverInfo") or {}).get("version")
        self.notify("initialized", {})

    def close(self) -> None:
        try:
            self._close()
        finally:
            self.dispose()
            self._drop_home()

    def _drop_home(self) -> None:
        home = getattr(self, "_home", None)
        if home:
            shutil.rmtree(home, ignore_errors=True)
            self._home = None

    def _close(self) -> None:
        if not self._proc or self._proc.poll() is not None:
            return
        try:
            self._deadline = time.time() + 10
            self._request("shutdown", {})
            self.notify("exit", {})
            self._proc.wait(timeout=10)
        except (RaError, subprocess.TimeoutExpired):
            self.kill()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.close()

    # -- queries
    @staticmethod
    def _item(it: dict) -> dict:
        sel = it.get("selectionRange") or it.get("range") or {"start": {"line": 0, "character": 0}}
        return {"name": it["name"], "path": path_of(it["uri"]), "line": sel["start"]["line"] + 1,
                "col": sel["start"]["character"] + 1, "detail": it.get("detail") or ""}

    def call_hierarchy(self, rel_path: str, line: int, col: int) -> dict:
        """Callers and callees of the function whose name starts at rel_path:line:col (1-based).

        Polls prepareCallHierarchy until the index answers (D0: ~16 s), bounded by the timeout.
        """
        full = os.path.join(self.root, rel_path)
        with open(full, encoding="utf-8") as fh:
            text = fh.read()
        self.notify("textDocument/didOpen", {
            "textDocument": {"uri": uri_of(full), "languageId": "rust", "version": 1, "text": text}})
        pos = {"textDocument": {"uri": uri_of(full)}, "position": {"line": line - 1, "character": col - 1}}
        item = None
        while item is None:
            res = self._request("textDocument/prepareCallHierarchy", pos).get("result") or []
            if res:
                item = res[0]
                break
            if time.time() + 2 >= self._deadline:
                self.kill()
                raise RaError("no call hierarchy item at %s:%d before the %.0f s timeout" % (rel_path, line, self.timeout))
            time.sleep(2)
        out = self._request("callHierarchy/outgoingCalls", {"item": item}).get("result") or []
        inc = self._request("callHierarchy/incomingCalls", {"item": item}).get("result") or []

        def ranges(c):
            return [(r["start"]["line"] + 1) for r in c.get("fromRanges", [])]
        return {"item": self._item(item),
                "outgoing": [{"item": self._item(c["to"]), "ranges": ranges(c)} for c in out],
                "incoming": [{"item": self._item(c["from"]), "ranges": ranges(c)} for c in inc]}


    def references(self, rel_path: str, line: int, col: int) -> list[dict]:
        """The uses of the field, variant, const or static whose name starts at rel_path:line:col (1-based), its declaration
        left out: [{"path","line","col"}], `path` absolute. Asks `textDocument/references` with the declaration included
        and polls until the index answers: the declaration is always in a ready answer, so an empty one means "not yet".
        Bounded by the timeout."""
        full = os.path.join(self.root, rel_path)
        with open(full, encoding="utf-8") as fh:
            text = fh.read()
        uri = uri_of(full)
        self.notify("textDocument/didOpen", {
            "textDocument": {"uri": uri, "languageId": "rust", "version": 1, "text": text}})
        params = {"textDocument": {"uri": uri}, "position": {"line": line - 1, "character": col - 1},
                  "context": {"includeDeclaration": True}}
        while True:
            res = self._request("textDocument/references", params).get("result") or []
            if res:
                break
            if time.time() + 2 >= self._deadline:
                self.kill()
                raise RaError("no references at %s:%d before the %.0f s timeout" % (rel_path, line, self.timeout))
            time.sleep(2)
        out = []
        for loc in res:
            a, b = loc["range"]["start"], loc["range"]["end"]
            if loc["uri"] == uri and a["line"] == line - 1 and a["character"] <= col - 1 <= max(b["character"], a["character"]) and a["line"] == b["line"]:
                continue  # the declaration itself
            out.append({"path": path_of(loc["uri"]), "line": a["line"] + 1, "col": a["character"] + 1})
        return out

    def set_deadline(self, seconds: float) -> None:
        """Restart the clock: the next waits are bounded by `seconds` from now (a batch run gives each file its own)."""
        self.timeout = seconds
        self._deadline = time.time() + seconds

    def outgoing_for_file(self, rel_path: str, tries: int = 30) -> list:
        """Every function of one file with its outgoing calls: [{"name","line","col","out":[{"name","path","line","ranges"}]}].

        One documentSymbol request lists the file's functions (kinds Function and Method, nested too);
        each gets a prepareCallHierarchy and an outgoingCalls request. Incoming calls are not asked: they
        are the inverse of the outgoing calls of every other file. A function whose item stays empty after
        `tries` polls (a macro-generated or cfg'd-out symbol) is listed with `"out": None`. Bounded by the
        deadline of `set_deadline`. `last_provisional` is True after a call whose answer looks like a server still
        indexing (no function listed for a file with `fn` items, or none resolved before the server had answered anything).
        """
        full = os.path.join(self.root, rel_path)
        with open(full, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        uri = uri_of(full)
        self.last_provisional = False
        patient = tries
        # `_resolved`: the server has resolved a call hierarchy item before (its semantic index answers), not only symbols
        was_resolved = getattr(self, "_resolved", False)
        if getattr(self, "_proven", False):
            tries = min(tries, 2)   # the server has answered before: an empty answer is a real one (no 15-30 s stall)
        self.notify("textDocument/didOpen", {
            "textDocument": {"uri": uri, "languageId": "rust", "version": 1, "text": text}})
        try:
            syms = None
            for _ in range(tries):
                try:
                    syms = self._request("textDocument/documentSymbol", {"textDocument": {"uri": uri}}).get("result")
                except RaError as exc:
                    if "timed out" in str(exc) or "exited" in str(exc):
                        raise
                if syms:
                    self._proven = True
                    break
                time.sleep(1 if tries == patient else 0.3)
            fns = []

            def walk(items):
                for it in items or []:
                    if it.get("kind") in (6, 12) and it.get("selectionRange"):
                        fns.append(it)
                    walk(it.get("children"))
            walk(syms if syms and "selectionRange" in (syms[0] or {}) else [])
            res = []
            # Only the first function polled in a file waits patiently for an index that is not proven yet: when it stays
            # unresolved the others would too (a cfg'd-out file), so they get two polls instead of `tries` each.
            patient_left = not was_resolved
            for it in sorted(fns, key=lambda i: (i["selectionRange"]["start"]["line"], i["selectionRange"]["start"]["character"])):
                st = it["selectionRange"]["start"]
                rec = {"name": it["name"], "line": st["line"] + 1, "col": st["character"] + 1, "out": None}
                pos = {"textDocument": {"uri": uri}, "position": st}
                found = None
                for _ in range(tries if patient_left else min(tries, 2)):
                    found = self._request("textDocument/prepareCallHierarchy", pos).get("result") or []
                    if found:
                        break
                    time.sleep(0.5)
                patient_left = False
                if found:
                    self._resolved = True
                    out = self._request("callHierarchy/outgoingCalls", {"item": found[0]}).get("result") or []
                    rec["out"] = []
                    for c in out:
                        t = self._item(c["to"])
                        rec["out"].append({"name": t["name"], "path": t["path"], "line": t["line"],
                                           "ranges": [(r["start"]["line"] + 1) for r in c.get("fromRanges", [])]})
                res.append(rec)
            # An empty answer for a file that has `fn` items, or no function resolved at all, may be a server that was still
            # indexing: flag it, so the caller does not pin it in a cache (`last_provisional`).
            has_fn = re.search(r"^\s*(pub(\([^)]*\))?\s+)?(const\s+|async\s+|unsafe\s+)*fn\s+\w", text, re.M) is not None
            # nothing resolved is only suspicious while the server has not answered anything yet: afterwards a file whose
            # functions stay unresolved is cfg'd out or macro-generated, which is a real answer
            self.last_provisional = (not res and has_fn) or (bool(res) and not was_resolved and all(r["out"] is None for r in res))
            return res
        finally:
            try:
                self.notify("textDocument/didClose", {"textDocument": {"uri": uri}})
            except RaError:
                pass


# ------------------------------------------------------------ fake server

def fake_server(mode: str = "") -> None:
    """A scripted LSP server for the selftests. It answers prepareCallHierarchy
    with null once (the index is "not ready"), then with an item; mode "hang"
    never answers it. Callees: `inner` (a plain fn), `Shape::area` (declared in
    a trait) and one standard-library item. Caller: `run_loop`."""
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    state = {"root": "/", "prepared": 0}

    def read():
        return read_message(inp)

    def send(m):
        write_message(out, m)

    def item(name, path, line):
        pos = {"line": line - 1, "character": 7}
        return {"name": name, "kind": 12, "uri": "file://" + path, "detail": "fn",
                "range": {"start": {"line": max(line - 2, 0), "character": 0}, "end": pos},
                "selectionRange": {"start": pos, "end": pos}}

    while True:
        m = read()
        if m is None:
            return
        meth, rid = m.get("method"), m.get("id")
        if meth == "initialize" and mode == "noinit":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": "no workspace"}})
        elif meth == "initialize":
            state["root"] = urlparse(m["params"]["rootUri"]).path
            send({"jsonrpc": "2.0", "id": rid, "result": {"capabilities": {}, "serverInfo": {"name": "fake-ra", "version": "0.0.fake"}}})
        elif meth == "textDocument/prepareCallHierarchy":
            if mode == "hang":
                continue
            if mode == "hog":
                state["hog"] = bytearray(b"x") * (200 * 1024 * 1024)
                continue
            state["prepared"] += 1
            if state["prepared"] == 1:
                send({"jsonrpc": "2.0", "id": rid, "result": None})
            else:
                p = urlparse(m["params"]["textDocument"]["uri"]).path
                send({"jsonrpc": "2.0", "id": rid, "result": [item("target_fn", p, m["params"]["position"]["line"] + 1)]})
        elif meth == "textDocument/references":
            if mode == "hang":
                continue
            state["refs"] = state.get("refs", 0) + 1
            if state["refs"] == 1:
                send({"jsonrpc": "2.0", "id": rid, "result": None})
                continue
            uri, pos = m["params"]["textDocument"]["uri"], m["params"]["position"]
            decl = {"uri": uri, "range": {"start": pos, "end": {"line": pos["line"], "character": pos["character"] + 1}}}
            use = {"uri": "file://" + state["root"] + "/crates/a/src/lib.rs", "range": {"start": {"line": 20, "character": 8}, "end": {"line": 20, "character": 9}}}
            send({"jsonrpc": "2.0", "id": rid, "result": ([decl] if m["params"]["context"]["includeDeclaration"] else []) + [use]})
        elif meth == "textDocument/didOpen":
            state["text"] = m["params"]["textDocument"]["text"]
        elif meth == "textDocument/documentSymbol":
            syms = []
            for i, ln in enumerate(state.get("text", "").split("\n")):
                mm = re.search(r"fn (\w+)", ln)
                if mm:
                    r = {"start": {"line": i, "character": mm.start(1)}, "end": {"line": i, "character": mm.end(1)}}
                    syms.append({"name": mm.group(1), "kind": 12, "range": r, "selectionRange": r})
            send({"jsonrpc": "2.0", "id": rid, "result": [{"name": "impl S", "kind": 19, "range": {"start": {"line": 0, "character": 0}, "end": {"line": 99, "character": 0}},
                                                          "selectionRange": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}, "children": syms}]})
        elif meth == "callHierarchy/outgoingCalls":
            if mode == "modified" and not state.get("modified"):
                state["modified"] = True
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32801, "message": "content modified"}})
                continue
            root = state["root"]
            lib = root + "/crates/a/src/lib.rs"
            rng = [{"start": {"line": 4, "character": 4}, "end": {"line": 4, "character": 9}}]
            send({"jsonrpc": "2.0", "id": rid, "result": [
                {"to": item("inner", lib, 3), "fromRanges": rng},
                {"to": item("area", lib, 12), "fromRanges": rng},
                {"to": item("push", "/rustc/abc/library/alloc/src/vec/mod.rs", 99), "fromRanges": rng}]})
        elif meth == "callHierarchy/incomingCalls":
            lib = state["root"] + "/crates/a/src/lib.rs"
            send({"jsonrpc": "2.0", "id": rid, "result": [
                {"from": item("run_loop", lib, 16), "fromRanges": [{"start": {"line": 16, "character": 2}, "end": {"line": 16, "character": 9}}]}]})
        elif meth == "shutdown":
            send({"jsonrpc": "2.0", "id": rid, "result": None})
        elif meth == "exit":
            return
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "result": None})


def _selftest() -> int:
    import tempfile
    fails = []
    me = os.path.abspath(__file__)
    with tempfile.TemporaryDirectory() as d:
        os.environ[SLOT_DIR_ENV] = os.path.join(d, "slots")
        os.environ[RA_SLOT_WAIT_ENV] = "0.3"
        held = [take_slot("ra", RA_SLOTS_DEFAULT, 0) for _ in range(RA_SLOTS_DEFAULT)]
        try:
            RaClient(d, cmd=[sys.executable, me, "--fake-server"], timeout=10).start()
            fails.append("started with every slot held")
        except RaError as exc:
            if "busy: 2 sessions running" not in str(exc):
                fails.append("busy: %s" % exc)
        # a batch run waits for a slot outside its deadline and has no memory cap unless VR_RA_MAX_MB sets one
        os.environ[RA_MAX_MB_ENV] = "1"
        release = threading.Timer(1.5, lambda: [os.close(fd) for fd in held])
        release.start()
        try:
            with RaClient(d, cmd=[sys.executable, me, "--fake-server"], timeout=1, **batch_limits()) as ra:
                if ra.max_rss_mb != 0 or ra._deadline - time.time() < 0.2:
                    fails.append("batch limits: cap %s, %.1f s left" % (ra.max_rss_mb, ra._deadline - time.time()))
        except RaError as exc:
            fails.append("batch run did not wait for a slot: %s" % exc)
        finally:
            release.join()
            del os.environ[RA_MAX_MB_ENV]
        os.environ[RA_SLOTS_ENV] = "1"
        ra = RaClient(d, cmd=[sys.executable, me, "--fake-server", "noinit"], timeout=10)
        try:
            ra.start()
            fails.append("a failed initialize was accepted")
        except RaError:
            pass
        del os.environ[RA_SLOTS_ENV]
        if ra._proc.poll() is None:
            fails.append("a failed initialize left the server running")
        freed = take_slot("ra", 1, 0)
        if freed is None:
            fails.append("a failed initialize kept the slot")
        else:
            os.close(freed)
        os.makedirs(os.path.join(d, "crates/a/src"))
        with open(os.path.join(d, "crates/a/src/lib.rs"), "w") as fh:
            fh.write("\n" * 30)
        with RaClient(d, cmd=[sys.executable, me, "--fake-server"], timeout=30) as ra:
            r = ra.call_hierarchy("crates/a/src/lib.rs", 7, 8)
            if ra.version != "0.0.fake":
                fails.append("server version not read")
        if r["item"]["name"] != "target_fn" or r["item"]["line"] != 7:
            fails.append("item: %r" % r["item"])
        names = sorted(c["item"]["name"] for c in r["outgoing"])
        if names != ["area", "inner", "push"]:
            fails.append("outgoing: %r" % names)
        if [c["item"]["name"] for c in r["incoming"]] != ["run_loop"]:
            fails.append("incoming")
        with RaClient(d, cmd=[sys.executable, me, "--fake-server"], timeout=30) as ra:
            refs = ra.references("crates/a/src/lib.rs", 7, 8)
        if [(x["line"], x["col"]) for x in refs] != [(21, 9)] or not refs[0]["path"].endswith("crates/a/src/lib.rs"):
            fails.append("references: %r" % refs)
        if r["outgoing"][0]["ranges"] != [5]:
            fails.append("call-site range: %r" % r["outgoing"][0]["ranges"])
        with open(os.path.join(d, "crates/a/src/lib.rs"), "w") as fh:
            fh.write("pub fn one() {}\nimpl S {\n    fn two(&self) {}\n}\n")
        with RaClient(d, cmd=[sys.executable, me, "--fake-server", "modified"], timeout=30) as ra:
            ra.set_deadline(20)
            fl = ra.outgoing_for_file("crates/a/src/lib.rs")
        if [(f["name"], f["line"], f["col"]) for f in fl] != [("one", 1, 8), ("two", 3, 8)]:
            fails.append("file functions: %r" % [(f["name"], f["line"], f["col"]) for f in fl])
        elif sorted(o["name"] for o in fl[0]["out"]) != ["area", "inner", "push"]:
            fails.append("file outgoing: %r" % fl[0]["out"])
        if ra.last_provisional:
            fails.append("a complete answer was flagged provisional")
        t0 = time.time()
        try:
            with RaClient(d, cmd=[sys.executable, me, "--fake-server", "hang"], timeout=2) as ra:
                ra.call_hierarchy("crates/a/src/lib.rs", 7, 8)
            fails.append("hang did not time out")
        except RaError as exc:
            if time.time() - t0 > 8 or "timed out" not in str(exc) and "timeout" not in str(exc):
                fails.append("timeout error: %s after %.1fs" % (exc, time.time() - t0))
        os.environ[RA_MAX_MB_ENV] = "80"
        try:
            with RaClient(d, cmd=[sys.executable, me, "--fake-server", "hog"], timeout=30) as ra:
                ra.call_hierarchy("crates/a/src/lib.rs", 7, 8)
            fails.append("memory cap not enforced")
        except RaError as exc:
            if "memory cap 80 MB" not in str(exc):
                fails.append("memory cap: %s" % exc)
        finally:
            del os.environ[RA_MAX_MB_ENV]
        try:
            RaClient(d, cmd=["/nonexistent-ra"], timeout=2).start()
            fails.append("missing binary accepted")
        except RaError:
            pass
    if fails:
        print("vr_ra selftest FAILED:\n  " + "\n  ".join(fails), file=sys.stderr)
        return 1
    print("vr_ra selftest ok")
    return 0


if __name__ == "__main__":
    if "--fake-server" in sys.argv:
        fake_server("noinit" if "noinit" in sys.argv else "hang" if "hang" in sys.argv else "hog" if "hog" in sys.argv else "modified" if "modified" in sys.argv else "")
    elif "--selftest" in sys.argv:
        sys.exit(_selftest())
    else:
        print(__doc__)
        sys.exit(2)
